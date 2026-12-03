"""Integration tests for the monitoring engine.

These never touch the network. ``service.fetch_shows`` returns a prebuilt
bundle and ``provider.fetch_seat_map`` returns canned seat maps, but the real
``SeatService``, ``run_search`` and ``find_blocks`` run underneath, so this is a
genuine test of monitoring on top of the Phase 1 engine. Notifications use the
mock provider, so nothing is ever sent.
"""

from datetime import datetime, timedelta, timezone

import pytest

from seatfinder import alerts, monitor, storage
from seatfinder.config import Config
from seatfinder.errors import UpstreamError
from seatfinder.models import (
    AVAILABLE,
    BOOKED,
    City,
    MovieRef,
    Seat,
    SeatArea,
    SeatMap,
    SeatRow,
    Show,
)
from seatfinder.notifications import MockNotificationProvider
from seatfinder.preferences import (
    Preferences,
    SelectedMovie,
    TheatrePreference,
    TimeWindow,
)
from seatfinder.service import SeatService, ShowBundle

IST = timezone(timedelta(hours=5, minutes=30))
NOW = datetime(2026, 12, 17, 8, 0, tzinfo=IST)


def _city():
    return City(
        name="Chennai",
        bms_slug="chennai",
        district_city_key="chennai",
        lat=13.0827,
        lng=80.2707,
    )


def _movie():
    return MovieRef(
        title="Avengers: Doomsday",
        district_content_id="176735",
        district_slug="avengers-doomsday",
    )


def _show(venue, show_id, starts_at="2026-12-17T09:00:00+05:30", language="Tamil"):
    return Show(
        platform="district",
        show_id=show_id,
        movie_title="Avengers: Doomsday",
        city="Chennai",
        venue_id=venue,
        venue_name=venue,
        screen="SCREEN 1",
        starts_at=starts_at,
        language=language,
        booking_url="https://www.district.in/movies/doomsday",
        area_counts=[{"code": "A", "label": "PREMIUM", "price": 150}],
        refs={"cinema_id": venue, "session_id": show_id},
    )


def _seat_map(show_id, statuses):
    seats = [
        Seat(
            row="A",
            number=str(i + 1),
            grid_position=i + 1,
            status=status,
            area_code="A",
            area_name="PREMIUM",
            price=150.0,
        )
        for i, status in enumerate(statuses)
    ]
    return SeatMap(
        platform="district",
        show_id=show_id,
        fetched_at="2026-12-17T08:00:00+05:30",
        areas=[SeatArea(code="A", name="PREMIUM", price=150.0)],
        rows=[SeatRow(label="A", order=1, seats=seats)],
    )


def _prefs(theatres=("Rakki Cinemas",), min_seats=2):
    return Preferences(
        city="Chennai",
        movie=SelectedMovie(title="Avengers: Doomsday", district_content_id="176735"),
        date="2026-12-17",
        theatres=[TheatrePreference(name=n) for n in theatres],
        languages=["Tamil", "English"],
        time_windows=[TimeWindow(360, 720, "Morning")],
        min_adjacent_seats=min_seats,
    )


class _State:
    """Holds the data the stubbed provider returns on the next check."""

    def __init__(self):
        self.shows: list[Show] | Exception = []
        self.seat_maps: dict[str, object] = {}


@pytest.fixture
def harness(tmp_path, monkeypatch):
    store = storage.AlertStore(tmp_path / "alerts.db")
    service = SeatService(Config(), platform="district")
    state = _State()

    def fake_fetch_shows(city, movie, date):
        if isinstance(state.shows, Exception):
            raise state.shows
        return ShowBundle(
            city=_city(), movie=_movie(), date="2026-12-17", shows=list(state.shows)
        )

    def fake_seat_map(city, movie, show):
        value = state.seat_maps[show.show_id]
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(service, "fetch_shows", fake_fetch_shows)
    monkeypatch.setattr(service.providers["district"], "fetch_seat_map", fake_seat_map)
    yield store, service, state
    store.close()


def _check(store, service, alert, now=NOW):
    return monitor.check_alert(store, service, alert, now=now, pace_seconds=0)


