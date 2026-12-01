"""Offline tests for the priority-based search coordinator.

These tests never touch the network. We replace ``service.fetch_shows`` with a
prebuilt bundle and ``provider.fetch_seat_map`` with a stub that returns a
canned seat map (or raises) based on the show id. The real ``SeatService`` and
``find_blocks`` logic runs underneath, so this is a genuine integration test of
the search layer.
"""

from seatfinder import search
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
from seatfinder.preferences import (
    Preferences,
    SelectedMovie,
    TheatrePreference,
    named_window,
)
from seatfinder.service import SeatService, ShowBundle


def _service():
    return SeatService(Config(), platform="district")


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


def _show(venue, show_id, starts_at="2026-12-17T09:30+05:30", language="Tamil"):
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
        area_counts=[{"code": "A", "label": "PREMIUM", "price": 250}],
        refs={"cinema_id": venue, "session_id": show_id},
    )


def _seat_map(show_id, statuses):
    """Build a one-row seat map; statuses is a list like [AVAILABLE, BOOKED]."""
    seats = [
        Seat(
            row="A",
            number=str(i + 1),
            grid_position=i + 1,
            status=status,
            area_code="A",
            area_name="PREMIUM",
            price=250.0,
        )
        for i, status in enumerate(statuses)
    ]
    return SeatMap(
        platform="district",
        show_id=show_id,
        fetched_at="2026-01-01T00:00:00+05:30",
        areas=[SeatArea(code="A", name="PREMIUM", price=250.0)],
        rows=[SeatRow(label="A", order=1, seats=seats)],
    )


def _prefs(theatres, min_seats=2):
    return Preferences(
        city="Chennai",
        movie=SelectedMovie(title="Avengers: Doomsday", district_content_id="176735"),
        date="2026-12-17",
        theatres=[TheatrePreference(name=name) for name in theatres],
        languages=["Tamil", "English"],
        include_unknown_languages=False,
        time_windows=[named_window("Morning (6 AM-12 PM)")],
        min_adjacent_seats=min_seats,
    )


def _wire(service, monkeypatch, shows, seat_maps):
    """Stub fetch_shows and fetch_seat_map; return a list of fetched show ids."""
    bundle = ShowBundle(city=_city(), movie=_movie(), date="2026-12-17", shows=shows)
    monkeypatch.setattr(service, "fetch_shows", lambda *a, **k: bundle)

    calls: list[str] = []

    def fake_seat_map(city, movie, show):
        calls.append(show.show_id)
        value = seat_maps[show.show_id]
        if isinstance(value, Exception):
            raise value
        return value

    monkeypatch.setattr(service.providers["district"], "fetch_seat_map", fake_seat_map)
    return calls


def test_two_adjacent_seats_are_confirmed(monkeypatch):
    service = _service()
    shows = [_show("Devi Cinemas", "d1")]
    maps = {"d1": _seat_map("d1", [AVAILABLE, AVAILABLE, BOOKED])}
    _wire(service, monkeypatch, shows, maps)

    result = search.run_search(service, _prefs(["Devi Cinemas"]), pace_seconds=0)
    assert result.recommended is not None
    assert result.recommended.block_found is True
    assert result.recommended_priority == 1
    assert result.theatres[0].status == search.MATCH


def test_non_adjacent_available_seats_do_not_match(monkeypatch):
    service = _service()
    shows = [_show("Devi Cinemas", "d1")]
    # Two seats are free but a booked seat sits between them.
    maps = {"d1": _seat_map("d1", [AVAILABLE, BOOKED, AVAILABLE])}
    _wire(service, monkeypatch, shows, maps)

    result = search.run_search(service, _prefs(["Devi Cinemas"]), pace_seconds=0)
    assert result.recommended is None
    assert result.theatres[0].status == search.LISTED_NO_BLOCK


def test_full_evaluation_continues_after_first_match(monkeypatch):
    service = _service()
    shows = [
        _show("Devi Cinemas", "d1"),
        _show("Ega Cinemas", "e1"),
    ]
    maps = {
        "d1": _seat_map("d1", [AVAILABLE, AVAILABLE]),  # Devi matches
        "e1": _seat_map("e1", [AVAILABLE, AVAILABLE]),  # Ega also matches
    }
    calls = _wire(service, monkeypatch, shows, maps)

    result = search.run_search(
        service, _prefs(["Devi Cinemas", "Ega Cinemas"]), pace_seconds=0
    )
    # Recommendation still follows priority: Devi (priority 1).
    assert result.recommended_priority == 1
    assert result.recommended.show.venue_name == "Devi Cinemas"
    # But full evaluation means Ega IS also checked (no "Not checked").
    assert calls == ["d1", "e1"]
    assert result.theatres[1].status == search.MATCH
    assert result.theatres[1].status != search.NOT_CHECKED
    # Ega appears as a lower-priority alternative.
    assert [t.priority for t in result.alternatives] == [2]
    assert result.alternatives[0].name == "Ega Cinemas"


