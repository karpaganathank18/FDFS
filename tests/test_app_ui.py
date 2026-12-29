"""Smoke/behaviour tests for the Streamlit UI.

Run only where Streamlit is installed (the ``app`` extra); CI installs just
``dev`` and skips them. They assert the page renders and that native
interactions update session state.

To keep every test offline we skip the auto-load network call by pre-seeding
``catalogue_city`` to the current city (so ``_ensure_loaded`` short-circuits),
except in the dedicated auto-load test where ``discovery.discover_movies`` is
monkeypatched to a canned result.

``st.dialog`` content cannot be driven across reruns by AppTest, so the
city-picker *selection* is verified against a live server, not here (we only
assert the dialog opens).
"""

from __future__ import annotations

import pytest

pytest.importorskip("streamlit")

from datetime import date
from pathlib import Path

from streamlit.testing.v1 import AppTest

import seatfinder.discovery as disc
from app_ui import datesync, movies, state
from app_ui import theatres as thr
from seatfinder import search
from seatfinder.errors import UpstreamError

APP = str(Path(__file__).resolve().parent.parent / "streamlit_app.py")


@pytest.fixture(autouse=True)
def _no_date_network(monkeypatch):
    """Keep datesync offline by default (no show-date fetch) and reset the
    scoped theatre-discovery cache between tests. Tests that need specific data
    override these with their own monkeypatch."""
    monkeypatch.setattr(datesync, "_fetch_show_dates", lambda *a, **k: [])
    # Keep poster + status enrichment offline by stubbing the one network
    # boundary (the District search). Real poster/status logic stays testable.
    monkeypatch.setattr(movies, "_district_lookup", lambda *a, **k: [])
    thr._discover_cached.clear()
    thr._provider_discover_cached.clear()


def _fresh(**session):
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["catalogue_city"] = "Chennai"  # skip auto-load network
    for key, value in session.items():
        at.session_state[key] = value
    # Skip the date recompute on the initial render so injected state (e.g. a
    # pre-set result or pref_date) is preserved; selection-change tests let it
    # recompute by changing the selected movie.
    selected = at.session_state.get("selected_movie_key", "avengers doomsday")
    at.session_state["date_context"] = ("Chennai", selected)
    return at.run()


def _card(title, status=disc.UNKNOWN, **ids):
    return disc.MovieCard(title=title, booking_status=status, **ids)


def test_page_renders_without_exception():
    at = _fresh()
    assert not at.exception
    assert at.session_state["city"] == "Chennai"
    assert at.session_state["selected_theatres"] == [
        "Devi Cinemas",
        "Ega Cinemas",
        "Rohini Silver Screens",
    ]


def test_default_movie_is_selected_and_resolvable():
    at = _fresh()
    assert at.session_state["selected_movie_key"] == "avengers doomsday"
    assert at.session_state["movie_cards"][0].to_selected_movie().is_resolvable()


def test_nav_shows_fdfs_brand():
    at = _fresh()
    markdown = " ".join(m.value for m in at.markdown)
    assert "FDFS" in markdown  # user-facing brand is FDFS


def test_opening_city_dialog_shows_popular_cities():
    at = _fresh()
    at.button(key="nav_city").click().run()
    assert any(b.key == "pop_Mumbai" for b in at.button)
    assert not at.exception


def test_theatre_reorder_and_remove():
    at = _fresh()
    at.button(key="up_1").click().run()
    assert at.session_state["selected_theatres"][0] == "Ega Cinemas"
    at.button(key="rm_2").click().run()
    assert len(at.session_state["selected_theatres"]) == 2


def test_single_movie_selection_switches_one_source_of_truth():
    cards = [
        _card("Avengers: Doomsday", district_content_id="176735"),
        _card("Other Movie", district_content_id="999"),
    ]
    at = _fresh(movie_cards=cards, selected_movie_key="avengers doomsday")
    at.button(key="mv_other movie").click().run()
    assert at.session_state["selected_movie_key"] == "other movie"


def test_auto_load_populates_catalogue_once(monkeypatch):
    result = disc.CatalogResult(
        cards=[
            _card("Live Film One", disc.NOW_SHOWING, district_content_id="1"),
            _card("Live Film Two", disc.ADVANCE, district_content_id="2"),
        ],
        warnings=[],
        sources=["bms", "district"],
        partial=False,
    )
    monkeypatch.setattr(disc, "discover_movies", lambda *a, **k: result)
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()  # no pre-seed -> auto-load fires once
    assert not at.exception
    assert at.session_state["catalogue_city"] == "Chennai"
    titles = {c.title for c in at.session_state["movie_cards"]}
    assert {"Live Film One", "Live Film Two"} <= titles


def test_refresh_failure_keeps_previous_catalogue(monkeypatch):
    real = [
        _card("Cached A", disc.NOW_SHOWING, district_content_id="1"),
        _card("Cached B", disc.UPCOMING, district_content_id="2"),
    ]
    at = _fresh(movie_cards=real, selected_movie_key="cached a")

    def boom(*a, **k):
        raise UpstreamError("providers down")

    monkeypatch.setattr(disc, "discover_movies", boom)
    at.button(key="car_refresh").click().run()
    # The valid catalogue is preserved, flagged stale, with an error shown.
    assert len(at.session_state["movie_cards"]) == 2
    assert at.session_state["catalogue_stale"] is True
    assert at.session_state["catalogue_error"] is not None


def test_provider_search_merges_results(monkeypatch):
    at = _fresh(movie_query="doomsday")
    result = disc.CatalogResult(
        cards=[
            _card(
                "Avengers: Doomsday",
                disc.UPCOMING,
                district_content_id="176735",
                poster="https://img/dd.jpg",
            )
        ],
        warnings=[],
        sources=["district"],
        partial=True,
    )
    monkeypatch.setattr(disc, "discover_movies", lambda *a, **k: result)
    at.button(key="provider_search").click().run()
    card = next(
        c for c in at.session_state["movie_cards"] if c.key == "avengers doomsday"
    )
    assert card.district_content_id == "176735"  # enriched with District id
    assert card.poster == "https://img/dd.jpg"
    assert "Provider search" in at.session_state["search_note"]


def test_preference_signature_detects_changes():
    base = state.preference_signature(city="Chennai", seats=2)
    same = state.preference_signature(seats=2, city="Chennai")
    changed = state.preference_signature(city="Chennai", seats=3)
    assert base == same  # order-independent
    assert base != changed  # a changed preference invalidates a prior result