def test_manual_theatre_waits_then_matches_and_notifies(harness):
    """Section 9: a manually added theatre with no shows yet must be kept and
    later matched when its first eligible show opens."""
    store, service, state = harness
    alert = alerts.build_alert(
        name="Rakki watch",
        preferences=_prefs(theatres=("Rakki Cinemas",)),
        now=NOW,
        manual_theatres=["Rakki Cinemas"],
    )
    store.create_alert(alert)
    notifier = MockNotificationProvider()

    # First check: Rakki has no shows listed yet.
    state.shows = []
    outcome = _check(store, service, store.get_alert(alert.id))
    assert outcome == alerts.OUTCOME_WAITING
    assert monitor.process_outbox(store, notifier, now=NOW) == 0
    assert notifier.sent == []
    types = {e["type"] for e in store.list_events(alert_id=alert.id)}
    assert storage.EVENT_BOOKINGS_NOT_LISTED in types

    # Later check: a verified 9 AM Tamil show appears with two adjacent seats.
    state.shows = [_show("Rakki Cinemas", "r9am")]
    state.seat_maps = {"r9am": _seat_map("r9am", [AVAILABLE, AVAILABLE, BOOKED])}
    outcome = _check(store, service, store.get_alert(alert.id))
    assert outcome == alerts.OUTCOME_MATCH
    assert monitor.process_outbox(store, notifier, now=NOW) == 1
    assert len(notifier.sent) == 1
    assert "Rakki Cinemas" in notifier.sent[0].body
    assert store.get_alert(alert.id).last_outcome == alerts.OUTCOME_MATCH


def test_once_mode_does_not_notify_twice(harness):
    store, service, state = harness
    alert = alerts.build_alert(name="once", preferences=_prefs(), now=NOW)
    store.create_alert(alert)
    notifier = MockNotificationProvider()
    state.shows = [_show("Rakki Cinemas", "r1")]
    state.seat_maps = {"r1": _seat_map("r1", [AVAILABLE, AVAILABLE])}

    _check(store, service, store.get_alert(alert.id))
    monitor.process_outbox(store, notifier, now=NOW)
    # Same match on the next check: no second notification (default "once").
    _check(store, service, store.get_alert(alert.id))
    monitor.process_outbox(store, notifier, now=NOW)
    assert len(notifier.sent) == 1


def test_recurring_mode_notifies_for_a_new_show_only(harness):
    store, service, state = harness
    alert = alerts.build_alert(
        name="recurring",
        preferences=_prefs(),
        notify_mode=alerts.NOTIFY_RECURRING,
        now=NOW,
    )
    store.create_alert(alert)
    notifier = MockNotificationProvider()

    state.shows = [_show("Rakki Cinemas", "r1")]
    state.seat_maps = {"r1": _seat_map("r1", [AVAILABLE, AVAILABLE])}
    _check(store, service, store.get_alert(alert.id))
    monitor.process_outbox(store, notifier, now=NOW)
    # Same show again -> no duplicate.
    _check(store, service, store.get_alert(alert.id))
    monitor.process_outbox(store, notifier, now=NOW)
    assert len(notifier.sent) == 1

    # A genuinely new show id -> a fresh notification.
    state.shows = [_show("Rakki Cinemas", "r2", starts_at="2026-12-17T11:00:00+05:30")]
    state.seat_maps = {"r2": _seat_map("r2", [AVAILABLE, AVAILABLE])}
    _check(store, service, store.get_alert(alert.id))
    monitor.process_outbox(store, notifier, now=NOW)
    assert len(notifier.sent) == 2


def test_provider_failure_is_not_treated_as_no_seats(harness):
    store, service, state = harness
    alert = alerts.build_alert(name="down", preferences=_prefs(), now=NOW)
    store.create_alert(alert)
    state.shows = UpstreamError("both providers unreachable")

    outcome = _check(store, service, store.get_alert(alert.id))
    assert outcome == alerts.OUTCOME_PROVIDER_DOWN
    got = store.get_alert(alert.id)
    assert got.failure_streak == 1
    # Back-off: the next check is pushed out beyond one plain interval.
    next_at = alerts.parse_iso(got.next_check_at)
    assert next_at > NOW + timedelta(seconds=got.interval_seconds)
    assert {e["type"] for e in store.list_events(alert_id=alert.id)} >= {
        storage.EVENT_PROVIDER_UNAVAILABLE
    }


