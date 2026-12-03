"""SeatFinder - Figma-based frontend over the existing backend.

Phase 1.6 built the Explore page (top nav, movie search, carousel, preferences
panel, white primary action, search results). Phase 2 adds three things without
redesigning Explore:

* a **Create alert** action that snapshots the current preferences,
* a **My Alerts** page to manage saved alerts, and
* an **Activity** page showing the monitor's real history.

The nav switches between pages. Alert data lives in SQLite (``seatfinder.storage``)
and is checked by a separate background worker (``seatfinder.worker``); this UI
never starts monitoring itself.

Run (Windows PowerShell):
    .\\.venv\\Scripts\\streamlit run streamlit_app.py
"""

from __future__ import annotations

import streamlit as st

from app_ui import (
    activity,
    city_modal,
    datesync,
    movies,
    preferences_ui,
    results,
    state,
    styles,
    theatre_catalog,
)
from app_ui import (
    alerts as alerts_ui,
)
from app_ui.preferences_ui import DEFAULT_DATE, FIGMA_TIMINGS
from seatfinder import search
from seatfinder.catalog import Catalog
from seatfinder.config import Config
from seatfinder.errors import SeatfinderError
from seatfinder.notifications import NotificationProvider, provider_from_env
from seatfinder.preferences import Preferences, TheatrePreference
from seatfinder.service import SeatService
from seatfinder.storage import AlertStore, default_db_path


@st.cache_resource(show_spinner=False)
def get_service() -> SeatService:
    return SeatService(Config.load(), platform="both")


@st.cache_resource(show_spinner=False)
def get_catalog() -> Catalog:
    return Catalog()


@st.cache_resource(show_spinner=False)
def _cached_store() -> AlertStore:
    return AlertStore(default_db_path())


@st.cache_resource(show_spinner=False)
def _cached_notifier() -> NotificationProvider:
    return provider_from_env()


def get_store() -> AlertStore:
    """The one alerts database for this process (tests may inject their own)."""
    override = st.session_state.get("_store")
    return override if override is not None else _cached_store()


def get_notifier() -> NotificationProvider:
    override = st.session_state.get("_notifier")
    return override if override is not None else _cached_notifier()


def _signature(prefs: preferences_ui.ShowPreferences) -> str:
    card = state.selected_movie_card()
    return state.preference_signature(
        city=st.session_state.get("city"),
        movie=card.key if card else None,
        date=prefs.date.isoformat(),
        languages=tuple(prefs.languages),
        unknown=prefs.include_unknown,
        timings=tuple(prefs.timing_keys),
        custom=(
            None
            if prefs.custom_window is None
            else (prefs.custom_window.start_minute, prefs.custom_window.end_minute)
        ),
        seats=prefs.min_seats,
        theatres=tuple(st.session_state.selected_theatres),
    )


def _can_search(prefs: preferences_ui.ShowPreferences) -> bool:
    card = state.selected_movie_card()
    movie_ok = bool(card and card.to_selected_movie().is_resolvable())
    language_ok = bool(prefs.languages) or prefs.include_unknown
    return (
        movie_ok
        and bool(st.session_state.selected_theatres)
        and language_ok
        and bool(prefs.time_windows())
    )


def _run(service: SeatService, prefs: preferences_ui.ShowPreferences) -> None:
    card = state.selected_movie_card()
    city = st.session_state.get("city")
    preferences = Preferences(
        city=city,
        movie=card.to_selected_movie(),
        date=prefs.date.isoformat(),
        # Attach the catalogue's verified aliases so a venue chosen under its
        # canonical name is still matched when a provider lists it under a
        # verified alternate spelling (name-token matcher is unchanged).
        theatres=[
            TheatrePreference(name=n, aliases=theatre_catalog.aliases_for(city, n))
            for n in st.session_state.selected_theatres
        ],
        languages=prefs.languages,
        include_unknown_languages=prefs.include_unknown,
        time_windows=prefs.time_windows(),
        min_adjacent_seats=prefs.min_seats,
    )
    problems = preferences.validate()
    if problems:
        st.session_state.result = None
        st.error("Please fix these before searching:")
        for problem in problems:
            st.markdown(f"- {problem}")
        return
    try:
        with st.spinner(
            "Fetching live listings and checking seat maps in priority order..."
        ):
            result = search.run_search(service, preferences)
    except SeatfinderError as exc:
        st.session_state.result = None
        st.error(f"Search failed: {exc.message}")
        return
    except Exception as exc:  # noqa: BLE001
        st.session_state.result = None
        st.error(f"Search failed unexpectedly: {exc}")
        return

    timing_labels = [
        FIGMA_TIMINGS[k][0] for k in prefs.timing_keys if k in FIGMA_TIMINGS
    ]
    if prefs.custom_window is not None:
        timing_labels.append("Custom")
    st.session_state.result = result
    st.session_state.result_signature = _signature(prefs)
    st.session_state.result_requested_seats = prefs.min_seats
    st.session_state.result_summary = {
        "movie": result.movie_title,
        "date": prefs.date.strftime("%d %b %Y"),
        "theatres": len(st.session_state.selected_theatres),
        "languages": list(prefs.languages),
        "timings": timing_labels,
        "seats": prefs.min_seats,
    }