def test_carousel_renders_with_selected_state():
    cards = [
        _card("Avengers: Doomsday", district_content_id="176735"),
        _card("Other Movie", district_content_id="999"),
    ]
    at = _fresh(movie_cards=cards, selected_movie_key="avengers doomsday")
    markdown = " ".join(m.value for m in at.markdown)
    assert "sf-car" in markdown  # carousel marker rendered
    assert "mv-card selected" in markdown  # the selected card has the active state


def test_results_render_recommended_and_alternatives():
    from seatfinder import search
    from seatfinder.models import Show

    def _show(venue, sid):
        return Show(
            platform="district",
            show_id=sid,
            movie_title="Avengers: Doomsday",
            city="Chennai",
            venue_id=venue,
            venue_name=venue,
            screen="S1",
            starts_at="2026-12-17T09:30+05:30",
            language="Tamil",
        )

    def _check(venue, sid):
        return search.ShowCheck(
            show=_show(venue, sid),
            checked=True,
            block_found=True,
            best_blocks=[
                {
                    "row": "E",
                    "seats": ["5", "6"],
                    "area_name": "PREMIUM",
                    "price": 250.0,
                }
            ],
            seat_summary={"available": 20},
            seat_error=None,
            language_known=True,
        )

    devi = search.TheatreResult(
        "Devi Cinemas", 1, search.MATCH, True, 1, [_check("Devi Cinemas", "d1")], "ok"
    )
    ega = search.TheatreResult(
        "Ega Cinemas", 2, search.MATCH, True, 1, [_check("Ega Cinemas", "e1")], "ok"
    )
    result = search.SearchResult(
        city_name="Chennai",
        movie_title="Avengers: Doomsday",
        date="2026-12-17",
        checked_at="2026-12-01T14:00:00+05:30",
        recommended=devi.checks[0],
        recommended_priority=1,
        theatres=[devi, ega],
        provider_warnings=[],
        uncertain_before_recommendation=[],
        alternatives=[ega],
    )
    at = _fresh(result=result, result_requested_seats=2)
    markdown = " ".join(m.value for m in at.markdown)
    assert "Best match found" in markdown
    assert "Devi Cinemas" in markdown
    assert "Ega Cinemas" in markdown  # lower-priority alternative


def _dummy_result():
    return search.SearchResult(
        city_name="Chennai",
        movie_title="X",
        date="2026-12-01",
        checked_at="2026-12-01T10:00:00+05:30",
        recommended=None,
        recommended_priority=None,
        theatres=[],
        provider_warnings=[],
        uncertain_before_recommendation=[],
    )


def test_manual_date_override_survives_ordinary_rerun():
    at = _fresh()
    at.session_state["pref_date"] = date(2026, 6, 15)
    at.run()  # movie/city unchanged -> datesync must not overwrite the date
    assert at.session_state["pref_date"] == date(2026, 6, 15)


def test_switching_movie_recomputes_date_and_invalidates_result(monkeypatch):
    monkeypatch.setattr(datesync.dates_mod, "today_ist", lambda: "2026-12-01")
    monkeypatch.setattr(datesync, "_fetch_show_dates", lambda *a, **k: ["2026-12-04"])
    cards = [
        _card("Avengers: Doomsday", district_content_id="176735"),
        _card("Other Movie", district_content_id="999"),
    ]
    at = _fresh(
        movie_cards=cards,
        selected_movie_key="avengers doomsday",
        pref_date=date(2026, 1, 1),
        result=_dummy_result(),
    )
    at.button(key="mv_other movie").click().run()
    assert at.session_state["selected_movie_key"] == "other movie"
    assert at.session_state["date_context"] == ("Chennai", "other movie")
    assert at.session_state["pref_date"] == date(2026, 12, 4)  # earliest show date
    assert at.session_state["result"] is None  # previous result invalidated


def test_datesync_provider_failure_does_not_crash(monkeypatch):
    def boom(*a, **k):
        raise UpstreamError("provider down")

    monkeypatch.setattr(datesync, "_fetch_show_dates", boom)
    cards = [
        _card("Avengers: Doomsday", district_content_id="176735"),
        _card("Other Movie", district_content_id="999"),
    ]
    at = _fresh(movie_cards=cards, selected_movie_key="avengers doomsday")
    at.button(key="mv_other movie").click().run()
    assert not at.exception
    assert at.session_state["date_context"] == ("Chennai", "other movie")
    assert at.session_state["pref_date"] is not None  # fell back to a safe date


def test_language_chip_toggles_selection():
    at = _fresh()
    assert at.session_state["pref_languages"] == ["Tamil", "English"]
    at.button(key="chip_Hindi").click().run()
    assert "Hindi" in at.session_state["pref_languages"]
    at.button(key="chip_Tamil").click().run()
    assert "Tamil" not in at.session_state["pref_languages"]


def test_timing_card_toggles_selection():
    at = _fresh()
    assert at.session_state["pref_timings"] == ["morning"]
    at.button(key="tcard_evening").click().run()
    assert set(at.session_state["pref_timings"]) == {"morning", "evening"}
    at.button(key="tcard_morning").click().run()
    assert at.session_state["pref_timings"] == ["evening"]


def test_seat_stepper_changes_count_within_bounds():
    at = _fresh()
    assert at.session_state["pref_seats"] == 2
    at.button(key="seat_plus").click().run()
    assert at.session_state["pref_seats"] == 3
    at.button(key="seat_minus").click().run()
    at.button(key="seat_minus").click().run()
    assert at.session_state["pref_seats"] == 1  # clamped, never below 1


def test_carousel_next_arrow_moves_offset():
    cards = [
        _card("Avengers: Doomsday", district_content_id="1"),
        _card("Two", district_content_id="2"),
        _card("Three", district_content_id="3"),
    ]
    at = _fresh(movie_cards=cards, selected_movie_key="avengers doomsday")
    at.button(key="car_next").click().run()
    assert at.session_state["movie_offset"] == 2


def test_search_cta_label_switches_after_results():
    at = _fresh()
    find = [b for b in at.button if b.key == "sf_find"]
    assert find and "Validate & Find Seats" in find[0].label
    at2 = _fresh(result=_dummy_result())
    again = [b for b in at2.button if b.key == "sf_again"]
    assert again and "Search again" in again[0].label


