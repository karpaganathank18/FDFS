"""Explore movies: auto-loading catalogue, underline tabs, poster carousel.

Backend behaviour (auto-load once per city, Refresh, provider search, poster
resolution) is unchanged from earlier phases. This module only restyles the
section to the Figma design: underline category tabs, a horizontally
scrollable poster carousel with previous/next controls, and a white
selection outline + checkmark for the selected movie (no gold buttons).
"""

from __future__ import annotations

import html
from datetime import datetime

import streamlit as st

from seatfinder import discovery, posters
from seatfinder.catalog import Catalog, normalize
from seatfinder.errors import NotFoundError, SchemaError, SeatfinderError
from seatfinder.service import SeatService

from . import posters_local
from .icons import icon
from .state import default_movie_card

_TABS = {
    "All movies": "all",
    "Now showing": discovery.NOW_SHOWING,
    "Advance booking": discovery.ADVANCE,
    "Upcoming": discovery.UPCOMING,
}

# Badge label + CSS class per verified booking status. The status itself comes
# from the backend classifier (District metadata); we never fabricate it.
_CHIP = {
    discovery.NOW_SHOWING: ("Now Showing", "open"),
    discovery.ADVANCE: ("Advance Booking", "advance"),
    discovery.UPCOMING: ("Upcoming", "upcoming"),
    discovery.UNKNOWN: ("Status unverified", "unknown"),
}


def _platform(name: str) -> str:
    return {"bms": "BookMyShow", "district": "District"}.get(name, name)


@st.cache_data(ttl=3600, show_spinner=False)
def _poster_url(title: str, provider_url: str | None, year: str | None) -> str:
    """Resolve a poster without requiring TMDB.

    Priority: provider metadata, then TMDB only if a key happens to be set,
    then a verified local poster from ``assets/posters``, then the placeholder.
    The result is cached so the local file is read/encoded at most once an hour.
    """
    url, source = posters.resolve_poster(title, provider_url=provider_url, year=year)
    if source == posters.SOURCE_PLACEHOLDER:
        local = posters_local.local_poster(title)
        if local:
            return local
    return url


# Cap the number of live District lookups per catalogue load so we never scrape
# faster than a person browsing (see AGENTS.md); cached successes and existing
# posters do not count against it.
_MAX_POSTER_LOOKUPS = 25


def _match_result(
    results: list[dict], title: str, year: str | None, language: str | None
) -> dict | None:
    """Pick the District result that is the same film.

    Identity is verified by normalised title (required), release year (rejected
    when both are known and differ, so a same-named older film is not used), and
    language (used only to choose between otherwise-equal candidates, e.g. the
    Tamil vs Hindi listing of one title).
    """
    wanted = normalize(title)
    candidates = []
    for result in results:
        if normalize(result.get("title") or "") != wanted:
            continue
        result_year = (result.get("release_date") or "")[:4] or None
        if year and result_year and result_year != year:
            continue
        candidates.append(result)
    if not candidates:
        return None
    if language:
        for result in candidates:
            if (result.get("language") or "").casefold() == language.casefold():
                return result
    return candidates[0]


def _match_poster(
    results: list[dict], title: str, year: str | None, language: str | None
) -> str | None:
    """Image URL of the matching District result (only results with an image)."""
    match = _match_result([r for r in results if r.get("image")], title, year, language)
    return match.get("image") if match else None


@st.cache_data(ttl=21600, show_spinner=False)
def _district_lookup(_service: SeatService, city_name: str, title: str) -> list[dict]:
    """Cached District keyword search for one movie (one network call).

    ``_service`` is not hashed (cache key is city + title), so a movie is looked
    up once per six hours and both the poster and status derivations below reuse
    the same cached results. A "no match" (SchemaError / NotFoundError) returns
    an empty list; a genuine provider failure (UpstreamError etc.) propagates so
    it is not cached and callers can stop hammering the provider.
    """
    try:
        city_obj, _ = _service.resolve(city_name, None)
        return _service.providers["district"].search_movies(city_obj, title, limit=8)
    except (SchemaError, NotFoundError):
        return []


