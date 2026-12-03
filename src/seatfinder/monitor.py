"""Scheduling and the per-alert check, built on the Phase 1 search engine.

This module is the bridge between stored alerts and the existing search. It
does **not** re-implement any seat logic: it rebuilds a ``Preferences`` object
from the saved snapshot and calls :func:`seatfinder.search.run_search`, exactly
what the Explore page does. The extra work here is purely about *monitoring*:

* decide which alerts are due,
* classify the outcome (match / waiting / provider-unavailable / ...),
* store the check and its results,
* decide whether a notification is required (and de-duplicate it),
* hand notifications to a durable outbox and deliver them with bounded retries,
* schedule the next check (with back-off after provider failures),
* and expire alerts once their show window has passed.

A single controlled worker calls :func:`run_due_cycle` in a loop. All the
heavy lifting (network, retries, pacing) lives inside the Phase 1 providers and
search, so this stays small and testable with fakes.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime, timedelta

from . import search, storage
from .alerts import (
    NOTIFY_PRIORITY,
    NOTIFY_RECURRING,
    OUTCOME_ERROR,
    OUTCOME_MATCH,
    OUTCOME_NO_BLOCK,
    OUTCOME_PROVIDER_DOWN,
    OUTCOME_WAITING,
    Alert,
    match_fingerprint,
    new_id,
    now_ist,
    parse_iso,
    to_iso,
)
from .notifications import (
    MatchInfo,
    NotificationMessage,
    NotificationProvider,
    format_match_notification,
)
from .service import SeatService
from .storage import NOTIFY_PENDING, NOTIFY_SENT, AlertStore

# Upper bound on the back-off delay after repeated provider failures.
MAX_BACKOFF_SECONDS = 2 * 60 * 60
# Base delay before retrying a failed notification delivery.
NOTIFY_RETRY_BASE_SECONDS = 60
NOTIFY_RETRY_CAP_SECONDS = 60 * 60

ServiceFor = Callable[[str], SeatService]


# --------------------------------------------------------------------------- #
# One worker cycle
# --------------------------------------------------------------------------- #


def run_due_cycle(
    store: AlertStore,
    service_for: ServiceFor,
    notifier: NotificationProvider,
    *,
    worker_id: str,
    now: datetime | None = None,
    pace_seconds: float = 1.0,
    sleeper: Callable[[float], None] = time.sleep,
    max_checks: int = 25,
    max_retries: int = 5,
) -> dict[str, int]:
    """Run one monitoring pass: expire, check due alerts, deliver notifications.

    Returns a small summary (counts) that the worker logs.
    """
    moment = now or now_ist()
    summary = {"expired": 0, "checked": 0, "matches": 0, "notifications": 0}

    for alert_id in store.expire_due(moment):
        alert = store.get_alert(alert_id)
        label = alert.name if alert else alert_id
        store.add_event(
            type=storage.EVENT_ALERT_EXPIRED,
            message=f"Alert '{label}' expired (show window passed).",
            alert_id=alert_id,
            now=moment,
        )
        summary["expired"] += 1

    for alert_id in store.due_alert_ids(now=moment, limit=max_checks):
        if not store.claim_alert(alert_id, worker_id, now=moment):
            continue  # another worker (or pass) got it first
        alert = store.get_alert(alert_id)
        if alert is None:
            store.release_claim(alert_id)
            continue
        outcome = check_alert(
            store,
            service_for(alert.platform()),
            alert,
            now=moment,
            pace_seconds=pace_seconds,
            sleeper=sleeper,
        )
        summary["checked"] += 1
        if outcome == OUTCOME_MATCH:
            summary["matches"] += 1

    summary["notifications"] = process_outbox(
        store, notifier, now=moment, max_retries=max_retries
    )
    return summary


# --------------------------------------------------------------------------- #
# Per-alert check
# --------------------------------------------------------------------------- #


def check_alert(
    store: AlertStore,
    service: SeatService,
    alert: Alert,
    *,
    now: datetime | None = None,
    pace_seconds: float = 1.0,
    sleeper: Callable[[float], None] = time.sleep,
) -> str:
    """Run one check for a claimed alert and persist everything it produced.

    The alert must already be claimed by the caller. This always clears the
    claim and schedules the next check, even if the search raises, so a single
    bad check never wedges an alert.
    """
    moment = now or now_ist()
    preferences = alert.preferences_obj()
    baseline_updated = alert.updated_at
    check_id = new_id("chk")
    store.start_check_run(alert.id, check_id, now=moment)

    try:
        result = search.run_search(
            service, preferences, pace_seconds=pace_seconds, sleeper=sleeper, now=moment
        )
    except Exception as exc:  # noqa: BLE001 - a failed check must not crash the worker
        store.finish_check_run(
            check_id,
            outcome=OUTCOME_ERROR,
            eligible_theatres=0,
            matched_theatres=0,
            error_class=type(exc).__name__,
            now=moment,
        )
        store.add_event(
            type=storage.EVENT_AVAILABILITY_CHECKED,
            category=storage.CAT_ERROR,
            message=f"Check failed for '{alert.name}': {exc}",
            alert_id=alert.id,
            check_id=check_id,
            now=moment,
        )
        next_at, streak = _schedule_next(alert, OUTCOME_ERROR, moment)
        store.record_check_result(
            alert.id,
            outcome=OUTCOME_ERROR,
            next_check_at=next_at,
            failure_streak=streak,
            now=moment,
        )
        # A manual check that arrived mid-check is kept, but we respect the
        # provider back-off here rather than forcing an immediate retry.
        _finalize_manual(
            store,
            alert.id,
            store.get_alert(alert.id),
            started=moment,
            allow_due_now=False,
        )
        return OUTCOME_ERROR

    outcome, eligible_theatres, matched_theatres = _classify_outcome(result)
    store.finish_check_run(
        check_id,
        outcome=outcome,
        eligible_theatres=eligible_theatres,
        matched_theatres=matched_theatres,
        provider_warnings=result.provider_warnings,
        error_class=(result.error and "SeatfinderError") or None,
        result_snapshot=_result_snapshot(result),
        now=moment,
    )
    _log_outcome_event(store, alert, result, outcome, check_id, moment)

    # Guard against an edit/pause/delete that happened while this check ran.
    # Using stale preferences to notify, or overwriting a freshly rescheduled
    # alert, would be misleading, so the result becomes history only.
    current = store.get_alert(alert.id)
    if (
        current is None
        or current.updated_at != baseline_updated
        or (current.status != "active")
    ):
        store.release_claim(alert.id)
        return outcome

    if outcome == OUTCOME_MATCH:
        _maybe_enqueue_notification(store, alert, result, check_id, moment)

    next_at, streak = _schedule_next(alert, outcome, moment)
    store.record_check_result(
        alert.id,
        outcome=outcome,
        next_check_at=next_at,
        failure_streak=streak,
        now=moment,
    )
    # Honour a "Check now" that arrived while this check was running, so it is
    # not lost when the regular interval is written above. A provider failure
    # still backs off (we do not force an immediate retry against a struggling
    # provider), so due-now is only allowed when the provider was reachable.
    allow_due_now = outcome not in {OUTCOME_PROVIDER_DOWN, OUTCOME_ERROR}
    _finalize_manual(
        store, alert.id, current, started=moment, allow_due_now=allow_due_now
    )
    return outcome


def _classify_outcome(result: search.SearchResult) -> tuple[str, int, int]:
    """Map a search result to an availability outcome and two counts.

    A provider failure is never reported as "no seats": if the only thing we
    learned is that seat layouts could not be read, the outcome is
    *provider_unavailable*, not *no_block*.
    """
    theatres = result.theatres
    matched = [t for t in theatres if t.status == search.MATCH]
    no_block = [t for t in theatres if t.status == search.LISTED_NO_BLOCK]
    unknown = [t for t in theatres if t.status == search.SEAT_UNKNOWN]
    eligible_theatres = sum(1 for t in theatres if t.eligible_count > 0)

    if result.error:
        outcome = OUTCOME_PROVIDER_DOWN
    elif matched:
        outcome = OUTCOME_MATCH
    elif eligible_theatres == 0:
        outcome = OUTCOME_WAITING
    elif no_block:
        outcome = OUTCOME_NO_BLOCK
    elif unknown:
        outcome = OUTCOME_PROVIDER_DOWN
    else:
        outcome = OUTCOME_NO_BLOCK
    return outcome, eligible_theatres, len(matched)


def _log_outcome_event(
    store: AlertStore,
    alert: Alert,
    result: search.SearchResult,
    outcome: str,
    check_id: str,
    now: datetime,
) -> None:
    eligible = sum(1 for t in result.theatres if t.eligible_count > 0)
    listed = any(t.listed_for_date for t in result.theatres)
    store.add_event(
        type=storage.EVENT_AVAILABILITY_CHECKED,
        message=(
            f"Checked '{alert.name}': {eligible} eligible theatre(s), "
            f"outcome {outcome.replace('_', ' ')}."
        ),
        alert_id=alert.id,
        check_id=check_id,
        detail={
            "outcome": outcome,
            "eligible_theatres": eligible,
            "theatres": [
                {"name": t.name, "priority": t.priority, "status": t.status}
                for t in result.theatres
            ],
            "provider_warnings": result.provider_warnings,
        },
        now=now,
    )
    if outcome == OUTCOME_MATCH and result.recommended is not None:
        show = result.recommended.show
        store.add_event(
            type=storage.EVENT_MATCH_FOUND,
            message=(
                f"Matching adjacent seats at {show.venue_name} "
                f"({show.starts_at[11:16]} IST)."
            ),
            alert_id=alert.id,
            check_id=check_id,
            now=now,
        )
    elif outcome == OUTCOME_PROVIDER_DOWN:
        store.add_event(
            type=storage.EVENT_PROVIDER_UNAVAILABLE,
            message=f"Provider unavailable while checking '{alert.name}'.",
            alert_id=alert.id,
            check_id=check_id,
            now=now,
        )
    elif outcome == OUTCOME_WAITING and not listed:
        store.add_event(
            type=storage.EVENT_BOOKINGS_NOT_LISTED,
            message=(
                f"No shows listed yet for '{alert.name}' — preferred theatres "
                "are still being watched."
            ),
            alert_id=alert.id,
            check_id=check_id,
            now=now,
        )


# --------------------------------------------------------------------------- #
# Notification decision + outbox
# --------------------------------------------------------------------------- #


def _maybe_enqueue_notification(
    store: AlertStore,
    alert: Alert,
    result: search.SearchResult,
    check_id: str,
    now: datetime,
) -> None:
    """Enqueue a match notification unless de-duplication says to skip it."""
    if result.recommended is None:
        return
    show = result.recommended.show
    min_seats = alert.preferences_obj().min_adjacent_seats
    show_fp = match_fingerprint(alert.id, show.platform, show.show_id, min_seats)
    reset = alert.notify_reset_at
    statuses = (NOTIFY_SENT, NOTIFY_PENDING)

    higher_priority = False
    if alert.notify_mode == NOTIFY_PRIORITY:
        # Priority mode: notify again when a *higher-priority* theatre (a lower
        # priority number) gains matching seats, even after a lower-priority
        # theatre already notified. De-duplicated per priority level.
        decision = _priority_decision(store, alert, result, reset, statuses)
        if decision is None:
            return
        fingerprint, higher_priority = decision
    elif alert.notify_mode == NOTIFY_RECURRING:
        # One notification per distinct matching show.
        if store.has_notification(
            alert.id, fingerprint=show_fp, since=reset, statuses=statuses
        ):
            return
        fingerprint = show_fp
    else:
        # NOTIFY_ONCE (default): one notification per alert until reset.
        if store.has_notification(alert.id, since=reset, statuses=statuses):
            return
        fingerprint = show_fp

    info = _build_match_info(alert, result, now)
    message = format_match_notification(info, higher_priority=higher_priority)
    store.enqueue_notification(
        notif_id=new_id("ntf"),
        alert_id=alert.id,
        check_id=check_id,
        fingerprint=fingerprint,
        payload=message.to_payload(),
        now=now,
    )


def _priority_fingerprint(alert_id: str, priority: int) -> str:
    return f"{alert_id}|prio|{int(priority)}"


def _priority_decision(
    store: AlertStore,
    alert: Alert,
    result: search.SearchResult,
    reset: str | None,
    statuses: tuple[str, ...],
) -> tuple[str, bool] | None:
    """Decide whether a priority-mode notification is due.

    Returns ``(fingerprint, is_upgrade)`` when a notification should be sent, or
    ``None`` to skip. A notification is due only when nothing has yet been sent
    for an equal-or-higher priority (a smaller priority number) since the reset
    point, so unchanged availability is never re-notified.
    """
    prio = result.recommended_priority
    if prio is None:
        # No priority info available: behave like once (first match only).
        if store.has_notification(alert.id, since=reset, statuses=statuses):
            return None
        return f"{alert.id}|prio|none", False

    for better in range(1, int(prio) + 1):
        if store.has_notification(
            alert.id,
            fingerprint=_priority_fingerprint(alert.id, better),
            since=reset,
            statuses=statuses,
        ):
            return None

    # An earlier (necessarily lower-priority) notification means this is an
    # upgrade worth calling out in the message.
    is_upgrade = store.has_notification(alert.id, since=reset, statuses=statuses)
    return _priority_fingerprint(alert.id, int(prio)), is_upgrade


def _finalize_manual(
    store: AlertStore,
    alert_id: str,
    current: Alert | None,
    *,
    started: datetime,
    allow_due_now: bool,
) -> None:
    """Resolve a pending "Check now" after a check finishes.

    A manual request made *before* this check started is considered serviced and
    cleared. One made *after* this check started was not satisfied by it: the
    flag is kept, and (when ``allow_due_now``) the alert is brought due again so
    the next worker pass runs it rather than waiting a full interval. On an error
    path ``allow_due_now`` is False so the provider back-off is respected.
    """
    if current is None:
        return
    manual = parse_iso(current.manual_check_at)
    if manual is None:
        return
    if manual > started:
        if allow_due_now:
            store.mark_due_now(alert_id, now=manual)
    else:
        store.clear_manual_check(alert_id)


def _build_match_info(
    alert: Alert, result: search.SearchResult, now: datetime
) -> MatchInfo:
    rec = result.recommended
    show = rec.show
    block = rec.best_blocks[0] if rec.best_blocks else {}
    seats = block.get("seats") or []
    min_seats = alert.preferences_obj().min_adjacent_seats
    return MatchInfo(
        movie=alert.movie_title,
        theatre=show.venue_name,
        priority=result.recommended_priority,
        starts_at=show.starts_at,
        language=(show.language or "").strip() or None,
        requested_seats=min_seats,
        available_seats=len(seats) or min_seats,
        price=block.get("price"),
        provider=show.platform,
        booking_url=show.booking_url,
        checked_at=result.checked_at,
    )


def process_outbox(
    store: AlertStore,
    notifier: NotificationProvider,
    *,
    now: datetime | None = None,
    max_retries: int = 5,
) -> int:
    """Deliver queued notifications with bounded retries and back-off.

    If no provider is configured the queue is left untouched (the rows wait,
    monitoring continues). A failed delivery is retried on a later cycle after
    an increasing back-off, up to ``max_retries`` times.
    """
    if not notifier.configured:
        return 0
    moment = now or now_ist()
    delivered = 0
    for item in store.pending_notifications(max_retries=max_retries):
        if not _retry_due(item, moment):
            continue
        message = NotificationMessage.from_payload(item.payload)
        outcome = notifier.send(message)
        if outcome.ok:
            store.mark_notification_sent(item.id, now=moment)
            store.add_event(
                type=storage.EVENT_NOTIFICATION_ACCEPTED,
                message=f"Notification accepted by {notifier.name} ({message.title}).",
                alert_id=item.alert_id,
                check_id=item.check_id,
                now=moment,
            )
            delivered += 1
        else:
            store.mark_notification_failed(item.id, error=outcome.detail, now=moment)
            store.add_event(
                type=storage.EVENT_NOTIFICATION_FAILED,
                message=(
                    f"Notification delivery failed (attempt {item.retry_count + 1}): "
                    f"{outcome.detail}"
                ),
                alert_id=item.alert_id,
                check_id=item.check_id,
                now=moment,
            )
    return delivered


def _retry_due(item: storage.OutboxItem, now: datetime) -> bool:
    """Whether a queued notification is ready to (re)attempt now."""
    if item.status == NOTIFY_PENDING or item.attempted_at is None:
        return True
    attempted = parse_iso(item.attempted_at)
    if attempted is None:
        return True
    delay = min(
        NOTIFY_RETRY_BASE_SECONDS * (2**item.retry_count), NOTIFY_RETRY_CAP_SECONDS
    )
    return now >= attempted + timedelta(seconds=delay)


# --------------------------------------------------------------------------- #
# Scheduling
# --------------------------------------------------------------------------- #


def _schedule_next(alert: Alert, outcome: str, now: datetime) -> tuple[str, int]:
    """Next check time and new failure streak.

    A provider failure backs off exponentially (and caps) so a struggling
    provider is not hammered; any other outcome returns to the normal interval.
    """
    if outcome in {OUTCOME_PROVIDER_DOWN, OUTCOME_ERROR}:
        streak = alert.failure_streak + 1
        delay = min(alert.interval_seconds * (2**streak), MAX_BACKOFF_SECONDS)
    else:
        streak = 0
        delay = alert.interval_seconds
    return to_iso(now + timedelta(seconds=delay)), streak


def _result_snapshot(result: search.SearchResult) -> dict:
    """A compact, display-ready copy of the result for 'View latest results'."""
    recommended = None
    if result.recommended is not None:
        rec = result.recommended
        block = rec.best_blocks[0] if rec.best_blocks else {}
        recommended = {
            "theatre": rec.show.venue_name,
            "priority": result.recommended_priority,
            "starts_at": rec.show.starts_at,
            "language": rec.show.language,
            "platform": rec.show.platform,
            "seats": block.get("seats") or [],
            "price": block.get("price"),
            "booking_url": rec.show.booking_url,
        }
    return {
        "checked_at": result.checked_at,
        "city": result.city_name,
        "movie": result.movie_title,
        "date": result.date,
        "recommended": recommended,
        "theatres": [
            {
                "name": t.name,
                "priority": t.priority,
                "status": t.status,
                "reason": t.reason,
                "eligible_count": t.eligible_count,
            }
            for t in result.theatres
        ],
        "provider_warnings": result.provider_warnings,
        "error": result.error,
    }