def test_poster_url_prefers_provider_over_local(monkeypatch):
    from app_ui import movies, posters_local

    movies._poster_url.clear()
    monkeypatch.setattr(posters_local, "local_poster", lambda t: "data:image/png;LOCAL")
    url = movies._poster_url("Train", "https://provider/img.jpg", "2026")
    assert url == "https://provider/img.jpg"  # provider metadata wins


def test_poster_url_uses_local_when_no_provider_and_no_tmdb(monkeypatch):
    from app_ui import movies, posters_local

    movies._poster_url.clear()
    monkeypatch.setattr(posters_local, "local_poster", lambda t: "data:image/png;LOCAL")
    # No provider URL and no TMDB key -> backend returns a placeholder, so the
    # verified local poster is used instead.
    url = movies._poster_url("Train", None, "2026")
    assert url == "data:image/png;LOCAL"


def test_poster_url_falls_back_to_placeholder_without_local(monkeypatch):
    from app_ui import movies, posters_local

    movies._poster_url.clear()
    monkeypatch.setattr(posters_local, "local_poster", lambda t: None)
    url = movies._poster_url("Train", None, "2026")
    assert url.startswith("data:image/svg+xml")  # graceful placeholder


def test_match_poster_requires_title_match():
    results = [{"title": "Other Film", "image": "u1", "release_date": "2026-01-01"}]
    assert movies._match_poster(results, "Train", "2026", None) is None


def test_match_poster_rejects_year_mismatch():
    results = [{"title": "Train", "image": "old", "release_date": "1998-01-01"}]
    assert movies._match_poster(results, "Train", "2026", None) is None


def test_match_poster_prefers_language_among_equal_candidates():
    results = [
        {
            "title": "Train",
            "image": "ta",
            "release_date": "2026-01-01",
            "language": "Tamil",
        },
        {
            "title": "Train",
            "image": "hi",
            "release_date": "2026-01-01",
            "language": "Hindi",
        },
    ]
    assert movies._match_poster(results, "Train", "2026", "Hindi") == "hi"


def test_match_poster_ignores_entries_without_image():
    results = [{"title": "Train", "image": None, "release_date": "2026"}]
    assert movies._match_poster(results, "Train", None, None) is None


def test_match_poster_falls_back_to_first_when_no_language_pref():
    results = [{"title": "Train", "image": "a"}, {"title": "Train", "image": "b"}]
    assert movies._match_poster(results, "Train", None, None) == "a"


def test_auto_load_enriches_posterless_cards_from_district(monkeypatch):
    # BMS-only cards arrive without posters; District keyword search fills them.
    result = disc.CatalogResult(
        cards=[_card("Live Film One", disc.NOW_SHOWING, district_content_id="1")],
        warnings=[],
        sources=["bms"],
        partial=True,
    )
    monkeypatch.setattr(disc, "discover_movies", lambda *a, **k: result)
    monkeypatch.setattr(
        movies, "_district_poster", lambda *a, **k: "https://img/one.jpg"
    )
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()  # no pre-seed -> auto-load -> enrichment
    assert not at.exception
    card = next(c for c in at.session_state["movie_cards"] if c.key == "live film one")
    assert card.poster == "https://img/one.jpg"


def test_enrichment_keeps_existing_provider_poster(monkeypatch):
    # A card that already has a provider poster must not be overwritten.
    result = disc.CatalogResult(
        cards=[
            _card(
                "Live Film Two",
                disc.NOW_SHOWING,
                district_content_id="2",
                poster="https://provider/two.jpg",
            )
        ],
        warnings=[],
        sources=["district"],
        partial=True,
    )
    monkeypatch.setattr(disc, "discover_movies", lambda *a, **k: result)
    monkeypatch.setattr(
        movies, "_district_poster", lambda *a, **k: "https://img/OTHER.jpg"
    )
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    card = next(c for c in at.session_state["movie_cards"] if c.key == "live film two")
    assert card.poster == "https://provider/two.jpg"  # untouched


def test_enrichment_stops_when_provider_unreachable(monkeypatch):
    calls = {"n": 0}

    def boom(*a, **k):
        calls["n"] += 1
        raise UpstreamError("district down")

    result = disc.CatalogResult(
        cards=[
            _card("Film A", disc.NOW_SHOWING, district_content_id="1"),
            _card("Film B", disc.NOW_SHOWING, district_content_id="2"),
            _card("Film C", disc.NOW_SHOWING, district_content_id="3"),
        ],
        warnings=[],
        sources=["bms"],
        partial=True,
    )
    monkeypatch.setattr(disc, "discover_movies", lambda *a, **k: result)
    monkeypatch.setattr(movies, "_district_poster", boom)
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception
    assert calls["n"] == 1  # stopped after the first failure, no hammering


def test_enrichment_continues_past_a_no_match(monkeypatch):
    # A movie with no District match (None) must not stop later lookups.
    def lookup(service, city, title, year, language):
        return "https://img/b.jpg" if title == "Film B" else None

    result = disc.CatalogResult(
        cards=[
            _card("Film A", disc.NOW_SHOWING, district_content_id="1"),
            _card("Film B", disc.NOW_SHOWING, district_content_id="2"),
        ],
        warnings=[],
        sources=["bms"],
        partial=True,
    )
    monkeypatch.setattr(disc, "discover_movies", lambda *a, **k: result)
    monkeypatch.setattr(movies, "_district_poster", lookup)
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception
    by_key = {c.key: c for c in at.session_state["movie_cards"]}
    assert by_key["film a"].poster is None  # no match -> placeholder
    assert by_key["film b"].poster == "https://img/b.jpg"  # still enriched


def test_status_badge_labels_and_classes():
    # Verified statuses map to the right label and (colour) class; the amber
    # Advance Booking badge is distinct from the neutral Upcoming one.
    assert movies._CHIP[disc.NOW_SHOWING] == ("Now Showing", "open")
    assert movies._CHIP[disc.ADVANCE] == ("Advance Booking", "advance")
    assert movies._CHIP[disc.UPCOMING] == ("Upcoming", "upcoming")
    assert movies._CHIP[disc.UNKNOWN] == ("Status unverified", "unknown")


