"""Offline tests for preference validation."""

from seatfinder.preferences import (
    Preferences,
    SelectedMovie,
    TheatrePreference,
    TimeWindow,
    named_window,
)


def _valid() -> Preferences:
    return Preferences(
        city="Chennai",
        movie=SelectedMovie(title="Avengers: Doomsday", district_content_id="176735"),
        date="2026-12-17",
        theatres=[TheatrePreference(name="Devi Cinemas")],
        languages=["Tamil"],
        include_unknown_languages=False,
        time_windows=[named_window("Morning (6 AM-12 PM)")],
        min_adjacent_seats=2,
    )


def test_valid_preferences_have_no_errors():
    assert _valid().validate() == []


def test_movie_without_identifier_is_rejected():
    prefs = _valid()
    prefs.movie = SelectedMovie(title="Some Unreleased Film")
    errors = prefs.validate()
    assert any("identifier" in e for e in errors)


def test_missing_language_and_unknown_is_rejected():
    prefs = _valid()
    prefs.languages = []
    prefs.include_unknown_languages = False
    assert any("language" in e.lower() for e in prefs.validate())
    # Allowing unknown languages makes an empty language list acceptable.
    prefs.include_unknown_languages = True
    assert all("language" not in e.lower() for e in prefs.validate())


def test_bad_date_and_seat_count_are_rejected():
    prefs = _valid()
    prefs.date = "17-12-2026"
    prefs.min_adjacent_seats = 11
    errors = prefs.validate()
    assert any("date" in e.lower() for e in errors)
    assert any("adjacent seats" in e.lower() for e in errors)


def test_duplicate_theatre_and_empty_windows_rejected():
    prefs = _valid()
    prefs.theatres = [
        TheatrePreference(name="Devi Cinemas"),
        TheatrePreference(name="devi cinemas"),
    ]
    prefs.time_windows = []
    errors = prefs.validate()
    assert any("more than once" in e for e in errors)
    assert any("time window" in e.lower() for e in errors)


def test_zero_length_window_rejected():
    prefs = _valid()
    prefs.time_windows = [TimeWindow(start_minute=600, end_minute=600, label="bad")]
    assert any("zero length" in e for e in prefs.validate())
