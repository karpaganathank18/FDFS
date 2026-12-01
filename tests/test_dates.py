"""Offline tests for the movie-based date suggestion logic."""

from seatfinder import dates

TODAY = "2026-12-01"


def test_released_movie_defaults_to_today():
    s = dates.suggest_date(TODAY, "2026-11-01", [])
    assert s.date == TODAY
    assert s.reason == dates.DATE_TODAY


def test_movie_releasing_today_defaults_to_today():
    s = dates.suggest_date(TODAY, TODAY, [])
    assert s.date == TODAY
    assert s.reason == dates.DATE_TODAY


def test_upcoming_movie_defaults_to_release_date():
    s = dates.suggest_date(TODAY, "2026-12-17", [])
    assert s.date == "2026-12-17"
    assert s.reason == dates.DATE_RELEASE
    assert "not confirmed" in (s.message or "")


def test_verified_first_show_date_takes_precedence_for_upcoming():
    s = dates.suggest_date(TODAY, "2026-12-10", ["2026-12-04", "2026-12-10"])
    assert s.date == "2026-12-04"  # earliest verified show date wins over release
    assert s.reason == dates.DATE_SHOW


def test_missing_release_and_show_dates_defaults_today_with_note():
    s = dates.suggest_date(TODAY, None, [])
    assert s.date == TODAY
    assert s.reason == dates.DATE_UNKNOWN
    assert "unavailable" in (s.message or "").lower()


def test_released_with_no_show_today_suggests_next_date():
    s = dates.suggest_date(TODAY, "2026-11-01", ["2026-12-03", "2026-12-05"])
    assert s.date == "2026-12-03"
    assert s.reason == dates.DATE_NEXT_SHOW


def test_released_with_show_today_uses_today():
    s = dates.suggest_date(TODAY, "2026-11-01", ["2026-12-01", "2026-12-02"])
    assert s.date == TODAY
    assert s.reason == dates.DATE_TODAY


def test_switching_between_two_upcoming_movies():
    a = dates.suggest_date(TODAY, "2026-12-17", [])
    b = dates.suggest_date(TODAY, "2026-12-04", ["2026-12-04"])
    assert a.date == "2026-12-17"
    assert b.date == "2026-12-04"
    assert a.date != b.date


def test_switch_from_upcoming_to_released():
    upcoming = dates.suggest_date(TODAY, "2026-12-17", [])
    released = dates.suggest_date(TODAY, "2026-10-01", [])
    assert upcoming.date == "2026-12-17"
    assert released.date == TODAY


def test_today_ist_is_valid_iso_date():
    value = dates.today_ist()
    # YYYY-MM-DD, parseable, and in IST (not crashing around midnight).
    from datetime import date

    assert date.fromisoformat(value)