def _district_poster(
    _service: SeatService,
    city_name: str,
    title: str,
    year: str | None,
    language: str | None,
) -> str | None:
    """Verified District poster URL for a movie, or None."""
    results = _district_lookup(_service, city_name, title)
    return _match_poster(results, title, year, language)


def _district_status(
    _service: SeatService,
    city_name: str,
    title: str,
    year: str | None,
    language: str | None,
) -> str | None:
    """Verified booking status for a movie from District metadata, or None.

    Reuses the backend classifier on the matched District result. We only trust
    it when the result actually carries a release date, so a sparse or
    irrelevant search hit never fabricates a "Now Showing" badge.
    """
    results = _district_lookup(_service, city_name, title)
    match = _match_result(results, title, year, language)
    if not match or not match.get("release_date"):
        return None
    status = discovery.classify_booking_status(
        {
            "district": {
                "has_no_shows": match.get("has_no_shows"),
                "not_released": match.get("not_released"),
                "release_date": match.get("release_date"),
            }
        }
    )
    return status if status != discovery.UNKNOWN else None


def _enrich_posters(service: SeatService) -> None:
    """Fill posters for cards that have none, using District metadata.

    Runs once per catalogue load. Cards that already carry a provider poster are
    left alone; results are cached, so reruns and repeat loads do not re-request.
    If the provider is unreachable we stop after the first failure rather than
    retrying for every card.
    """
    ss = st.session_state
    city_name = ss.get("city")
    attempts = 0
    for card in ss.get("movie_cards", []):
        if card.poster:
            continue
        if attempts >= _MAX_POSTER_LOOKUPS:
            break
        attempts += 1
        try:
            poster = _district_poster(
                service, city_name, card.title, _year(card), card.language
            )
        except Exception:  # noqa: BLE001 - provider down: stop for this run
            break
        if poster:
            card.poster = poster


def _enrich_statuses(service: SeatService) -> None:
    """Upgrade unverified booking statuses using verified District metadata.

    Only cards still classified as Status unverified are checked. The District
    search is the same cached call used for posters, so no extra network happens
    for a movie already looked up. Cards District cannot confirm stay unverified
    (never fabricated); a provider outage stops the run.
    """
    ss = st.session_state
    city_name = ss.get("city")
    attempts = 0
    for card in ss.get("movie_cards", []):
        if card.booking_status != discovery.UNKNOWN:
            continue
        if attempts >= _MAX_POSTER_LOOKUPS:
            break
        attempts += 1
        try:
            status = _district_status(
                service, city_name, card.title, _year(card), card.language
            )
        except Exception:  # noqa: BLE001 - provider down: stop for this run
            break
        if status:
            card.booking_status = status


def _year(card: discovery.MovieCard) -> str | None:
    if card.release_date and len(card.release_date) >= 4:
        return card.release_date[:4]
    return None


# --------------------------------------------------------------------------- #
# Loading (the only network paths) — unchanged logic
# --------------------------------------------------------------------------- #


def _had_real_catalogue() -> bool:
    ss = st.session_state
    return (
        ss.get("catalogue_city") == ss.get("city")
        and len(ss.get("movie_cards", [])) > 1
    )


def _set_error(friendly: str, detail: str, *, keep_previous: bool) -> None:
    ss = st.session_state
    ss.catalogue_error = (friendly, detail)
    if keep_previous:
        ss.catalogue_stale = True