def test_status_badge_renders_verified_class_in_carousel():
    cards = [
        _card("Showing Now", disc.NOW_SHOWING, district_content_id="1"),
        _card("Booking Soon", disc.ADVANCE, district_content_id="2"),
    ]
    at = _fresh(movie_cards=cards, selected_movie_key="showing now")
    md = " ".join(m.value for m in at.markdown)
    assert "mv-tag open" in md  # green Now Showing badge present
    assert "mv-tag advance" in md  # amber Advance Booking badge present
    assert "Now Showing" in md and "Advance Booking" in md


def test_match_result_matches_without_requiring_image():
    # Status matching must work even when the result carries no poster image.
    results = [{"title": "Train", "release_date": "2026-01-01", "has_no_shows": False}]
    match = movies._match_result(results, "Train", None, None)
    assert match is not None and match["release_date"] == "2026-01-01"


def test_district_status_now_showing(monkeypatch):
    monkeypatch.setattr(
        movies,
        "_district_lookup",
        lambda *a, **k: [
            {
                "title": "Train",
                "release_date": "2000-01-01",  # released
                "has_no_shows": False,  # has bookable shows
                "not_released": False,
            }
        ],
    )
    assert (
        movies._district_status(None, "Chennai", "Train", None, None)
        == disc.NOW_SHOWING
    )


def test_district_status_advance_booking(monkeypatch):
    monkeypatch.setattr(
        movies,
        "_district_lookup",
        lambda *a, **k: [
            {
                "title": "Train",
                "release_date": "2099-01-01",  # future
                "has_no_shows": False,  # but bookings open
                "not_released": False,
            }
        ],
    )
    assert movies._district_status(None, "Chennai", "Train", None, None) == disc.ADVANCE


def test_district_status_upcoming_when_no_shows(monkeypatch):
    monkeypatch.setattr(
        movies,
        "_district_lookup",
        lambda *a, **k: [
            {
                "title": "Train",
                "release_date": "2099-01-01",
                "has_no_shows": True,  # not yet bookable
                "not_released": True,
            }
        ],
    )
    assert (
        movies._district_status(None, "Chennai", "Train", None, None) == disc.UPCOMING
    )


def test_district_status_requires_release_date_guard(monkeypatch):
    # A sparse result without a release date must NOT fabricate a status.
    monkeypatch.setattr(
        movies,
        "_district_lookup",
        lambda *a, **k: [{"title": "Train", "has_no_shows": False}],
    )
    assert movies._district_status(None, "Chennai", "Train", None, None) is None


def test_status_enrichment_upgrades_unverified(monkeypatch):
    result = disc.CatalogResult(
        cards=[_card("Mystery Film", disc.UNKNOWN, district_content_id="1")],
        warnings=[],
        sources=["bms"],
        partial=True,
    )
    monkeypatch.setattr(disc, "discover_movies", lambda *a, **k: result)
    monkeypatch.setattr(movies, "_district_status", lambda *a, **k: disc.ADVANCE)
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception
    card = next(c for c in at.session_state["movie_cards"] if c.key == "mystery film")
    assert card.booking_status == disc.ADVANCE


def test_status_enrichment_skips_already_verified(monkeypatch):
    result = disc.CatalogResult(
        cards=[_card("Confirmed Film", disc.NOW_SHOWING, district_content_id="1")],
        warnings=[],
        sources=["district"],
        partial=True,
    )
    monkeypatch.setattr(disc, "discover_movies", lambda *a, **k: result)
    seen = []
    monkeypatch.setattr(
        movies, "_district_status", lambda s, c, title, y, lang: seen.append(title)
    )
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception
    card = next(c for c in at.session_state["movie_cards"] if c.key == "confirmed film")
    assert card.booking_status == disc.NOW_SHOWING  # untouched
    assert "Confirmed Film" not in seen  # verified card never re-looked-up


def test_canon_merges_provider_variants_not_different_branches():
    a = thr._canon("AGS Cinemas OMR: Navlur", "Chennai")
    b = thr._canon("AGS Cinemas OMR, Navlur, Chennai", "Chennai")
    c = thr._canon("AGS Cinemas: T. Nagar", "Chennai")
    assert a == b  # same physical venue, provider spelling / city suffix differ
    assert a != c  # a different branch stays distinct


def test_available_dedupes_variants_and_excludes_selected():
    discovered = [
        "AGS Cinemas OMR: Navlur",
        "AGS Cinemas OMR, Navlur, Chennai",
        "Devi Cinemas",
    ]
    available = thr._available(discovered, [], ["Devi Cinemas"], "Chennai")
    assert "Devi Cinemas" not in available  # already selected -> hidden
    ags = [n for n in available if "AGS" in n]
    assert len(ags) == 1  # the two AGS spellings merged into one
    assert ags[0] == "AGS Cinemas OMR, Navlur, Chennai"  # longer name kept


_DISCOVERY = {
    "176735": ["Devi Cinemas", "AGS Cinemas OMR: Navlur", "PVR Grand"],  # Doomsday
    "168832": ["Sri Pandian", "MK Cinemas"],  # Train
}


def _fake_discover(service, city, selected, date):
    return list(_DISCOVERY.get(selected.district_content_id, [])), []


def _two_movie_app():
    cards = [
        _card("Avengers: Doomsday", district_content_id="176735"),
        _card("Train", district_content_id="168832"),
    ]
    return _fresh(movie_cards=cards, selected_movie_key="avengers doomsday")


def test_discovery_replaces_not_appends_on_movie_switch(monkeypatch):
    monkeypatch.setattr(search, "discover_venues", _fake_discover)
    at = _two_movie_app()
    at.button(key="open_add").click().run()  # opens dialog, auto-discovers Doomsday
    assert set(at.session_state["discovered"]["names"]) == set(_DISCOVERY["176735"])

    at.button(key="mv_train").click().run()  # switch movie (closes dialog)
    at.button(key="open_add").click().run()  # reopen -> auto-discovers Train
    names = at.session_state["discovered"]["names"]
    assert set(names) == set(_DISCOVERY["168832"])  # replaced, not appended
    assert "Devi Cinemas" not in names  # no Doomsday venues leaked


def test_discovery_does_not_auto_add_or_touch_preferred(monkeypatch):
    monkeypatch.setattr(search, "discover_venues", _fake_discover)
    at = _two_movie_app()
    before = list(at.session_state["selected_theatres"])
    at.button(key="open_add").click().run()
    # Discovery must not auto-populate the preferred list.
    assert at.session_state["selected_theatres"] == before
    assert before == ["Devi Cinemas", "Ega Cinemas", "Rohini Silver Screens"]