def test_seat_read_failure_is_provider_unavailable_not_empty(harness):
    store, service, state = harness
    alert = alerts.build_alert(name="unknown", preferences=_prefs(), now=NOW)
    store.create_alert(alert)
    state.shows = [_show("Rakki Cinemas", "r1")]
    state.seat_maps = {"r1": UpstreamError("seat map failed")}
    outcome = _check(store, service, store.get_alert(alert.id))
    assert outcome == alerts.OUTCOME_PROVIDER_DOWN


def test_theatre_priority_drives_the_notification(harness):
    store, service, state = harness
    alert = alerts.build_alert(
        name="priority",
        preferences=_prefs(theatres=("Rakki Cinemas", "Devi Cinemas")),
        now=NOW,
    )
    store.create_alert(alert)
    notifier = MockNotificationProvider()
    state.shows = [
        _show("Rakki Cinemas", "r1"),
        _show("Devi Cinemas", "d1", starts_at="2026-12-17T10:00:00+05:30"),
    ]
    state.seat_maps = {
        "r1": _seat_map("r1", [AVAILABLE, AVAILABLE]),
        "d1": _seat_map("d1", [AVAILABLE, AVAILABLE]),
    }
    _check(store, service, store.get_alert(alert.id))
    monitor.process_outbox(store, notifier, now=NOW)
    assert "Rakki Cinemas" in notifier.sent[0].body  # priority #1 wins
    assert "Priority #1" in notifier.sent[0].body


def test_notification_survives_a_restart(harness, tmp_path):
    store, service, state = harness
    alert = alerts.build_alert(name="durable", preferences=_prefs(), now=NOW)
    store.create_alert(alert)
    state.shows = [_show("Rakki Cinemas", "r1")]
    state.seat_maps = {"r1": _seat_map("r1", [AVAILABLE, AVAILABLE])}
    _check(store, service, store.get_alert(alert.id))
    # Delivery has not happened yet; the outbox holds a pending row.
    assert len(store.pending_notifications()) == 1

    # Simulate a worker restart: a brand-new store on the same file.
    reopened = storage.AlertStore(tmp_path / "alerts.db")
    notifier = MockNotificationProvider()
    assert monitor.process_outbox(reopened, notifier, now=NOW) == 1
    assert len(notifier.sent) == 1
    reopened.close()


def test_editing_an_alert_reenables_notifications(harness):
    store, service, state = harness
    alert = alerts.build_alert(name="edit", preferences=_prefs(), now=NOW)
    store.create_alert(alert)
    notifier = MockNotificationProvider()
    state.shows = [_show("Rakki Cinemas", "r1")]
    state.seat_maps = {"r1": _seat_map("r1", [AVAILABLE, AVAILABLE])}
    _check(store, service, store.get_alert(alert.id))
    monitor.process_outbox(store, notifier, now=NOW)
    assert len(notifier.sent) == 1

    # Edit the alert -> notify_reset_at moves forward, so a later match notifies.
    later = NOW + timedelta(minutes=30)
    new_snap = alerts.snapshot_from_preferences(_prefs())
    store.update_preferences(alert.id, snapshot=new_snap, now=later)
    _check(store, service, store.get_alert(alert.id), now=later)
    monitor.process_outbox(store, notifier, now=later)
    assert len(notifier.sent) == 2


def test_edit_during_a_check_discards_stale_result(harness, monkeypatch):
    """Section 14: an edit while a check runs must not notify on stale results
    or overwrite the freshly rescheduled alert."""
    store, service, state = harness
    alert = alerts.build_alert(name="race", preferences=_prefs(), now=NOW)
    store.create_alert(alert)
    notifier = MockNotificationProvider()
    state.shows = [_show("Rakki Cinemas", "r1")]
    state.seat_maps = {"r1": _seat_map("r1", [AVAILABLE, AVAILABLE])}

    real_run = monitor.search.run_search

    def racing_run(*args, **kwargs):
        result = real_run(*args, **kwargs)
        # The user edits the alert mid-check (updated_at moves forward).
        store.update_preferences(
            alert.id,
            snapshot=alerts.snapshot_from_preferences(_prefs()),
            now=NOW + timedelta(minutes=1),
        )
        return result

    monkeypatch.setattr(monitor.search, "run_search", racing_run)
    monitor.check_alert(
        store, service, store.get_alert(alert.id), now=NOW, pace_seconds=0
    )
    monitor.process_outbox(store, notifier, now=NOW)

    assert notifier.sent == []  # the stale match did not notify
    got = store.get_alert(alert.id)
    assert got.last_outcome is None  # the edit's reset survived