def test_all_eligible_theatre_statuses_are_recorded(monkeypatch):
    service = _service()
    shows = [
        _show("Devi Cinemas", "d1"),  # will match
        _show("Ega Cinemas", "e1"),  # no adjacent block
        _show("Rohini Silver Screens", "r1"),  # seat request fails
        # Sapna has a show but it is filtered out (evening, wrong window)
        _show("Sapna", "s1", starts_at="2026-12-17T20:00+05:30"),
    ]
    maps = {
        "d1": _seat_map("d1", [AVAILABLE, AVAILABLE]),
        "e1": _seat_map("e1", [AVAILABLE, BOOKED, AVAILABLE]),
        "r1": UpstreamError("seat map failed"),
    }
    calls = _wire(service, monkeypatch, shows, maps)

    prefs = _prefs(
        ["Devi Cinemas", "Ega Cinemas", "Rohini Silver Screens", "Sapna", "PVR"]
    )
    result = search.run_search(service, prefs, pace_seconds=0)
    by_name = {t.name: t.status for t in result.theatres}
    assert by_name["Devi Cinemas"] == search.MATCH
    assert by_name["Ega Cinemas"] == search.LISTED_NO_BLOCK
    assert by_name["Rohini Silver Screens"] == search.SEAT_UNKNOWN
    assert by_name["Sapna"] == search.LISTED_NOT_ELIGIBLE  # filtered out, not checked
    assert by_name["PVR"] == search.NOT_LISTED  # no show at all
    # Filtered-out / not-listed theatres triggered no seat requests.
    assert "s1" not in calls
    # No theatre is left as "not checked".
    assert all(t.status != search.NOT_CHECKED for t in result.theatres)


def test_lower_priority_match_when_higher_has_no_block(monkeypatch):
    service = _service()
    shows = [
        _show("Devi Cinemas", "d1"),
        _show("Ega Cinemas", "e1"),
    ]
    maps = {
        "d1": _seat_map("d1", [AVAILABLE, BOOKED, AVAILABLE]),  # no adjacent pair
        "e1": _seat_map("e1", [AVAILABLE, AVAILABLE]),  # match
    }
    calls = _wire(service, monkeypatch, shows, maps)

    result = search.run_search(
        service, _prefs(["Devi Cinemas", "Ega Cinemas"]), pace_seconds=0
    )
    assert result.recommended_priority == 2
    assert result.recommended.show.venue_name == "Ega Cinemas"
    assert calls == ["d1", "e1"]
    assert result.theatres[0].status == search.LISTED_NO_BLOCK


def test_higher_priority_failure_vs_lower_priority_confirmed(monkeypatch):
    service = _service()
    shows = [
        _show("Devi Cinemas", "d1"),
        _show("Ega Cinemas", "e1"),
    ]
    maps = {
        "d1": UpstreamError("District seat map failed"),  # uncertain
        "e1": _seat_map("e1", [AVAILABLE, AVAILABLE]),  # confirmed match
    }
    _wire(service, monkeypatch, shows, maps)

    result = search.run_search(
        service, _prefs(["Devi Cinemas", "Ega Cinemas"]), pace_seconds=0
    )
    assert result.recommended_priority == 2
    # Devi could not be confirmed; it must be flagged as uncertain, not empty.
    assert result.theatres[0].status == search.SEAT_UNKNOWN
    assert "Devi Cinemas" in result.uncertain_before_recommendation


def test_no_matching_shows(monkeypatch):
    service = _service()
    shows = [_show("PVR Grand", "p1")]  # not a preferred theatre
    _wire(service, monkeypatch, shows, {})

    result = search.run_search(service, _prefs(["Devi Cinemas"]), pace_seconds=0)
    assert result.recommended is None
    assert result.theatres[0].status == search.NOT_LISTED


