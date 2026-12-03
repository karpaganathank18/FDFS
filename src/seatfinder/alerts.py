"""Alert models, validation and preference snapshots (Phase 2).

An *alert* is a saved copy of everything the user chose on the Explore page,
plus a few monitoring settings (how often to check, when to stop, how to
notify). The background worker reads these alerts and checks them on a
schedule.

This module is deliberately plain Python: no network calls, no Streamlit and
no SQLite. It only knows how to

* turn a validated :class:`~seatfinder.preferences.Preferences` into a plain
  dictionary (a *snapshot*) that can be stored as JSON, and back again,
* describe one :class:`Alert`,
* validate the extra alert settings, and
* work out when an alert should expire and what its human-readable status is.

Keeping it free of I/O means every rule here is easy to unit-test offline and
is shared by the UI, the storage layer and the worker.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from .catalog import normalize
from .preferences import (
    Preferences,
    SelectedMovie,
    TheatrePreference,
    TimeWindow,
)

IST = timezone(timedelta(hours=5, minutes=30))

# Current snapshot format. Bump this if the snapshot shape ever changes so the
# loader can migrate old rows instead of crashing.
SNAPSHOT_VERSION = 1

# --- Lifecycle status (what the *alert* is doing) --------------------------- #
STATUS_ACTIVE = "active"
STATUS_PAUSED = "paused"
STATUS_EXPIRED = "expired"
LIFECYCLE_STATUSES = {STATUS_ACTIVE, STATUS_PAUSED, STATUS_EXPIRED}

# --- Availability outcome (what the last *check* found) --------------------- #
# Kept separate from the lifecycle status on purpose: a provider failure is not
# the same as "no seats", and neither changes whether the alert is active.
OUTCOME_MATCH = "match"  # confirmed adjacent-seat block
OUTCOME_NO_BLOCK = "no_block"  # shows listed, no adjacent block yet
OUTCOME_WAITING = "waiting"  # no eligible shows / bookings not open yet
OUTCOME_PROVIDER_DOWN = "provider_unavailable"  # provider refused/unreachable
OUTCOME_ERROR = "error"  # unexpected failure while checking

# --- Notification mode ------------------------------------------------------ #
NOTIFY_ONCE = "once"  # notify on the first confirmed match, then stop
NOTIFY_RECURRING = "recurring"  # notify when a genuinely new matching show opens
# Notify again when a *higher-priority* theatre later gains matching seats, even
# if a lower-priority theatre already notified. Still de-duplicated per priority
# level, so unchanged availability is never re-notified.
NOTIFY_PRIORITY = "priority"
NOTIFY_MODES = {NOTIFY_ONCE, NOTIFY_RECURRING, NOTIFY_PRIORITY}

# --- Monitoring intervals --------------------------------------------------- #
# A conservative five-minute default. We never offer aggressive second-by-second
# polling: the floor is five minutes so the worker scrapes no faster than a
# person refreshing (see AGENTS.md).
DEFAULT_INTERVAL_SECONDS = 300
MIN_INTERVAL_SECONDS = 300

# (label, seconds) choices offered in the UI, slowest cadence first.
INTERVAL_CHOICES: list[tuple[str, int]] = [
    ("Every 5 minutes", 300),
    ("Every 10 minutes", 600),
    ("Every 15 minutes", 900),
    ("Every 30 minutes", 1800),
    ("Every hour", 3600),
]

# How long after the last selected time window a show is still worth watching.
# A show that starts at the edge of the window is still relevant while it plays.
EXPIRY_GRACE = timedelta(hours=3)

# A claim older than this is treated as a crashed/interrupted check and reset.
CLAIM_STALE_AFTER = timedelta(minutes=10)

# If no check has started this recently, the per-card status is not shown as
# "Checking" even when a claim flag is set.
CHECKING_STALE_AFTER = timedelta(minutes=10)


def now_ist() -> datetime:
    """Current time as a timezone-aware IST datetime."""
    return datetime.now(IST)


def to_iso(moment: datetime) -> str:
    """Format a datetime as an IST ISO-8601 string with seconds precision.

    All stored timestamps use this one format and the +05:30 offset, so a plain
    text comparison in SQL is also a correct chronological comparison.
    """
    return moment.astimezone(IST).isoformat(timespec="seconds")


def parse_iso(value: str | None) -> datetime | None:
    """Parse an ISO timestamp back to a datetime, or None if it is empty/bad."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=IST)
    return parsed.astimezone(IST)