def test_failed_discovery_does_not_show_other_movies_theatres(monkeypatch):
    monkeypatch.setattr(search, "discover_venues", _fake_discover)
    at = _two_movie_app()
    at.button(key="open_add").click().run()  # Doomsday ok

    def boom(*a, **k):
        raise UpstreamError("provider down")

    at.button(key="mv_train").click().run()
    monkeypatch.setattr(search, "discover_venues", boom)
    at.button(key="open_add").click().run()
    store = at.session_state["discovered"]
    # Scoped to Train's signature, empty — never Doomsday's venues.
    assert store["names"] == []
    assert store["sig"][2] == "168832"  # district id in the signature is Train's


def test_theatre_list_paginates_at_six():
    at = _fresh(selected_theatres=[f"Theatre {i}" for i in range(8)])
    keys = {b.key for b in at.button}
    assert "tpage_next" in keys  # pagination shown for >6 theatres
    assert "up_5" in keys and "up_6" not in keys  # only the first 6 rows render


def test_apply_order_reorders_in_place_and_keeps_missing():
    selected = ["A", "B", "C"]
    original = selected
    changed = thr._apply_order(selected, ["C", "A", "B"])
    assert changed is True
    assert selected == ["C", "A", "B"]
    assert selected is original  # mutated in place (per-movie store stays linked)
    # An unchanged order reports no change.
    assert thr._apply_order(selected, ["C", "A", "B"]) is False
    # Names missing from the drag payload are appended, never dropped.
    thr._apply_order(selected, ["B", "A"])
    assert set(selected) == {"A", "B", "C"}
    assert len(selected) == 3


def test_selected_theatres_are_independent_per_movie():
    cards = [
        _card("Avengers: Doomsday", district_content_id="176735"),
        _card("Train", district_content_id="168832"),
    ]
    at = _fresh(movie_cards=cards, selected_movie_key="avengers doomsday")
    favourites = ["Devi Cinemas", "Ega Cinemas", "Rohini Silver Screens"]
    assert at.session_state["selected_theatres"] == favourites

    # Switching to Train seeds a fresh list from the city favourites...
    at.button(key="mv_train").click().run()
    assert at.session_state["selected_theatres"] == favourites
    # ...and editing Train's list must not touch Doomsday's (no accumulation).
    at.button(key="rm_0").click().run()
    assert at.session_state["selected_theatres"] == [
        "Ega Cinemas",
        "Rohini Silver Screens",
    ]

    # Back to Doomsday: its original list is intact.
    at.button(key="mv_avengers doomsday").click().run()
    assert at.session_state["selected_theatres"] == favourites

    # Train still remembers its own trimmed list.
    at.button(key="mv_train").click().run()
    assert at.session_state["selected_theatres"] == [
        "Ega Cinemas",
        "Rohini Silver Screens",
    ]


def test_city_change_resets_date_context_so_date_recomputes():
    # set_city applies _CATALOGUE_DEFAULTS, so date_context is cleared and the
    # date is recomputed for the new city on the next render.
    assert state._CATALOGUE_DEFAULTS["date_context"] is None


# ---------------------------------------------------------------------------
# Select-all in the Add theatres dialog
# ---------------------------------------------------------------------------

# Fixed date injected in all dialog tests so the discovery signature is
# predictable and we can pre-seed _modal_sig to skip the cleanup branch.
_DIALOG_DATE = date(2026, 12, 17)
# (city, bms_event_code, district_content_id, date_str) for Doomsday
_DOOMSDAY_SIG = ("Chennai", None, "176735", "2026-12-17")


def _dialog_app(monkeypatch, available_theatres, **extra_state):
    """App ready to open the Add theatres dialog, with controlled available list."""
    monkeypatch.setattr(search, "discover_venues", lambda *a, **k: ([], []))
    return _fresh(
        movie_cards=[_card("Avengers: Doomsday", district_content_id="176735")],
        selected_movie_key="avengers doomsday",
        selected_theatres=[],
        theatre_options=list(available_theatres),
        pref_date=_DIALOG_DATE,
        **extra_state,
    )


def test_dialog_select_all_checks_all_shown(monkeypatch):
    """Clicking select-all sets every individual checkbox in the filtered list."""
    theatres = ["Alpha Cinema", "Beta Cinemas", "Gamma Multiplex"]
    at = _dialog_app(
        monkeypatch,
        theatres,
        modal_sel_all=True,
        _modal_sa_prev=False,
        _modal_sig=_DOOMSDAY_SIG,  # prevents sig-change cleanup from clearing state
    )
    at.button(key="open_add").click().run()
    for t in theatres:
        assert at.session_state.get(f"modal_chk_{t}") is True


def test_dialog_select_all_unchecks_all_shown(monkeypatch):
    """Unchecking select-all clears every individual checkbox in the shown list."""
    theatres = ["Alpha Cinema", "Beta Cinemas", "Gamma Multiplex"]
    at = _dialog_app(
        monkeypatch,
        theatres,
        **{f"modal_chk_{t}": True for t in theatres},
        modal_sel_all=False,
        _modal_sa_prev=True,
        _modal_sig=_DOOMSDAY_SIG,
    )
    at.button(key="open_add").click().run()
    for t in theatres:
        assert at.session_state.get(f"modal_chk_{t}") is False


def test_dialog_select_all_reflects_all_manually_checked(monkeypatch):
    """When every item is individually checked, select-all syncs to True."""
    theatres = ["Alpha Cinema", "Beta Cinemas", "Gamma Multiplex"]
    at = _dialog_app(
        monkeypatch,
        theatres,
        **{f"modal_chk_{t}": True for t in theatres},
        modal_sel_all=False,
        _modal_sa_prev=False,  # consistent with modal_sel_all → no toggle detected
        _modal_sig=_DOOMSDAY_SIG,
    )
    at.button(key="open_add").click().run()
    assert at.session_state.get("modal_sel_all") is True