def test_delivery_failure_is_retried_with_backoff(harness):
    store, service, state = harness
    alert = alerts.build_alert(name="retry", preferences=_prefs(), now=NOW)
    store.create_alert(alert)
    state.shows = [_show("Rakki Cinemas", "r1")]
    state.seat_maps = {"r1": _seat_map("r1", [AVAILABLE, AVAILABLE])}
    _check(store, service, store.get_alert(alert.id))

    failing = MockNotificationProvider(fail=True)
    assert monitor.process_outbox(store, failing, now=NOW) == 0
    pending = store.pending_notifications()
    assert len(pending) == 1 and pending[0].retry_count == 1
    assert {e["type"] for e in store.list_events()} >= {
        storage.EVENT_NOTIFICATION_FAILED
    }

    # An immediate retry is held off by the back-off window.
    working = MockNotificationProvider()
    assert monitor.process_outbox(store, working, now=NOW) == 0
    # After the back-off passes, it is retried and delivered.
    later = NOW + timedelta(minutes=5)
    assert monitor.process_outbox(store, working, now=later) == 1
    assert len(working.sent) == 1


def test_unconfigured_provider_leaves_outbox_intact(harness):
    store, service, state = harness
    alert = alerts.build_alert(name="noconfig", preferences=_prefs(), now=NOW)
    store.create_alert(alert)
    state.shows = [_show("Rakki Cinemas", "r1")]
    state.seat_maps = {"r1": _seat_map("r1", [AVAILABLE, AVAILABLE])}
    _check(store, service, store.get_alert(alert.id))

    from seatfinder.notifications import NullProvider

    assert monitor.process_outbox(store, NullProvider(), now=NOW) == 0
    # The queued notification is preserved for when a provider is configured.
    assert len(store.pending_notifications()) == 1


def test_run_due_cycle_claims_checks_and_expires(harness):
    store, service, state = harness
    alert = alerts.build_alert(name="cycle", preferences=_prefs(), now=NOW)
    store.create_alert(alert)
    state.shows = [_show("Rakki Cinemas", "r1")]
    state.seat_maps = {"r1": _seat_map("r1", [AVAILABLE, AVAILABLE])}
    notifier = MockNotificationProvider()

    summary = monitor.run_due_cycle(
        store,
        lambda platform: service,
        notifier,
        worker_id="w1",
        now=NOW,
        pace_seconds=0,
    )
    assert summary["checked"] == 1
    assert summary["matches"] == 1
    assert summary["notifications"] == 1
    # The claim was released after the check.
    assert store.get_alert(alert.id).claimed_at is None

    # After the show window, a later cycle expires it.
    after = datetime(2026, 12, 18, 10, 0, tzinfo=IST)
    summary2 = monitor.run_due_cycle(
        store, lambda platform: service, notifier, worker_id="w1", now=after
    )
    assert summary2["expired"] == 1
    assert store.get_alert(alert.id).status == "expired"


def test_telegram_duplicate_match_is_delivered_only_once(harness):
    """End-to-end with the real Telegram provider (fake HTTP): a repeated match
    on the default 'once' mode must not send a second Telegram message."""
    import json as _json

    from seatfinder.notifications import TelegramProvider

    store, service, state = harness
    alert = alerts.build_alert(name="tg-dup", preferences=_prefs(), now=NOW)
    store.create_alert(alert)

    sends = {"n": 0}

    def opener(request, timeout):
        sends["n"] += 1

        class _Resp:
            status = 200

            def read(self):
                return _json.dumps({"ok": True}).encode("utf-8")

            def close(self):
                pass

        return _Resp()

    notifier = TelegramProvider(
        bot_token="123:tok", chat_id="42", min_interval=0, opener=opener
    )

    state.shows = [_show("Rakki Cinemas", "r1")]
    state.seat_maps = {"r1": _seat_map("r1", [AVAILABLE, AVAILABLE])}

    _check(store, service, store.get_alert(alert.id))
    assert monitor.process_outbox(store, notifier, now=NOW) == 1
    # The same match on a later check must not enqueue or send again.
    _check(store, service, store.get_alert(alert.id))
    assert monitor.process_outbox(store, notifier, now=NOW) == 0
    assert sends["n"] == 1