def _hero() -> None:
    cols = st.columns([5, 3], vertical_alignment="center")
    with cols[0]:
        st.markdown(
            "<div class='sf-hero'><div class='sf-h1'>Find your next show.</div>"
            "<div class='sf-sub'>Your favourite movies. Your preferred theatres. "
            "Your perfect seats.</div></div>",
            unsafe_allow_html=True,
        )
    with cols[1]:
        st.text_input(
            "Search movies",
            key="movie_query",
            placeholder="Search movies...",
            label_visibility="collapsed",
        )


def _explore(service: SeatService, catalog: Catalog, store: AlertStore) -> None:
    _hero()

    movies.render(service, catalog)
    datesync.sync(service)

    card = state.selected_movie_card()
    # Point the editable theatre list at the selected movie's own list so
    # theatres never accumulate or leak across movies.
    state.sync_movie_theatres(st.session_state.get("city"), card.key if card else None)
    movie = card.to_selected_movie() if card else None
    date_value = st.session_state.get("pref_date") or DEFAULT_DATE
    result_present = st.session_state.get("result") is not None

    if result_present:
        from app_ui.icons import icon

        st.markdown(
            f"<div class='sf-notice'><span class='ic'>{icon('lock', 13)}</span>"
            "Preferences locked for this search · Editing will mark results as "
            "outdated.</div>",
            unsafe_allow_html=True,
        )

    st.write("")
    show_prefs = preferences_ui.render(service, movie, date_value.isoformat())
    # Stash the live preferences so "Create alert" can snapshot them.
    st.session_state["_show_prefs"] = show_prefs

    st.write("")
    disabled = not _can_search(show_prefs)
    key = "sf_again" if result_present else "sf_find"
    label = (
        "Search again with updated preferences"
        if result_present
        else "Validate & Find Seats"
    )
    if st.button(label, key=key, use_container_width=True, disabled=disabled):
        _run(service, show_prefs)
        st.rerun()
    if disabled:
        st.caption(
            "Pick a movie with a provider ID, at least one theatre, a language "
            "(or allow unknown) and a time window to enable the search."
        )

    # Create alert is available even when nothing is listed yet, so upcoming
    # movies and theatres without open bookings can still be monitored.
    st.write("")
    create_cols = st.columns([1, 2], vertical_alignment="center")
    with create_cols[0]:
        if st.button(
            "＋  Create alert", key="explore_create_alert", use_container_width=True
        ):
            alerts_ui.create_alert_dialog(store)
    with create_cols[1]:
        st.caption(
            "Save these preferences and get a mobile notification when matching "
            "adjacent seats are confirmed — even before bookings open."
        )

    result = st.session_state.get("result")
    if result is not None:
        st.write("")
        stale = st.session_state.get("result_signature") != _signature(show_prefs)
        poster = movies._poster_url(
            result.movie_title,
            card.poster if card else None,
            (card.release_date[:4] if card and card.release_date else None),
        )
        results.render(
            result,
            poster_url=poster,
            requested_seats=st.session_state.get(
                "result_requested_seats", show_prefs.min_seats
            ),
            stale=stale,
            summary=st.session_state.get("result_summary", {}),
        )


def main() -> None:
    st.set_page_config(page_title="FDFS", page_icon="🎬", layout="wide")
    service = get_service()
    catalog = get_catalog()
    state.init_state(catalog)
    styles.inject()
    store = get_store()
    notifier = get_notifier()

    page = st.session_state.get("page", "explore")
    city_modal.render_header(catalog, page)

    if page == "alerts":
        alerts_ui.render(service, catalog, store, notifier)
    elif page == "activity":
        activity.render(store)
    else:
        _explore(service, catalog, store)


if __name__ == "__main__":
    main()