def new_id(prefix: str) -> str:
    """A short, unique id with a readable prefix (e.g. ``alert_1a2b3c4d``)."""
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


# --------------------------------------------------------------------------- #
# Preference snapshots
# --------------------------------------------------------------------------- #


def snapshot_from_preferences(
    preferences: Preferences,
    *,
    platform: str = "both",
    manual_theatres: list[str] | None = None,
) -> dict[str, Any]:
    """Turn validated ``Preferences`` into a JSON-serialisable snapshot.

    ``manual_theatres`` records which theatres the user typed in by hand (so the
    UI can show them). Monitoring always uses the full ``theatres`` list, so a
    manually added theatre is never dropped just because it had no shows when
    the alert was created.
    """
    manual = list(manual_theatres or [])
    return {
        "version": SNAPSHOT_VERSION,
        "city": preferences.city,
        "movie": {
            "title": preferences.movie.title,
            "bms_event_code": preferences.movie.bms_event_code,
            "bms_slug": preferences.movie.bms_slug,
            "district_content_id": preferences.movie.district_content_id,
            "district_slug": preferences.movie.district_slug,
            "language": preferences.movie.language,
        },
        "date": preferences.date,
        "theatres": [
            {"name": t.name, "aliases": list(t.aliases)} for t in preferences.theatres
        ],
        "manual_theatres": manual,
        "languages": list(preferences.languages),
        "include_unknown_languages": bool(preferences.include_unknown_languages),
        "time_windows": [
            {
                "start_minute": w.start_minute,
                "end_minute": w.end_minute,
                "label": w.label,
            }
            for w in preferences.time_windows
        ],
        "min_adjacent_seats": int(preferences.min_adjacent_seats),
        "platform": platform if platform in {"both", "bms", "district"} else "both",
    }


def preferences_from_snapshot(snapshot: dict[str, Any]) -> Preferences:
    """Rebuild a ``Preferences`` object from a stored snapshot.

    This is what the worker calls before every check, so the search runs against
    exactly the choices the user saved, independent of anything happening on the
    Explore page right now.
    """
    movie = snapshot.get("movie") or {}
    windows = [
        TimeWindow(
            start_minute=int(w.get("start_minute", 0)),
            end_minute=int(w.get("end_minute", 0)),
            label=str(w.get("label", "")),
        )
        for w in snapshot.get("time_windows") or []
    ]
    theatres = [
        TheatrePreference(name=t.get("name", ""), aliases=list(t.get("aliases") or []))
        for t in snapshot.get("theatres") or []
    ]
    return Preferences(
        city=snapshot.get("city", ""),
        movie=SelectedMovie(
            title=movie.get("title", ""),
            bms_event_code=movie.get("bms_event_code"),
            bms_slug=movie.get("bms_slug"),
            district_content_id=movie.get("district_content_id"),
            district_slug=movie.get("district_slug"),
            language=movie.get("language"),
        ),
        date=snapshot.get("date", ""),
        theatres=theatres,
        languages=list(snapshot.get("languages") or []),
        include_unknown_languages=bool(snapshot.get("include_unknown_languages")),
        time_windows=windows,
        min_adjacent_seats=int(snapshot.get("min_adjacent_seats", 2)),
    )


def snapshot_platform(snapshot: dict[str, Any]) -> str:
    platform = snapshot.get("platform")
    return platform if platform in {"both", "bms", "district"} else "both"


# --------------------------------------------------------------------------- #
# Expiry
# --------------------------------------------------------------------------- #