def test_dialog_select_all_filtered_leaves_other_selections_intact(monkeypatch):
    """Select-all with an active filter only affects the matching results."""
    theatres = ["AGS Cinemas", "PVR Mall", "AGS Villivakkam"]
    at = _dialog_app(
        monkeypatch,
        theatres,
        modal_search="AGS",
        modal_sel_all=True,
        _modal_sa_prev=False,
        _modal_sig=_DOOMSDAY_SIG,
    )
    at.button(key="open_add").click().run()
    assert at.session_state.get("modal_chk_AGS Cinemas") is True
    assert at.session_state.get("modal_chk_AGS Villivakkam") is True
    # PVR Mall is outside the "AGS" filter — must NOT be touched.
    assert not at.session_state.get("modal_chk_PVR Mall", False)


def test_dialog_stale_selections_cleared_on_movie_switch(monkeypatch):
    """Checkbox state from a previous movie is wiped when sig changes."""
    theatres = ["Alpha Cinema", "Beta Cinemas"]
    at = _dialog_app(
        monkeypatch,
        theatres,
        # Stale state left over from a previous movie sig.
        **{f"modal_chk_{t}": True for t in theatres},
        modal_sel_all=True,
        _modal_sa_prev=True,
        _modal_sig=("Chennai", None, "OLD_ID", "2026-12-17"),  # different movie
    )
    at.button(key="open_add").click().run()
    # Sig changed → all stale modal_chk_ keys cleared, select-all reset.
    for t in theatres:
        assert not at.session_state.get(f"modal_chk_{t}", False)
    assert at.session_state.get("modal_sel_all") is False


# ---------------------------------------------------------------------------
# "Theatres not yet listed" second dropdown (city theatre catalogue)
# ---------------------------------------------------------------------------


def _dialog_with_catalogue(
    monkeypatch, tmp_path, *, discovered, city="Chennai", catalogue_names, **extra
):
    """Open the Add theatres dialog with a controlled discovery result and a
    pre-seeded, isolated city catalogue."""
    from app_ui import theatre_catalog

    monkeypatch.setenv("SEATFINDER_CONFIG_DIR", str(tmp_path))
    theatre_catalog.reset_cache()
    theatre_catalog.record_theatres(city, catalogue_names)
    monkeypatch.setattr(
        search, "discover_venues", lambda *a, **k: (list(discovered), [])
    )
    at = _fresh(
        movie_cards=[_card("Avengers: Doomsday", district_content_id="176735")],
        selected_movie_key="avengers doomsday",
        selected_theatres=extra.pop("selected_theatres", []),
        theatre_options=extra.pop("theatre_options", []),
        pref_date=_DIALOG_DATE,
        **extra,
    )
    at.button(key="open_add").click().run()
    return at


def test_second_dropdown_empty_on_fresh_install(monkeypatch, tmp_path):
    # On fresh install with no discovery, the seed is NOT used to populate
    # the second dropdown. The user sees the manual-entry fallback instead.
    from app_ui import theatre_catalog

    monkeypatch.setenv("SEATFINDER_CONFIG_DIR", str(tmp_path))
    theatre_catalog.reset_cache()
    monkeypatch.setattr(search, "discover_venues", lambda *a, **k: ([], []))
    at = _fresh(
        movie_cards=[_card("Avengers: Doomsday", district_content_id="176735")],
        selected_movie_key="avengers doomsday",
        selected_theatres=[],
        theatre_options=[],
        pref_date=_DIALOG_DATE,
    )
    at.button(key="open_add").click().run()
    # No seed-derived checkboxes in second dropdown.
    nl_checks = [k for k in at.session_state if k.startswith("modal_nl_chk_")]
    assert nl_checks == [], f"Expected empty second dropdown, got: {nl_checks}"
    # Manual-entry fallback is still present.
    assert "theatre_typed" in at.session_state


def test_second_dropdown_lists_known_undiscovered_theatres(monkeypatch, tmp_path):
    at = _dialog_with_catalogue(
        monkeypatch,
        tmp_path,
        discovered=["Devi Cinemas"],  # the only theatre listed for this movie now
        catalogue_names=["Kamala Cinemas", "Rakki Cinemas", "Devi Cinemas"],
    )
    # Known-but-not-listed theatres appear in the second dropdown.
    assert "modal_nl_chk_Kamala Cinemas" in at.session_state
    assert "modal_nl_chk_Rakki Cinemas" in at.session_state
    # The currently discovered theatre is in the first section, not the second.
    assert "modal_chk_Devi Cinemas" in at.session_state
    assert "modal_nl_chk_Devi Cinemas" not in at.session_state


def test_second_dropdown_is_city_isolated(monkeypatch, tmp_path):
    from app_ui import theatre_catalog

    monkeypatch.setenv("SEATFINDER_CONFIG_DIR", str(tmp_path))
    theatre_catalog.reset_cache()
    theatre_catalog.record_theatres("Chennai", ["Kamala Cinemas"])
    theatre_catalog.record_theatres("Mumbai", ["PVR Phoenix"])
    monkeypatch.setattr(search, "discover_venues", lambda *a, **k: ([], []))
    at = _fresh(
        movie_cards=[_card("Avengers: Doomsday", district_content_id="176735")],
        selected_movie_key="avengers doomsday",
        selected_theatres=[],
        theatre_options=[],
        pref_date=_DIALOG_DATE,
    )
    at.button(key="open_add").click().run()
    assert "modal_nl_chk_Kamala Cinemas" in at.session_state  # Chennai catalogue
    assert "modal_nl_chk_PVR Phoenix" not in at.session_state  # Mumbai's, not shown


def test_alias_of_discovered_theatre_excluded_from_second_dropdown(
    monkeypatch, tmp_path
):
    # When a theatre is in the first dropdown under its provider-returned name,
    # an alias-matched spelling from the learned catalogue must NOT also appear
    # in the second dropdown.
    at = _dialog_with_catalogue(
        monkeypatch,
        tmp_path,
        discovered=["AGS Cinemas OMR: Navlur"],
        # Both an alias-bridged spelling and a genuinely different venue are learned.
        catalogue_names=["AGS Cinemas: OMR Navalur", "INOX: Marina Mall, OMR"],
    )
    # Discovered name is in first section.
    assert "modal_chk_AGS Cinemas OMR: Navlur" in at.session_state
    # No AGS OMR entry in second dropdown (alias resolves to same identity).
    ags_omr_in_second = [
        k
        for k in at.session_state
        if k.startswith("modal_nl_chk_") and "ags" in k.lower() and "omr" in k.lower()
    ]
    assert ags_omr_in_second == []
    # A genuinely different learned venue is still offered.
    assert "modal_nl_chk_INOX: Marina Mall, OMR" in at.session_state