def test_priority_mode_notifies_again_for_a_higher_priority_theatre(harness):
    """Lower-priority theatre matches first; when the higher-priority (manually
    added) theatre later gains seats, a second, priority-aware notification is
    sent — and unchanged availability never re-notifies."""
    store, service, state = harness
    alert = alerts.build_alert(
        name="priority-mode",
        preferences=_prefs(theatres=("Kamala Cinemas", "The Vijay Park Multiplex")),
        notify_mode=alerts.NOTIFY_PRIORITY,
        now=NOW,
        manual_theatres=["Kamala Cinemas"],
    )
    store.create_alert(alert)
    notifier = MockNotificationProvider()

    # 1) Only the lower-priority theatre (Vijay Park, #2) has matching seats.
    state.shows = [_show("The Vijay Park Multiplex", "v1")]
    state.seat_maps = {"v1": _seat_map("v1", [AVAILABLE, AVAILABLE])}
    _check(store, service, store.get_alert(alert.id))
    assert monitor.process_outbox(store, notifier, now=NOW) == 1
    assert len(notifier.sent) == 1
    assert "Vijay Park" in notifier.sent[0].body
    assert "higher-priority" not in notifier.sent[0].body.lower()

    # Unchanged availability -> no repeat notification.
    _check(store, service, store.get_alert(alert.id))
    assert monitor.process_outbox(store, notifier, now=NOW) == 0
    assert len(notifier.sent) == 1

    # 2) The higher-priority manually-added theatre (Kamala, #1) now matches too.
    state.shows = [
        _show("Kamala Cinemas", "k1"),
        _show("The Vijay Park Multiplex", "v1"),
    ]
    state.seat_maps = {
        "k1": _seat_map("k1", [AVAILABLE, AVAILABLE]),
        "v1": _seat_map("v1", [AVAILABLE, AVAILABLE]),
    }
    _check(store, service, store.get_alert(alert.id))
    assert monitor.process_outbox(store, notifier, now=NOW) == 1
    assert len(notifier.sent) == 2
    assert "Kamala Cinemas" in notifier.sent[1].body
    assert "higher-priority theatre is now available" in notifier.sent[1].body

    # 3) Kamala still the best match -> no further notification.
    _check(store, service, store.get_alert(alert.id))
    assert monitor.process_outbox(store, notifier, now=NOW) == 0
    assert len(notifier.sent) == 2


def test_priority_mode_dedup_persists_across_restart(harness, tmp_path):
    store, service, state = harness
    alert = alerts.build_alert(
        name="priority-restart",
        preferences=_prefs(theatres=("Kamala Cinemas", "The Vijay Park Multiplex")),
        notify_mode=alerts.NOTIFY_PRIORITY,
        now=NOW,
    )
    store.create_alert(alert)
    state.shows = [_show("The Vijay Park Multiplex", "v1")]
    state.seat_maps = {"v1": _seat_map("v1", [AVAILABLE, AVAILABLE])}
    _check(store, service, store.get_alert(alert.id))
    assert monitor.process_outbox(store, MockNotificationProvider(), now=NOW) == 1

    # Reopen the database (worker restart) on the same file and re-check the
    # same availability. The priority-2 fingerprint persisted, so there is no
    # duplicate notification.
    reopened = storage.AlertStore(tmp_path / "alerts.db")
    later = NOW + timedelta(minutes=10)
    monitor.check_alert(
        reopened, service, reopened.get_alert(alert.id), now=later, pace_seconds=0
    )
    assert monitor.process_outbox(reopened, MockNotificationProvider(), now=later) == 0
    reopened.close()


