"""Session-state setup and the one source of truth for user selections.

Streamlit reruns the whole script on every interaction, so anything that must
survive a rerun lives in ``st.session_state``. This module seeds that state and
handles the knock-on effects of changing city (which invalidates the movie
catalogue, theatre defaults and any previous results).
"""

from __future__ import annotations

from datetime import date

import streamlit as st

from seatfinder import dates as dates_mod
from seatfinder import discovery
from seatfinder.catalog import Catalog, normalize
from seatfinder.preferences import DEFAULT_CHENNAI_THEATRES

DEFAULT_CITY = "Chennai"


def default_movie_card(catalog: Catalog) -> discovery.MovieCard:
    """A MovieCard for the bundled default movie, always selectable offline."""
    movie = catalog.default_movie()
    platforms = []
    if movie.bms_event_code:
        platforms.append("bms")
    if movie.district_content_id:
        platforms.append("district")
    return discovery.MovieCard(
        title=movie.title,
        booking_status=discovery.UNKNOWN,
        release_date=movie.release_date,
        language=None,
        poster=None,
        bms_event_code=movie.bms_event_code,
        bms_slug=movie.bms_slug,
        district_content_id=movie.district_content_id,
        district_slug=movie.district_slug,
        platforms=platforms,
    )


def _chennai(city: str) -> bool:
    return normalize(city) == normalize(DEFAULT_CITY)


# Catalogue-related session keys and their fresh-city defaults.
_CATALOGUE_DEFAULTS = {
    "catalogue_city": None,
    "catalogue_sources": [],
    "catalogue_partial": False,
    "catalogue_warnings": [],
    "catalogue_note": None,
    "catalogue_error": None,
    "catalogue_stale": False,
    "auto_attempt_city": None,
    "last_refreshed": None,
    "movies_show_all": False,
    "search_note": None,
    # Date picker follows the selected movie; reset so it recomputes per city.
    "date_context": None,
    "date_reason": None,
    "date_message": None,
}


def init_state(catalog: Catalog) -> None:
    ss = st.session_state
    ss.setdefault("city", DEFAULT_CITY)
    if "movie_cards" not in ss:
        card = default_movie_card(catalog)
        ss.movie_cards = [card]
        ss.selected_movie_key = card.key
    for key, value in _CATALOGUE_DEFAULTS.items():
        ss.setdefault(key, list(value) if isinstance(value, list) else value)
    ss.setdefault("pref_date", date.fromisoformat(dates_mod.today_ist()))
    ss.setdefault("pref_languages", ["Tamil", "English"])
    ss.setdefault("pref_timings", ["morning"])
    ss.setdefault("pref_seats", 2)
    ss.setdefault("pref_include_unknown", False)
    ss.setdefault("movie_offset", 0)
    ss.setdefault("theatre_page", 0)
    # Discovered theatres are scoped to a (city, movie, date) signature so they
    # never accumulate across movies. 'sig' identifies which search they belong
    # to; 'names' is that search's venue list.
    ss.setdefault("discovered", {"sig": None, "names": []})
    # Permanent per-city favourites (collection A): the seed for a movie that
    # has no saved selection yet. Chennai ships with a preset; other cities
    # start empty until the user saves one.
    if "theatre_options" not in ss:
        ss.theatre_options = list(DEFAULT_CHENNAI_THEATRES)
    # The active, editable priority list (collection B) for the current movie.
    # 'movie_theatres' stores one list per (city, movie); 'selected_theatres'
    # always points at the entry for the movie on screen. See
    # ``sync_movie_theatres``.
    ss.setdefault("movie_theatres", {})
    ss.setdefault("active_theatre_key", None)
    if "selected_theatres" not in ss:
        ss.selected_theatres = list(DEFAULT_CHENNAI_THEATRES)
    ss.setdefault("result", None)
    ss.setdefault("result_signature", None)
    # Which page is showing: "explore" (default), "alerts" or "activity".
    ss.setdefault("page", "explore")


def set_city(name: str, catalog: Catalog) -> None:
    """Switch city and clear everything that depended on the old one.

    The movie catalogue, discovered venues and any previous search result are
    city-specific, so they are reset. Theatre defaults return to the Chennai
    preset only for Chennai; other cities start empty for the user to discover.
    """
    ss = st.session_state
    if ss.get("city") == name:
        return
    ss.city = name
    card = default_movie_card(catalog)
    ss.movie_cards = [card]
    ss.selected_movie_key = card.key
    for key, value in _CATALOGUE_DEFAULTS.items():
        ss[key] = list(value) if isinstance(value, list) else value
    ss.discovered = {"sig": None, "names": []}
    ss.result = None
    ss.result_signature = None
    # A new city means a different (city, movie) key, so re-register the active
    # theatre list on the next render from this city's permanent favourites.
    ss.active_theatre_key = None
    if _chennai(name):
        ss.theatre_options = list(DEFAULT_CHENNAI_THEATRES)
        ss.selected_theatres = list(DEFAULT_CHENNAI_THEATRES)
    else:
        ss.theatre_options = []
        ss.selected_theatres = []


def sync_movie_theatres(city: str | None, movie_key: str | None) -> None:
    """Point ``selected_theatres`` at the list for the movie on screen.

    Each movie keeps its own priority list, stored in ``movie_theatres`` under a
    ``(city, movie)`` key, so switching movies never mixes or accumulates
    theatres. A movie seen for the first time inherits the city's permanent
    favourites (``theatre_options``); switching back to a movie restores exactly
    the list the user left it in.

    ``selected_theatres`` is kept as the *same list object* held in the store,
    so the existing in-place edits (reorder, add, remove) update both at once.
    """
    ss = st.session_state
    new_key = (city, movie_key)
    store = ss.movie_theatres
    old_key = ss.get("active_theatre_key")

    if old_key == new_key:
        # Already on this movie; make sure the store tracks the live list.
        store[new_key] = ss.selected_theatres
        return

    if old_key is not None:
        # Preserve the list the user was just editing.
        store[old_key] = ss.selected_theatres

    if new_key in store:
        ss.selected_theatres = store[new_key]
    elif old_key is None:
        # First movie this session: keep whatever is already selected (the
        # permanent favourites seeded in init_state, or test-injected state).
        store[new_key] = ss.selected_theatres
    else:
        # A movie with no saved list: start from this city's favourites.
        ss.selected_theatres = list(ss.get("theatre_options", []))
        store[new_key] = ss.selected_theatres

    ss.active_theatre_key = new_key
    ss.theatre_page = 0


def selected_movie_card() -> discovery.MovieCard | None:
    ss = st.session_state
    key = ss.get("selected_movie_key")
    for card in ss.get("movie_cards", []):
        if card.key == key:
            return card
    cards = ss.get("movie_cards", [])
    return cards[0] if cards else None


def preference_signature(**parts: object) -> str:
    """A compact string describing the current selections.

    Comparing this to the signature stored with a result tells us whether the
    displayed results are stale (the user changed something since searching).
    """
    return "|".join(f"{k}={parts[k]!r}" for k in sorted(parts))