def test_alias_of_selected_theatre_excluded_from_second_dropdown(monkeypatch, tmp_path):
    # An alias-matched learned entry must not re-appear in the second dropdown
    # when the same venue is already in the selected list under its provider name.
    at = _dialog_with_catalogue(
        monkeypatch,
        tmp_path,
        discovered=[],
        # Seed spelling is in learned catalogue; provider spelling is selected.
        catalogue_names=["AGS Cinemas: OMR Navalur"],
        selected_theatres=["AGS Cinemas OMR: Navlur"],
    )
    ags_omr_in_second = [
        k
        for k in at.session_state
        if k.startswith("modal_nl_chk_") and "ags" in k.lower() and "omr" in k.lower()
    ]
    assert (
        ags_omr_in_second == []
    )  # alias-resolved identity excluded from second dropdown


def test_discovered_theatre_not_duplicated_in_second_dropdown(monkeypatch, tmp_path):
    at = _dialog_with_catalogue(
        monkeypatch,
        tmp_path,
        discovered=["Kamala Cinemas"],  # this movie now lists Kamala
        catalogue_names=["Kamala Cinemas", "Rakki Cinemas"],
    )
    # Kamala moved into the discovered section; it must not also appear below.
    assert "modal_chk_Kamala Cinemas" in at.session_state
    assert "modal_nl_chk_Kamala Cinemas" not in at.session_state
    assert "modal_nl_chk_Rakki Cinemas" in at.session_state


def test_second_dropdown_stale_selections_cleared_on_context_change(
    monkeypatch, tmp_path
):
    from app_ui import theatre_catalog

    monkeypatch.setenv("SEATFINDER_CONFIG_DIR", str(tmp_path))
    theatre_catalog.reset_cache()
    theatre_catalog.record_theatres("Chennai", ["Kamala Cinemas", "Rakki Cinemas"])
    monkeypatch.setattr(search, "discover_venues", lambda *a, **k: ([], []))
    at = _fresh(
        movie_cards=[_card("Avengers: Doomsday", district_content_id="176735")],
        selected_movie_key="avengers doomsday",
        selected_theatres=[],
        theatre_options=[],
        pref_date=_DIALOG_DATE,
        # Stale second-section state from a different movie/date context.
        **{
            "modal_nl_chk_Kamala Cinemas": True,
            "modal_nl_chk_Rakki Cinemas": True,
            "modal_nl_sel_all": True,
            "_modal_nl_sa_prev": True,
            "_modal_nl_sig": ("Chennai", None, "OLD_ID", "2026-12-17"),
        },
    )
    at.button(key="open_add").click().run()
    assert not at.session_state.get("modal_nl_chk_Kamala Cinemas", False)
    assert not at.session_state.get("modal_nl_chk_Rakki Cinemas", False)


def test_discovery_failure_shows_listing_status_unknown(monkeypatch, tmp_path):
    from app_ui import theatre_catalog

    monkeypatch.setenv("SEATFINDER_CONFIG_DIR", str(tmp_path))
    theatre_catalog.reset_cache()

    def boom(*a, **k):
        raise UpstreamError("provider down")

    monkeypatch.setattr(search, "discover_venues", boom)
    at = _fresh(
        movie_cards=[_card("Avengers: Doomsday", district_content_id="176735")],
        selected_movie_key="avengers doomsday",
        selected_theatres=[],
        theatre_options=[],
        pref_date=_DIALOG_DATE,
    )
    at.button(key="open_add").click().run()
    md = " ".join(m.value for m in at.markdown)
    assert "Listing status unknown" in md
    # Must never claim bookings are definitely closed when discovery failed.
    assert "no bookings" not in md.lower()
    assert "not opened" not in md.lower()


def test_manual_entry_still_available_in_collapsed_section(monkeypatch, tmp_path):
    at = _dialog_with_catalogue(
        monkeypatch, tmp_path, discovered=[], catalogue_names=[]
    )
    # The manual fallback (and its permanent-favourite option) is still present.
    assert any(b.key == "add_typed" for b in at.button)
    assert "theatre_typed" in at.session_state
    assert "theatre_save_perm" in at.session_state


# -- pure helper logic (no Streamlit interaction needed) -------------------- #


def test_append_unique_preserves_priority_and_dedupes():
    from app_ui import theatres as thr

    selected = ["Kamala Cinemas", "Vijay Park Multiplex"]
    thr._append_unique(selected, ["Devi Cinemas", "kamala cinemas"], "Chennai")
    # Existing order/priority preserved; new appended; canonical duplicate skipped.
    assert selected == ["Kamala Cinemas", "Vijay Park Multiplex", "Devi Cinemas"]


def test_not_listed_excludes_discovered_and_selected():
    from app_ui import theatres as thr

    catalogue = ["Kamala Cinemas", "Rakki Cinemas", "Devi Cinemas", "Ega Cinemas"]
    first_section = ["Devi Cinemas"]  # shown in the discovered/saved section
    selected = ["Ega Cinemas"]  # already a preferred theatre
    out = thr._not_listed(catalogue, first_section, selected, "Chennai")
    assert out == ["Kamala Cinemas", "Rakki Cinemas"]


def test_not_listed_keeps_similar_branches_distinct():
    from app_ui import theatres as thr

    catalogue = ["AGS Cinemas: OMR", "AGS Cinemas: T. Nagar"]
    out = thr._not_listed(catalogue, [], [], "Chennai")
    assert len(out) == 2


def _all_text(at) -> str:
    # Captions render as their own element type in current Streamlit; older
    # versions fold them into markdown, so read both when present.
    parts = [m.value for m in at.markdown]
    parts += [c.value for c in getattr(at, "caption", [])]
    return " ".join(p for p in parts if isinstance(p, str))


def test_second_dropdown_shows_catalogue_metadata(monkeypatch, tmp_path):
    # The second section reports the real catalogue size / sources / verified
    # date and never claims the catalogue is complete.
    at = _dialog_with_catalogue(
        monkeypatch, tmp_path, discovered=[], catalogue_names=[]
    )
    text = _all_text(at)
    assert "Catalogue" in text  # caption starts with "Catalogue: N known theatre(s)"
    assert "non-exhaustive" in text


