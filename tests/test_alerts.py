"""Offline tests for alert models, snapshots, validation and expiry."""

from datetime import datetime, timedelta, timezone

from seatfinder import alerts
from seatfinder.preferences import (
    Preferences,
    SelectedMovie,
    TheatrePreference,
    TimeWindow,
)

IST = timezone(timedelta(hours=5, minutes=30))


def _prefs(**overrides):
    base = {
        "city": "Chennai",
        "movie": SelectedMovie(
            title="Avengers: Doomsday",
            district_content_id="176735",
            bms_event_code="ET000",
        ),
        "date": "2026-12-17",
        "theatres": [
            TheatrePreference(name="Rakki Cinemas"),
            TheatrePreference(name="Devi Cinemas", aliases=["Devi"]),
        ],
        "languages": ["Tamil", "English"],
        "include_unknown_languages": False,
        "time_windows": [TimeWindow(360, 720, "Morning")],
        "min_adjacent_seats": 2,
    }
    base.update(overrides)
    return Preferences(**base)


def test_snapshot_round_trips_every_field():
    prefs = _prefs()
    snap = alerts.snapshot_from_preferences(
        prefs, platform="both", manual_theatres=["Rakki Cinemas"]
    )
    assert snap["manual_theatres"] == ["Rakki Cinemas"]
    assert snap["platform"] == "both"

    rebuilt = alerts.preferences_from_snapshot(snap)
    assert rebuilt.city == prefs.city
    assert rebuilt.date == prefs.date
    assert rebuilt.movie.district_content_id == "176735"
    assert rebuilt.movie.bms_event_code == "ET000"
    assert [t.name for t in rebuilt.theatres] == ["Rakki Cinemas", "Devi Cinemas"]
    assert rebuilt.theatres[1].aliases == ["Devi"]
    assert rebuilt.languages == ["Tamil", "English"]
    assert [(w.start_minute, w.end_minute, w.label) for w in rebuilt.time_windows] == [
        (360, 720, "Morning")
    ]
    assert rebuilt.min_adjacent_seats == 2
    # The rebuilt preferences are still valid for the search engine.
    assert rebuilt.validate() == []


def test_build_alert_is_eligible_immediately_and_has_expiry():
    now = datetime(2026, 12, 1, 10, 0, tzinfo=IST)
    alert = alerts.build_alert(name="My alert", preferences=_prefs(), now=now)
    assert alert.status == alerts.STATUS_ACTIVE
    assert alert.next_check_at == alerts.to_iso(now)  # due right away
    assert alert.notify_reset_at == alerts.to_iso(now)
    assert alert.movie_key == "avengers doomsday"
    # Morning window ends at 12:00; +3h grace -> 15:00 on the show date.
    assert alert.expires_at == "2026-12-17T15:00:00+05:30"


def test_build_alert_defaults_name_to_movie_title():
    alert = alerts.build_alert(name="   ", preferences=_prefs())
    assert alert.name == "Avengers: Doomsday"


def test_interval_floor_is_enforced():
    alert = alerts.build_alert(name="x", preferences=_prefs(), interval_seconds=5)
    assert alert.interval_seconds == alerts.MIN_INTERVAL_SECONDS


def test_validate_new_alert_reports_problems():
    errors = alerts.validate_new_alert(
        name="",
        interval_seconds=30,
        notify_mode="sometimes",
        preferences=_prefs(),
    )
    joined = " ".join(errors)
    assert "name" in joined.lower()
    assert "interval" in joined.lower()
    assert "notification mode" in joined.lower()


def test_validate_new_alert_passes_for_good_input():
    errors = alerts.validate_new_alert(
        name="Doomsday Chennai",
        interval_seconds=300,
        notify_mode=alerts.NOTIFY_ONCE,
        preferences=_prefs(),
    )
    assert errors == []


def test_compute_expiry_handles_wrap_window():
    # A window that wraps past midnight is treated as running to end of day.
    snap = alerts.snapshot_from_preferences(
        _prefs(time_windows=[TimeWindow(1320, 120, "Late")])
    )
    expiry = alerts.compute_expiry(snap)
    # 24:00 + 3h grace -> 03:00 the following day.
    assert expiry == "2026-12-18T03:00:00+05:30"


def test_is_expired_before_and_after():
    snap = alerts.snapshot_from_preferences(_prefs())
    expiry = alerts.compute_expiry(snap)
    before = datetime(2026, 12, 17, 14, 0, tzinfo=IST)
    after = datetime(2026, 12, 17, 16, 0, tzinfo=IST)
    assert alerts.is_expired(expiry, before) is False
    assert alerts.is_expired(expiry, after) is True


def test_match_fingerprint_is_stable_and_seat_agnostic():
    fp1 = alerts.match_fingerprint("a1", "bms", "show9", 2)
    fp2 = alerts.match_fingerprint("a1", "bms", "show9", 2)
    fp3 = alerts.match_fingerprint("a1", "bms", "show9", 3)
    assert fp1 == fp2  # same conditions -> same fingerprint
    assert fp1 != fp3  # a different seat requirement is a different match


def test_display_status_separates_concerns():
    now = datetime(2026, 12, 1, 10, 0, tzinfo=IST)
    assert (
        alerts.display_status(
            status="paused", claimed_at=None, last_outcome=None, now=now
        )
        == "Paused"
    )
    assert (
        alerts.display_status(
            status="active",
            claimed_at=alerts.to_iso(now),
            last_outcome=alerts.OUTCOME_MATCH,
            now=now,
        )
        == "Checking"  # a running check wins over the last outcome
    )
    assert (
        alerts.display_status(
            status="active",
            claimed_at=None,
            last_outcome=alerts.OUTCOME_PROVIDER_DOWN,
            now=now,
        )
        == "Provider unavailable"
    )
    assert (
        alerts.display_status(
            status="active",
            claimed_at=None,
            last_outcome=alerts.OUTCOME_MATCH,
            last_notification_status="failed",
            now=now,
        )
        == "Notification failed"  # notification state is tracked separately
    )