def _load(service: SeatService, catalog: Catalog, *, force: bool) -> None:
    ss = st.session_state
    city = ss.city
    had_real = _had_real_catalogue()
    verb = "Refreshing" if force else "Loading"
    try:
        with st.spinner(f"{verb} movies in {city}..."):
            city_obj, _ = service.resolve(city, None)
            result = discovery.discover_movies(service, city_obj, query="", limit=40)
    except SeatfinderError as exc:
        _set_error(
            f"Could not load movies for {city}: {exc.message}",
            exc.detail or exc.hint or exc.code,
            keep_previous=had_real,
        )
        return
    except Exception as exc:  # noqa: BLE001
        _set_error(
            "Movie discovery failed unexpectedly.", str(exc), keep_previous=had_real
        )
        return

    if not result.cards and had_real:
        ss.catalogue_stale = True
        message = (
            f"Refresh returned no movies for {city}; showing the previous catalogue."
        )
        ss.catalogue_error = (message, result.note or "")
        return

    default = default_movie_card(catalog)
    cards, selected = discovery.reconcile_cards(
        result.cards, default, ss.get("selected_movie_key")
    )
    ss.movie_cards = cards
    ss.selected_movie_key = selected
    ss.catalogue_city = city
    ss.catalogue_sources = result.sources
    ss.catalogue_partial = result.partial
    ss.catalogue_warnings = result.warnings
    ss.catalogue_note = result.note
    ss.catalogue_error = None
    ss.catalogue_stale = False
    ss.last_refreshed = datetime.now(discovery.IST).strftime("%H:%M:%S")
    ss.movie_offset = 0
    _enrich_posters(service)
    _enrich_statuses(service)


def _provider_search(service: SeatService, query: str) -> None:
    ss = st.session_state
    city = ss.city
    try:
        with st.spinner(f"Searching providers for '{query}'..."):
            city_obj, _ = service.resolve(city, None)
            result = discovery.discover_movies(service, city_obj, query=query, limit=20)
    except SeatfinderError as exc:
        ss.search_note = f"Provider search failed: {exc.message}"
        return
    except Exception as exc:  # noqa: BLE001
        ss.search_note = f"Provider search failed unexpectedly: {exc}"
        return
    if not result.cards:
        ss.search_note = f"No provider results for '{query}'."
        return
    before = len(ss.movie_cards)
    ss.movie_cards = discovery.merge_cards(ss.movie_cards, result.cards)
    added = len(ss.movie_cards) - before
    _enrich_posters(service)
    _enrich_statuses(service)
    ss.search_note = (
        f"Provider search for '{query}': {len(result.cards)} result(s), "
        f"{added} new; existing titles enriched with poster/booking data."
    )


def _ensure_loaded(service: SeatService, catalog: Catalog) -> None:
    ss = st.session_state
    city = ss.city
    if ss.get("catalogue_city") == city or ss.get("auto_attempt_city") == city:
        return
    ss.auto_attempt_city = city
    _load(service, catalog, force=False)


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #


def render(service: SeatService, catalog: Catalog) -> None:
    _ensure_loaded(service, catalog)
    ss = st.session_state

    head = st.columns([8, 1.4], vertical_alignment="center")
    with head[0]:
        st.markdown("<div class='sf-h2'>Explore movies</div>", unsafe_allow_html=True)
    with head[1]:
        a_prev, a_next, a_ref = st.columns(3, gap="small")
        cards_len = len(ss.get("movie_cards", []))
        with a_prev:
            if st.button(icon_label("chevron-left"), key="car_prev"):
                ss.movie_offset = max(0, ss.get("movie_offset", 0) - 2)
        with a_next:
            if st.button(icon_label("chevron-right"), key="car_next"):
                ss.movie_offset = min(
                    max(0, cards_len - 1), ss.get("movie_offset", 0) + 2
                )
        with a_ref:
            if st.button(
                icon_label("refresh"), key="car_refresh", help="Refresh movies"
            ):
                _load(service, catalog, force=True)
                st.rerun()

    tab_label = st.segmented_control(
        "Category",
        list(_TABS.keys()),
        default="All movies",
        key="movie_cat",
        label_visibility="collapsed",
    )
    status = _TABS.get(tab_label or "All movies", "all")

    _render_status()

    query = (ss.get("movie_query") or "").strip()
    if query and st.button(
        f"Search all providers for '{query}'", key="provider_search"
    ):
        _provider_search(service, query)
        st.rerun()
    if ss.get("search_note"):
        st.caption(ss.search_note)

    cards = discovery.cards_for_status(ss.movie_cards, status)
    if query:
        q = query.casefold()
        cards = [c for c in cards if q in c.title.casefold()]
    if not cards:
        st.info("No movies match this tab or search. Try 'All movies' or Refresh.")
        return

    offset = min(ss.get("movie_offset", 0), max(0, len(cards) - 1))
    _carousel(cards[offset:])