def test_refresh_catalogue_button_removed(monkeypatch, tmp_path):
    # The catalogue is now maintained automatically on each dialog open.
    # The manual refresh button must be absent.
    at = _dialog_with_catalogue(
        monkeypatch, tmp_path, discovered=[], catalogue_names=[]
    )
    assert not at.exception
    assert not any(b.key == "refresh_catalogue" for b in at.button)


def test_auto_populate_adds_theatres_from_other_movies(monkeypatch, tmp_path):
    """Theatres from other loaded movies appear in the second dropdown
    automatically — no manual refresh required.

    Scenario: Train is selected.  Train's discovery returns Rohini Silver Screens
    (first dropdown).  A second loaded movie's discovery returns Kamala Cinemas.
    Kamala should appear in the second dropdown after the dialog opens.
    """
    import app_ui.catalog_refresh as cr
    from app_ui import theatre_catalog

    monkeypatch.setenv("SEATFINDER_CONFIG_DIR", str(tmp_path))
    theatre_catalog.reset_cache()

    # Train discovery → Rohini only (Kamala not listed for Train).
    monkeypatch.setattr(
        search,
        "discover_venues",
        lambda *a, **k: (["Rohini Silver Screens: Koyambedu"], []),
    )
    # Other movie (Makkal Kaavalan) discovery → Kamala Cinemas.
    monkeypatch.setattr(
        cr,
        "discover_by_provider",
        lambda *a, **k: {"district": ["Kamala Cinemas"]},
    )
    thr._provider_discover_cached.clear()

    at = _fresh(
        movie_cards=[
            _card("Train", district_content_id="176735"),
            _card("Makkal Kaavalan", district_content_id="99999"),
        ],
        selected_movie_key="train",
        selected_theatres=[],
        theatre_options=[],
        pref_date=_DIALOG_DATE,
    )
    at.button(key="open_add").click().run()
    assert not at.exception
    # Rohini is in the first dropdown (discovered for Train today).
    assert "modal_chk_Rohini Silver Screens: Koyambedu" in at.session_state
    # Kamala Cinemas (from Makkal Kaavalan's auto-populate) is in the second dropdown.
    assert "modal_nl_chk_Kamala Cinemas" in at.session_state
    # Rohini must NOT also appear in the second dropdown (no cross-dropdown duplicate).
    assert "modal_nl_chk_Rohini Silver Screens: Koyambedu" not in at.session_state


def test_bms_only_movie_title_passed_to_district_discovery(monkeypatch, tmp_path):
    """Regression test: when a movie has a BMS event code but no District content
    ID, the actual movie title must be passed to both cached discovery functions
    so District can resolve the movie by keyword search.

    Before the fix, title="" was hardcoded in both _discover_cached and
    _provider_discover_cached.  District's keyword search returns nothing for an
    empty title, so District venues were silently absent from every discovery
    result for BMS-only movies (all movies from the BMS explore page).

    Scenario: Scene (BMS-only) is the selected movie.  District returns
    Kamala Cinemas for Scene.  A second loaded movie (Makkal Kaavalan) is not
    listed for Scene.  Kamala must appear in the first dropdown (discovered for
    Scene) and NOT in the second dropdown.  Makkal's theatre appears only in the
    second dropdown after auto-populate.
    """
    import app_ui.catalog_refresh as cr
    from app_ui import theatre_catalog

    monkeypatch.setenv("SEATFINDER_CONFIG_DIR", str(tmp_path))
    theatre_catalog.reset_cache()

    # Track the title passed to discover_venues and discover_by_provider.
    captured_titles: list[str] = []

    def capturing_discover_venues(service, city, selected, date):
        captured_titles.append(selected.title)
        # Simulate District returning Kamala for Scene (title non-empty),
        # and nothing for empty-title calls.
        if selected.title == "Scene":
            return ["Kamala Cinemas", "Rohini Silver Screens"], []
        return [], []

    monkeypatch.setattr(search, "discover_venues", capturing_discover_venues)

    def capturing_discover_by_provider(service, city, movie, date=None):
        captured_titles.append(movie.title)
        if movie.title == "Makkal Kaavalan":
            return {"district": ["Vetri Theatres"]}
        return {}

    monkeypatch.setattr(cr, "discover_by_provider", capturing_discover_by_provider)
    thr._discover_cached.clear()
    thr._provider_discover_cached.clear()

    at = _fresh(
        movie_cards=[
            # Scene: BMS only (no district_content_id).
            _card("Scene", bms_event_code="ET00519986", bms_slug="scene"),
            # Second movie for auto-populate.
            _card("Makkal Kaavalan", district_content_id="99999"),
        ],
        selected_movie_key="scene",
        selected_theatres=[],
        theatre_options=[],
        pref_date=_DIALOG_DATE,
    )
    at.button(key="open_add").click().run()
    assert not at.exception

    # 1. The real title "Scene" was passed — not an empty string.
    assert "Scene" in captured_titles, (
        "District never received the actual title 'Scene'; "
        "got titles: " + str(captured_titles)
    )
    assert "" not in captured_titles, (
        "Empty title was still passed to discovery: " + str(captured_titles)
    )

    # 2. District's Kamala Cinemas is in the first dropdown (discovered for Scene).
    assert "modal_chk_Kamala Cinemas" in at.session_state

    # 3. Kamala must not also appear in the second dropdown.
    assert "modal_nl_chk_Kamala Cinemas" not in at.session_state

    # 4. Vetri Theatres (from auto-populate of Makkal Kaavalan) is in second dropdown.
    assert "modal_nl_chk_Vetri Theatres" in at.session_state


def test_second_dropdown_caption_counts_learned_discovery(monkeypatch, tmp_path):
    # The catalogue summary must reflect only discovery-derived theatres, not
    # the seed count, so the number is honest about what has actually been found.
    at = _dialog_with_catalogue(
        monkeypatch,
        tmp_path,
        discovered=["Brand New Discovered Hall"],
        catalogue_names=["Another Learned Hall"],
    )
    from app_ui import theatre_catalog

    meta = theatre_catalog.catalogue_metadata("Chennai")
    # total_count = known_theatres = only learned (not seed)
    total = meta["total_count"]
    assert total >= 1  # at least the learned theatres are counted
    assert total == meta["learned_count"]  # equals the number discovered/recorded
    assert f"Catalogue: {total} known theatre(s)" in _all_text(at)