def _last_window_end_minute(snapshot: dict[str, Any]) -> int:
    """Latest end-of-day minute among the saved time windows.

    A window that wraps past midnight (end <= start) is treated as running to
    the end of the day so the alert is not expired too early.
    """
    windows = snapshot.get("time_windows") or []
    if not windows:
        return 1440
    ends: list[int] = []
    for window in windows:
        start = int(window.get("start_minute", 0))
        end = int(window.get("end_minute", 1440))
        ends.append(1440 if end <= start else end)
    return max(ends) if ends else 1440


def compute_expiry(snapshot: dict[str, Any]) -> str | None:
    """When this alert should stop being monitored, as an IST ISO timestamp.

    The alert expires once the saved show date and its last selected time window
    have passed (plus a short grace so a show starting at the window edge is
    still watched while it plays). Returns ``None`` if the date is unparsable.
    """
    date_text = (snapshot.get("date") or "").strip()
    try:
        day = datetime.strptime(date_text, "%Y-%m-%d").date()
    except ValueError:
        return None
    end_minute = min(1440, _last_window_end_minute(snapshot))
    midnight = datetime(day.year, day.month, day.day, tzinfo=IST)
    expiry = midnight + timedelta(minutes=end_minute) + EXPIRY_GRACE
    return to_iso(expiry)


def is_expired(expires_at: str | None, now: datetime | None = None) -> bool:
    if not expires_at:
        return False
    moment = parse_iso(expires_at)
    if moment is None:
        return False
    return (now or now_ist()) >= moment


# --------------------------------------------------------------------------- #
# The Alert model
# --------------------------------------------------------------------------- #


@dataclass(slots=True)
class Alert:
    """One saved alert, mirroring a row in the ``alerts`` table."""

    id: str
    name: str
    city: str
    movie_title: str
    movie_key: str
    bms_event_code: str | None
    district_content_id: str | None
    preferences: dict[str, Any]
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS
    status: str = STATUS_ACTIVE
    notify_mode: str = NOTIFY_ONCE
    created_at: str = ""
    updated_at: str = ""
    last_checked_at: str | None = None
    next_check_at: str | None = None
    expires_at: str | None = None
    last_outcome: str | None = None
    claimed_at: str | None = None
    claimed_by: str | None = None
    failure_streak: int = 0
    notify_reset_at: str | None = None
    # When the user last pressed "Check now". Kept so a manual check requested
    # while a check is already running is honoured afterwards instead of lost.
    manual_check_at: str | None = None

    def preferences_obj(self) -> Preferences:
        return preferences_from_snapshot(self.preferences)

    def platform(self) -> str:
        return snapshot_platform(self.preferences)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "city": self.city,
            "movie_title": self.movie_title,
            "movie_key": self.movie_key,
            "bms_event_code": self.bms_event_code,
            "district_content_id": self.district_content_id,
            "preferences": self.preferences,
            "interval_seconds": self.interval_seconds,
            "status": self.status,
            "notify_mode": self.notify_mode,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "last_checked_at": self.last_checked_at,
            "next_check_at": self.next_check_at,
            "expires_at": self.expires_at,
            "last_outcome": self.last_outcome,
            "claimed_at": self.claimed_at,
            "claimed_by": self.claimed_by,
            "failure_streak": self.failure_streak,
            "notify_reset_at": self.notify_reset_at,
            "manual_check_at": self.manual_check_at,
        }