def test_manual_check_requested_during_a_running_check_is_not_lost(
    harness, monkeypatch
):
    store, service, state = harness
    alert = alerts.build_alert(name="manual-race", preferences=_prefs(), now=NOW)
    store.create_alert(alert)
    state.shows = [_show("Rakki Cinemas", "r1")]
    state.seat_maps = {"r1": _seat_map("r1", [AVAILABLE, AVAILABLE])}

    later = NOW + timedelta(seconds=30)
    real_run = monitor.search.run_search

    def racing_run(*args, **kwargs):
        result = real_run(*args, **kwargs)
        store.mark_due_now(alert.id, now=later)  # user clicks Check now mid-check
        return result

    monkeypatch.setattr(monitor.search, "run_search", racing_run)
    monitor.check_alert(
        store, service, store.get_alert(alert.id), now=NOW, pace_seconds=0
    )

    got = store.get_alert(alert.id)
    # The manual request survived and the alert is due again promptly, not a
    # full interval later.
    assert got.manual_check_at is not None
    assert alerts.parse_iso(got.next_check_at) <= later
    assert alert.id in store.due_alert_ids(now=later + timedelta(seconds=1))


def test_manual_check_while_idle_runs_then_clears_flag(harness):
    store, service, state = harness
    alert = alerts.build_alert(name="manual-idle", preferences=_prefs(), now=NOW)
    store.create_alert(alert)
    store.mark_due_now(alert.id, now=NOW)  # Check now while idle
    assert store.get_alert(alert.id).manual_check_at is not None

    state.shows = [_show("Rakki Cinemas", "r1")]
    state.seat_maps = {"r1": _seat_map("r1", [AVAILABLE, AVAILABLE])}
    later = NOW + timedelta(seconds=5)
    monitor.check_alert(
        store, service, store.get_alert(alert.id), now=later, pace_seconds=0
    )
    # The check serviced the request, so the flag is cleared.
    assert store.get_alert(alert.id).manual_check_at is None


def test_manual_check_during_provider_down_respects_backoff(harness):
    store, service, state = harness
    alert = alerts.build_alert(name="manual-down", preferences=_prefs(), now=NOW)
    store.create_alert(alert)
    # A manual request that arrives mid-check (timestamp after this check start).
    later = NOW + timedelta(seconds=30)
    store.mark_due_now(alert.id, now=later)
    state.shows = UpstreamError("provider down")

    monitor.check_alert(
        store, service, store.get_alert(alert.id), now=NOW, pace_seconds=0
    )
    got = store.get_alert(alert.id)
    # The request is not lost, but we do NOT force an immediate retry against a
    # failing provider: the back-off schedule stands.
    assert got.manual_check_at is not None
    assert got.failure_streak == 1
    assert alerts.parse_iso(got.next_check_at) > later


def test_repeated_check_now_during_active_check_coalesces(harness):
    store, _service, _state = harness
    alert = alerts.build_alert(name="coalesce", preferences=_prefs(), now=NOW)
    store.create_alert(alert)
    # Simulate an in-progress check by claiming the alert.
    assert store.claim_alert(alert.id, "w1", now=NOW)
    # Repeated clicks while it is "Checking".
    store.mark_due_now(alert.id, now=NOW + timedelta(seconds=5))
    store.mark_due_now(alert.id, now=NOW + timedelta(seconds=7))
    # No overlapping check: a claimed alert is not eligible for a second check.
    assert alert.id not in store.due_alert_ids(now=NOW + timedelta(seconds=10))
    # A single pending request is recorded, not an unbounded queue.
    assert store.get_alert(alert.id).manual_check_at is not None


def test_schedule_next_backoff_is_bounded():
    alert = alerts.build_alert(name="b", preferences=_prefs(), now=NOW)
    alert.failure_streak = 20  # pathological
    next_at, streak = monitor._schedule_next(alert, alerts.OUTCOME_PROVIDER_DOWN, NOW)
    delay = (alerts.parse_iso(next_at) - NOW).total_seconds()
    assert delay <= monitor.MAX_BACKOFF_SECONDS
    assert streak == 21
    # A good outcome resets the streak and uses the plain interval.
    next_ok, streak_ok = monitor._schedule_next(alert, alerts.OUTCOME_MATCH, NOW)
    assert streak_ok == 0
    assert (alerts.parse_iso(next_ok) - NOW).total_seconds() == alert.interval_seconds