def test_provider_failure_marks_theatre_unknown(monkeypatch):
    service = _service()
    shows = [_show("Devi Cinemas", "d1")]
    maps = {"d1": UpstreamError("timeout")}
    _wire(service, monkeypatch, shows, maps)

    result = search.run_search(service, _prefs(["Devi Cinemas"]), pace_seconds=0)
    assert result.recommended is None
    assert result.theatres[0].status == search.SEAT_UNKNOWN
    assert result.theatres[0].checks[0].seat_error is not None


def test_filtered_out_shows_trigger_no_seat_calls(monkeypatch):
    service = _service()
    shows = [
        # Right theatre but wrong time (evening, filtered out by morning window).
        _show("Devi Cinemas", "d_evening", starts_at="2026-12-17T20:00+05:30"),
        # Right theatre but wrong language.
        _show("Devi Cinemas", "d_hindi", language="Hindi"),
    ]
    calls = _wire(service, monkeypatch, shows, {})

    result = search.run_search(service, _prefs(["Devi Cinemas"]), pace_seconds=0)
    # No eligible shows -> no seat-map requests at all.
    assert calls == []
    assert result.theatres[0].status == search.LISTED_NOT_ELIGIBLE


def test_fetch_shows_failure_is_reported_cleanly(monkeypatch):
    service = _service()

    def boom(*a, **k):
        raise UpstreamError("both providers down")

    monkeypatch.setattr(service, "fetch_shows", boom)
    result = search.run_search(service, _prefs(["Devi Cinemas"]), pace_seconds=0)
    assert result.error == "both providers down"
    assert result.recommended is None
    assert result.theatres[0].status == search.NOT_LISTED


def test_exclusion_diagnostics_record_exact_reasons(monkeypatch):
    service = _service()
    shows = [
        _show("Devi Cinemas", "d1", language="Tamil"),  # eligible -> match
        _show("Devi Cinemas", "d2", language="Hindi"),  # excluded: language
        _show(
            "Devi Cinemas",
            "d3",
            starts_at="2026-12-17T20:00+05:30",
            language="Tamil",
        ),  # excluded: time
    ]
    maps = {"d1": _seat_map("d1", [AVAILABLE, AVAILABLE])}
    _wire(service, monkeypatch, shows, maps)

    result = search.run_search(service, _prefs(["Devi Cinemas"]), pace_seconds=0)
    devi = result.theatres[0]
    reasons = {e.show.show_id: "; ".join(e.reasons) for e in devi.excluded}
    assert "language Hindi not in your selection" in reasons.get("d2", "")
    assert "outside the selected time windows" in reasons.get("d3", "")
    assert "d1" not in reasons  # eligible show is not an exclusion


def test_movie_ref_from_selection_carries_language():
    selected = SelectedMovie(
        title="Train", district_content_id="168832", language="Tamil"
    )
    ref = search.movie_ref_from_selection(selected)
    assert ref.language == "Tamil"


def test_show_dates_for_returns_sorted_dates(monkeypatch):
    service = _service()
    bundle = ShowBundle(
        city=_city(),
        movie=_movie(),
        date="2026-12-17",
        shows=[],
        warnings=[],
        show_dates=["2026-12-18", "2026-12-17"],
    )
    captured = {}

    def fake_fetch(city, movie, date):
        captured["date_arg"] = date
        captured["release"] = movie.release_date
        return bundle

    monkeypatch.setattr(service, "fetch_shows", fake_fetch)
    selected = SelectedMovie(title="Avengers: Doomsday", district_content_id="176735")
    dates, warnings = search.show_dates_for(
        service, "Chennai", selected, release_date="2026-12-17"
    )
    assert dates == ["2026-12-17", "2026-12-18"]  # sorted
    assert captured["date_arg"] is None  # backend resolves the earliest date
    assert captured["release"] == "2026-12-17"  # release hint threaded through
    assert warnings == []


def test_pacing_sleeper_is_called_between_seat_requests(monkeypatch):
    service = _service()
    shows = [
        _show("Devi Cinemas", "d1", starts_at="2026-12-17T09:00+05:30"),
        _show("Devi Cinemas", "d2", starts_at="2026-12-17T10:00+05:30"),
    ]
    maps = {
        "d1": _seat_map("d1", [AVAILABLE, BOOKED]),  # no block
        "d2": _seat_map("d2", [AVAILABLE, BOOKED]),  # no block
    }
    _wire(service, monkeypatch, shows, maps)

    sleeps: list[float] = []
    search.run_search(
        service,
        _prefs(["Devi Cinemas"]),
        pace_seconds=1.5,
        sleeper=lambda s: sleeps.append(s),
    )
    # One pause between the two seat requests (none before the first).
    assert sleeps == [1.5]