def build_alert(
    *,
    name: str,
    preferences: Preferences,
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS,
    notify_mode: str = NOTIFY_ONCE,
    platform: str = "both",
    manual_theatres: list[str] | None = None,
    expires_at: str | None = None,
    now: datetime | None = None,
) -> Alert:
    """Create a new :class:`Alert` from validated preferences.

    The new alert is eligible for its first check straight away
    (``next_check_at`` = now) and, unless an explicit expiry is given, expires
    automatically after its show window.
    """
    moment = now or now_ist()
    stamp = to_iso(moment)
    snapshot = snapshot_from_preferences(
        preferences, platform=platform, manual_theatres=manual_theatres
    )
    return Alert(
        id=new_id("alert"),
        name=(name or "").strip() or preferences.movie.title,
        city=preferences.city,
        movie_title=preferences.movie.title,
        movie_key=normalize(preferences.movie.title),
        bms_event_code=preferences.movie.bms_event_code,
        district_content_id=preferences.movie.district_content_id,
        preferences=snapshot,
        interval_seconds=max(MIN_INTERVAL_SECONDS, int(interval_seconds)),
        status=STATUS_ACTIVE,
        notify_mode=notify_mode if notify_mode in NOTIFY_MODES else NOTIFY_ONCE,
        created_at=stamp,
        updated_at=stamp,
        last_checked_at=None,
        next_check_at=stamp,
        expires_at=expires_at or compute_expiry(snapshot),
        last_outcome=None,
        claimed_at=None,
        claimed_by=None,
        failure_streak=0,
        notify_reset_at=stamp,
    )


# --------------------------------------------------------------------------- #
# Validation
# --------------------------------------------------------------------------- #


def allowed_interval(seconds: int) -> bool:
    return seconds >= MIN_INTERVAL_SECONDS


def validate_alert_settings(
    *, name: str, interval_seconds: int, notify_mode: str
) -> list[str]:
    """Check the extra alert settings (not the preferences themselves)."""
    errors: list[str] = []
    if not (name or "").strip():
        errors.append("Give the alert a name.")
    elif len(name.strip()) > 120:
        errors.append("Alert name is too long (keep it under 120 characters).")
    if not allowed_interval(int(interval_seconds)):
        errors.append(
            f"Monitoring interval must be at least {MIN_INTERVAL_SECONDS // 60} "
            "minutes to respect provider rate limits."
        )
    if notify_mode not in NOTIFY_MODES:
        errors.append("Choose a valid notification mode.")
    return errors


def validate_new_alert(
    *, name: str, interval_seconds: int, notify_mode: str, preferences: Preferences
) -> list[str]:
    """Validate both the preferences and the alert settings together."""
    errors = list(preferences.validate())
    errors.extend(
        validate_alert_settings(
            name=name, interval_seconds=interval_seconds, notify_mode=notify_mode
        )
    )
    return errors


# --------------------------------------------------------------------------- #
# Match fingerprint (for notification de-duplication)
# --------------------------------------------------------------------------- #


def match_fingerprint(
    alert_id: str, platform: str, show_id: str, min_seats: int
) -> str:
    """A stable id for "this alert matched this show for N adjacent seats".

    It deliberately leaves out the exact seat numbers and the total free-seat
    count, so a tiny change in availability does not look like a brand-new match
    and does not trigger a duplicate notification.
    """
    return f"{alert_id}|{platform}|{show_id}|seats>={min_seats}"


# --------------------------------------------------------------------------- #
# Human-readable status
# --------------------------------------------------------------------------- #


def display_status(
    *,
    status: str,
    claimed_at: str | None,
    last_outcome: str | None,
    last_notification_status: str | None = None,
    manual_check_at: str | None = None,
    now: datetime | None = None,
) -> str:
    """Combine lifecycle, last outcome and notification state into one label.

    Lifecycle (active/paused/expired), the last availability outcome and the
    last notification result are tracked separately; this is only the friendly
    phrase shown on a card.
    """
    if status == STATUS_PAUSED:
        return "Paused"
    if status == STATUS_EXPIRED:
        return "Expired"

    moment = now or now_ist()
    claimed = parse_iso(claimed_at)
    if claimed is not None and moment - claimed <= CHECKING_STALE_AFTER:
        return "Checking"

    # A manual "Check now" that has not yet been picked up by the worker.
    if manual_check_at:
        return "Queued"

    if last_notification_status == "failed":
        return "Notification failed"
    if last_outcome == OUTCOME_MATCH:
        return "Matching seats found"
    if last_outcome == OUTCOME_PROVIDER_DOWN:
        return "Provider unavailable"
    if last_outcome in {OUTCOME_WAITING, OUTCOME_NO_BLOCK}:
        return "Waiting for matching shows"
    if last_outcome == OUTCOME_ERROR:
        return "Check failed"
    return "Active"
