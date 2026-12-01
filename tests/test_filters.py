"""Offline tests for the pure show filters (no network)."""

from seatfinder import filters
from seatfinder.models import Show
from seatfinder.preferences import (
    Preferences,
    SelectedMovie,
    TheatrePreference,
    TimeWindow,
    named_window,
)


def _show(
    venue_name="Devi Cinemas",
    starts_at="2026-12-17T09:30+05:30",
    language="Tamil",
    platform="district",
    show_id=None,
):
    sid = show_id or f"{platform}|{venue_name}|{starts_at}"
    return Show(
        platform=platform,
        show_id=sid,
        movie_title="Avengers: Doomsday",
        city="Chennai",
        venue_id=venue_name,
        venue_name=venue_name,
        screen="SCREEN 1",
        starts_at=starts_at,
        language=language,
    )


# --------------------------------------------------------------------------- #
# Theatre matching
# --------------------------------------------------------------------------- #


def test_theatre_token_match_is_not_a_substring_match():
    # "Ega Cinemas" must NOT match a venue called "Egatoor ..." (req. 4).
    ega = TheatrePreference(name="Ega Cinemas")
    assert filters.theatre_matches("Ega Cinemas: Chennai (Kilpauk)", ega) is True
    assert filters.theatre_matches("Egatoor Grand Mall Cinemas", ega) is False


def test_theatre_alias_matching():
    pref = TheatrePreference(name="Devi Cinemas", aliases=["Sri Devi Theatre"])
    assert filters.theatre_matches("Sri Devi Theatre, Chennai", pref) is True
    assert filters.theatre_matches("Devi Cineplex RS Puram", pref) is True


def test_multi_theatre_filter_and_grouping():
    prefs = [
        TheatrePreference(name="Devi Cinemas"),
        TheatrePreference(name="Ega Cinemas"),
        TheatrePreference(name="Rohini Silver Screens"),
    ]
    shows = [
        _show(venue_name="Devi Cinemas: Chennai"),
        _show(venue_name="Ega Cinemas: Chennai"),
        _show(venue_name="PVR Grand Galada"),  # not preferred
        _show(venue_name="Rohini Silver Screens: Chennai"),
    ]
    kept = filters.filter_by_theatres(shows, prefs)
    assert len(kept) == 3
    assert all("PVR" not in s.venue_name for s in kept)

    groups = filters.group_by_theatre(shows, prefs)
    assert [len(g) for g in groups] == [1, 1, 1]
    assert groups[0][0].venue_name.startswith("Devi")
    assert groups[1][0].venue_name.startswith("Ega")


# --------------------------------------------------------------------------- #
# Language
# --------------------------------------------------------------------------- #


def test_language_filter_keeps_only_selected():
    shows = [
        _show(language="Tamil"),
        _show(language="English"),
        _show(language="Hindi"),
    ]
    kept = filters.filter_by_language(shows, ["Tamil", "English"], False)
    assert {s.language for s in kept} == {"Tamil", "English"}


def test_unknown_language_handling():
    unknown = _show(language="")
    # Empty language is treated as Unknown, not Tamil/English.
    assert filters.language_matches(unknown, ["Tamil", "English"], False) is False
    assert filters.language_matches(unknown, ["Tamil", "English"], True) is True
    assert filters.show_language(unknown) is None


# --------------------------------------------------------------------------- #
# Time (IST) and overlapping windows
# --------------------------------------------------------------------------- #


def test_time_boundaries_are_inclusive_start_exclusive_end():
    morning = named_window("Morning (6 AM-12 PM)")  # [360, 720)
    at_six = _show(starts_at="2026-12-17T06:00+05:30")
    at_noon = _show(starts_at="2026-12-17T12:00+05:30")
    assert morning.contains(filters.show_minute_of_day(at_six)) is True  # 06:00 in
    assert morning.contains(filters.show_minute_of_day(at_noon)) is False  # 12:00 out


def test_ist_conversion_from_non_ist_offset():
    # 04:00 UTC == 09:30 IST -> should land in the morning window.
    show = _show(starts_at="2026-12-17T04:00:00+00:00")
    assert filters.show_minute_of_day(show) == 9 * 60 + 30


def test_midnight_show_is_early_morning():
    show = _show(starts_at="2026-12-17T00:35+05:30")
    early = named_window("Early morning (12 AM-6 AM)")
    assert early.contains(filters.show_minute_of_day(show)) is True


def test_overlapping_time_windows_do_not_duplicate():
    afternoon = named_window("Afternoon (12 PM-6 PM)")  # [720, 1080)
    aft_eve = named_window("Afternoon and evening (1 PM-10 PM)")  # [780, 1320)
    show = _show(starts_at="2026-12-17T14:00+05:30")  # 14:00 is in both
    kept = filters.filter_by_time([show], [afternoon, aft_eve])
    assert len(kept) == 1  # kept once, not twice


def test_custom_window_wrapping_past_midnight():
    window = TimeWindow(start_minute=22 * 60, end_minute=2 * 60, label="22:00-02:00")
    assert window.contains(23 * 60) is True
    assert window.contains(1 * 60) is True
    assert window.contains(12 * 60) is False


# --------------------------------------------------------------------------- #
# Date
# --------------------------------------------------------------------------- #


def test_date_filter():
    shows = [
        _show(starts_at="2026-12-17T09:30+05:30"),
        _show(starts_at="2026-12-18T09:30+05:30"),
    ]
    kept = filters.filter_by_date(shows, "2026-12-17")
    assert len(kept) == 1
    assert kept[0].starts_at.startswith("2026-12-17")


def test_eligible_shows_applies_every_filter():
    prefs = Preferences(
        city="Chennai",
        movie=SelectedMovie(title="Avengers: Doomsday", district_content_id="176735"),
        date="2026-12-17",
        theatres=[TheatrePreference(name="Devi Cinemas")],
        languages=["Tamil"],
        include_unknown_languages=False,
        time_windows=[named_window("Morning (6 AM-12 PM)")],
        min_adjacent_seats=2,
    )
    shows = [
        _show(venue_name="Devi Cinemas", language="Tamil"),  # keep
        _show(venue_name="Devi Cinemas", language="English"),  # wrong language
        _show(venue_name="PVR", language="Tamil"),  # wrong theatre
        _show(
            venue_name="Devi Cinemas",
            language="Tamil",
            starts_at="2026-12-17T20:00+05:30",
        ),  # wrong time
        _show(
            venue_name="Devi Cinemas",
            language="Tamil",
            starts_at="2026-12-18T09:30+05:30",
        ),  # wrong date
    ]
    kept = filters.eligible_shows(shows, prefs)
    assert len(kept) == 1
    assert kept[0].language == "Tamil"
    assert kept[0].starts_at == "2026-12-17T09:30+05:30"