def icon_label(name: str) -> str:
    # Streamlit button labels are plain text; a short unicode stands in for the
    # arrow/refresh glyphs on these tiny controls.
    return {"chevron-left": "‹", "chevron-right": "›", "refresh": "⟳"}.get(name, "•")


def _render_status() -> None:
    ss = st.session_state
    sources = ss.get("catalogue_sources") or []
    bits = [f"{len(ss.movie_cards)} movie(s)"]
    if sources:
        bits.append("Sources: " + ", ".join(_platform(s) for s in sources))
    if ss.get("last_refreshed"):
        bits.append(f"Updated {ss.last_refreshed} IST")
    if ss.get("catalogue_stale"):
        state_word = "Stale — showing cached"
    elif ss.get("catalogue_city") != ss.get("city"):
        state_word = "Default only"
    elif ss.get("catalogue_partial"):
        state_word = "Partial catalogue"
    else:
        state_word = "Live catalogue"
    bits.append(state_word)
    summary = " · ".join(bits)

    # Everything else (provider warnings, notes, poster hint) is folded into the
    # tooltip of a single info chip so it does not clutter the page.
    details: list[str] = [summary]
    for warning in ss.get("catalogue_warnings") or []:
        platform = warning.get("platform")
        tag = f"{_platform(platform)}: " if platform else ""
        details.append(f"{tag}{warning.get('message', '')}")
    note = ss.get("catalogue_note")
    if note:
        details.append(note)
    if (
        any(not c.poster for c in ss.get("movie_cards", []))
        and not posters.tmdb_api_key()
    ):
        details.append(
            "Some posters are placeholders. Set TMDB_API_KEY for real posters "
            "(see the README)."
        )

    tooltip = html.escape("\n".join(details), quote=True)
    st.markdown(
        f"<span class='sf-info' title='{tooltip}'>{icon('info', 13)}"
        f"<span>{html.escape(summary)}</span></span>",
        unsafe_allow_html=True,
    )

    # A genuine load failure stays visible (not hidden inside a tooltip).
    error = ss.get("catalogue_error")
    if error:
        st.error(error[0])
        if error[1]:
            with st.expander("Technical details"):
                st.code(str(error[1]))


def _carousel(cards: list[discovery.MovieCard]) -> None:
    cols = st.columns(len(cards))
    for index, (col, card) in enumerate(zip(cols, cards)):
        with col:
            if index == 0:
                st.markdown("<span class='sf-car'></span>", unsafe_allow_html=True)
            _card(card)


def _card(card: discovery.MovieCard) -> None:
    selected = st.session_state.get("selected_movie_key") == card.key
    poster = _poster_url(card.title, card.poster, _year(card))
    chip_text, chip_cls = _CHIP.get(card.booking_status, _CHIP[discovery.UNKNOWN])
    title = html.escape(card.title)
    badge = f"<div class='mv-badge'>{icon('check', 16)}</div>" if selected else ""
    st.markdown(
        f"<div class='mv-card {'selected' if selected else ''}'>"
        f"<img class='mv-poster' src='{html.escape(poster)}' alt='{title} poster'/>"
        f"<span class='mv-tag {chip_cls}'>{chip_text}</span>{badge}</div>"
        f"<div class='mv-title' title='{title}'>{title}</div>",
        unsafe_allow_html=True,
    )
    label = "✓ Selected" if selected else "Select"
    if st.button(
        label,
        key=f"mv_{card.key}",
        use_container_width=True,
        type="primary" if selected else "secondary",
    ):
        st.session_state.selected_movie_key = card.key
        st.rerun()
