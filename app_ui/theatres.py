"""Preferred-theatre priority list with per-row reorder controls."""

from __future__ import annotations

import html

import streamlit as st

from seatfinder import search
from seatfinder.catalog import normalize
from seatfinder.errors import SeatfinderError
from seatfinder.preferences import SelectedMovie
from seatfinder.service import SeatService

from . import catalog_refresh, theatre_catalog
from .icons import icon


def _move(index: int, delta: int) -> None:
    items = st.session_state.selected_theatres
    new = index + delta
    if 0 <= new < len(items):
        items[index], items[new] = items[new], items[index]


def _apply_order(selected: list[str], new_order: list[str]) -> bool:
    """Reorder ``selected`` in place to match ``new_order``; True if changed.

    Only names already in ``selected`` are honoured (the drag component can only
    reorder what it was given); any name missing from ``new_order`` is appended
    so nothing is ever silently dropped. Edits mutate the list in place so the
    per-movie store (which holds the same object) stays in sync.
    """
    filtered = [n for n in new_order if n in selected]
    for name in selected:
        if name not in filtered:
            filtered.append(name)
    if filtered == selected:
        return False
    selected[:] = filtered
    return True


def render_column(
    service: SeatService, movie: SelectedMovie | None, date_str: str
) -> None:
    """Left column of the unified preferences panel: theatre priority list."""
    st.markdown(
        "<div class='sf-coltitle'><div class='sf-h3'>Preferred theatres</div>"
        "<div class='sf-desc'>Search theatres in your preferred order.</div></div>",
        unsafe_allow_html=True,
    )
    if st.button("＋  Add theatre", use_container_width=True, key="open_add"):
        _add_dialog(service, movie, date_str)

    selected = st.session_state.selected_theatres
    if not selected:
        st.info("No theatres yet. Use 'Add theatre' to choose or type one.")
    else:
        _render_rows(selected)

    st.markdown(
        "<div class='sf-notice' style='margin-top:4px'><span class='ic'>"
        f"{icon('grip', 12)}</span>Priority decides which match ranks first.</div>",
        unsafe_allow_html=True,
    )


_PAGE_SIZE = 6


def _render_rows(selected: list[str]) -> None:
    """Render the priority rows, max 6 per page, with pagination."""
    ss = st.session_state
    total = len(selected)
    pages = max(1, (total + _PAGE_SIZE - 1) // _PAGE_SIZE)
    page = min(max(0, ss.get("theatre_page", 0)), pages - 1)
    ss.theatre_page = page
    start = page * _PAGE_SIZE

    for index in range(start, min(start + _PAGE_SIZE, total)):
        name = selected[index]
        first = index == 0
        last = index == total - 1
        cols = st.columns([6, 1, 1, 1], vertical_alignment="center")
        first_tag = "<span class='first'>First priority</span>" if first else ""
        safe = html.escape(name)
        cols[0].markdown(
            f"<div class='sf-trow'><span class='num'>{index + 1}</span>"
            f"<span class='name' title='{safe}'>{safe}</span>{first_tag}</div>",
            unsafe_allow_html=True,
        )
        if cols[1].button("↑", key=f"up_{index}", help="Move up", disabled=first):
            _move(index, -1)
            st.rerun()
        if cols[2].button("↓", key=f"dn_{index}", help="Move down", disabled=last):
            _move(index, 1)
            st.rerun()
        if cols[3].button("✕", key=f"rm_{index}", help="Remove"):
            selected.pop(index)
            st.rerun()

    if pages > 1:
        nav = st.columns([1, 2, 1], vertical_alignment="center")
        if nav[0].button("‹", key="tpage_prev", disabled=page == 0):
            ss.theatre_page = page - 1
            st.rerun()
        nav[1].markdown(
            f"<div style='text-align:center;color:var(--muted);font-size:12px'>"
            f"Page {page + 1} of {pages} · {total} theatres</div>",
            unsafe_allow_html=True,
        )
        if nav[2].button("›", key="tpage_next", disabled=page >= pages - 1):
            ss.theatre_page = page + 1
            st.rerun()


def _discovery_sig(movie: SelectedMovie | None, date_str: str) -> tuple | None:
    """Identity of a discovery result: city + movie provider IDs + date.

    If any of these differ, a stored discovered list belongs to a different
    search and must not be shown.
    """
    if movie is None or not movie.is_resolvable():
        return None
    return (
        st.session_state.get("city"),
        movie.bms_event_code,
        movie.district_content_id,
        date_str,
    )


def _canon(name: str, city: str | None) -> frozenset:
    """Canonical key for a venue: normalised word tokens minus the city suffix.

    This collapses provider spelling variants of the same physical cinema, e.g.
    'AGS Cinemas OMR: Navlur' and 'AGS Cinemas OMR, Navlur, Chennai', while
    keeping genuinely different branches ('... T. Nagar') apart.
    """
    tokens = set(normalize(name).split()) - set(normalize(city or "").split())
    return frozenset(tokens)


def _available(
    discovered: list[str], saved: list[str], selected: list[str], city: str | None
) -> list[str]:
    """Merge discovered + saved theatres, dedupe variants, drop already-selected.

    When two names map to the same canonical venue the longer (more complete)
    name is kept.
    """
    selected_keys = {_canon(n, city) for n in selected}
    groups: dict[frozenset, str] = {}
    order: list[frozenset] = []
    for name in [*discovered, *saved]:
        key = _canon(name, city)
        if not key or key in selected_keys:
            continue
        if key not in groups:
            groups[key] = name
            order.append(key)
        elif len(name) > len(groups[key]):
            groups[key] = name
    return [groups[key] for key in order]


def _identity(name: str, city: str | None) -> frozenset:
    """Alias-aware canonical identity for a venue (bridges verified spellings).

    Delegates to the catalogue so the dialog and the catalogue agree on when two
    names are the same physical theatre. Distinct branches keep distinct keys.
    """
    return theatre_catalog.canonical_key(name, city)


def _append_unique(selected: list[str], chosen: list[str], city: str | None) -> None:
    """Append chosen names to the preferred list, skipping identity duplicates.

    Existing selections, their order and their priorities are untouched; new
    theatres land at the end, where the user can reorder them.
    """
    keys = {_identity(n, city) for n in selected}
    for name in chosen:
        key = _identity(name, city)
        if key and key not in keys:
            selected.append(name)
            keys.add(key)


def _not_listed(
    catalogue: list[str],
    first_section: list[str],
    selected: list[str],
    city: str | None,
) -> list[str]:
    """Known city theatres minus those already shown in the discovered/saved
    section and minus already-selected ones (de-duplicated by venue identity).

    This is the "known city theatres - currently listed = not currently listed"
    rule. Excluding the first section guarantees no duplicate between the two
    dropdowns and the preferred list.
    """
    exclude = {_identity(n, city) for n in first_section}
    exclude |= {_identity(n, city) for n in selected}
    out: list[str] = []
    seen: set[frozenset] = set()
    for name in catalogue:
        key = _identity(name, city)
        if not key or key in exclude or key in seen:
            continue
        seen.add(key)
        out.append(name)
    return out


def _picker(
    prefix: str,
    available: list[str],
    city: str | None,
    *,
    sig: tuple | None,
    height: int,
    empty_msg: str,
) -> list[str]:
    """A searchable checkbox multi-select with Select-all; returns chosen names.

    Mirrors the discovered-section control but uses its own ``prefix`` for every
    widget key, so the two sections never share selection state. Selections
    survive a filter change (chosen is read from the full ``available`` list).
    """
    ss = st.session_state
    sa_key = f"{prefix}_sel_all"
    sa_prev_key = f"_{prefix}_sa_prev"
    sig_key = f"_{prefix}_sig"
    chk_prefix = f"{prefix}_chk_"

    query = st.text_input(
        "Search",
        key=f"{prefix}_search",
        placeholder="Filter by name...",
        label_visibility="collapsed",
    )
    needle = (query or "").strip().lower()
    shown = [n for n in available if needle in n.lower()] if needle else available

    curr_sa = ss.get(sa_key, False)
    prev_sa = ss.get(sa_prev_key, curr_sa)
    sa_clicked = curr_sa != prev_sa

    # Discard stale checkbox state when the movie/city/date context changes.
    if sig != ss.get(sig_key):
        for key in [k for k in ss if k.startswith(chk_prefix)]:
            del ss[key]
        ss[sa_key] = False
        ss[sa_prev_key] = False
        ss[sig_key] = sig
        curr_sa = False
        sa_clicked = False

    if sa_clicked:
        for name in shown:
            ss[f"{chk_prefix}{name}"] = curr_sa
        ss[sa_prev_key] = curr_sa
    else:
        all_shown = bool(shown) and all(
            ss.get(f"{chk_prefix}{n}", False) for n in shown
        )
        ss[sa_key] = all_shown
        ss[sa_prev_key] = all_shown

    label = "Select all matching" if needle else "Select all"
    with st.container(height=height):
        if not available:
            st.caption(empty_msg)
        elif not shown:
            st.caption("No theatres match your search.")
        else:
            st.checkbox(label, key=sa_key)
            st.markdown(
                "<div style='border-top:1px solid #27272a;margin:4px 0 6px'></div>",
                unsafe_allow_html=True,
            )
            for name in shown:
                st.checkbox(name, key=f"{chk_prefix}{name}")
    return [n for n in available if ss.get(f"{chk_prefix}{n}", False)]


def _catalogue_meta_caption(city: str | None, movies_pending: int = 0) -> None:
    """Compact, honest catalogue status line (size, coverage, build progress).

    Shows how many theatres are known from actual discovery, the per-provider
    split when available, and whether more movies are still being processed.
    Never claims completeness — the catalogue is a non-exhaustive union built
    from whatever has been discovered so far.
    """
    try:
        meta = theatre_catalog.catalogue_metadata(city)
    except Exception:  # noqa: BLE001 - the catalogue is a convenience only
        return
    total = meta.get("total_count", meta.get("count", 0))
    bits = [f"Catalogue: {total} known theatre(s)"]
    if meta.get("provider_verified_count"):
        bits.append(f"BookMyShow {meta['bms_count']}")
        bits.append(f"District {meta['district_count']}")
    else:
        bits.append("coverage building")
    if movies_pending > 0:
        bits.append(f"{movies_pending} movie(s) still to discover")
    elif total > 0:
        updated = meta.get("last_updated")
        if updated:
            bits.append(f"updated {updated[:10]}")
    bits.append("non-exhaustive")
    st.caption(" · ".join(bits))


@st.cache_data(ttl=600, show_spinner=False)
def _provider_discover_cached(
    _service: SeatService,
    city: str,
    title: str,
    bms: str | None,
    bms_slug: str | None,
    district: str | None,
    district_slug: str | None,
) -> dict[str, list[str]]:
    """Cached provider-attributed discovery for one (city, movie). ``_service``
    is not hashed; the cache key is city + title + provider IDs, so each movie
    is fetched once per TTL and a Streamlit rerun reuses the result.

    ``title`` must be the actual movie title so that District can resolve the
    movie by keyword search when no ``district`` content ID is available yet.
    """
    movie = SelectedMovie(
        title=title,
        bms_event_code=bms,
        bms_slug=bms_slug,
        district_content_id=district,
        district_slug=district_slug,
    )
    return catalog_refresh.discover_by_provider(_service, city, movie)


def _provider_discover(
    service: SeatService, city: str, movie: SelectedMovie
) -> dict[str, list[str]]:
    return _provider_discover_cached(
        service,
        city,
        movie.title,
        movie.bms_event_code,
        movie.bms_slug,
        movie.district_content_id,
        movie.district_slug,
    )


def _provider_warning_note(warnings: list[dict]) -> str:
    """A compact note about provider-level failures, shown next to the count.

    If District failed to find the movie (typically because it has no District
    listing or the network is unavailable), say so explicitly rather than letting
    the user assume all 0 District theatres means District has no listings.
    """
    district_errors = [w for w in warnings if w.get("platform") == "district"]
    if not district_errors:
        return ""
    codes = {w.get("code", "") for w in district_errors}
    if "CONTENT_NOT_LISTED" in codes:
        return "(District: movie not listed)"
    return "(District: unavailable)"


_AUTO_POPULATE_BATCH = 5  # max new movies to process per dialog open


def _auto_populate_catalogue(
    service: SeatService,
    city: str | None,
    skip_title: str,
    skip_bms: str | None,
    skip_district: str | None,
) -> None:
    """Discover venues from other loaded movies and record them in the catalogue.

    Called every time the Add-theatres dialog opens.  Uses the existing
    per-movie TTL cache (``_provider_discover_cached``, 10-min Streamlit cache)
    so each movie is fetched at most once per session; cache hits return in
    milliseconds.  Processes at most ``_AUTO_POPULATE_BATCH`` previously-unseen
    movies per dialog open to keep the dialog responsive; subsequent opens
    continue where this one left off.

    Results are recorded with provider attribution so that coverage metadata
    (BookMyShow N / District N) reflects actual discoveries rather than the
    unverified bundled seed.
    """
    if not city:
        return
    ss = st.session_state
    # City-scoped processed set so switching cities re-processes that city's movies.
    processed: set = ss.setdefault(f"_cat_proc_{city}", set())
    cards = ss.get("movie_cards", [])
    new = 0
    for card in cards:
        if new >= _AUTO_POPULATE_BATCH:
            break
        try:
            movie = card.to_selected_movie()
            if not movie.is_resolvable():
                continue
        except Exception:  # noqa: BLE001 S112 - skip malformed cards, continue is intentional
            continue
        key = (movie.bms_event_code, movie.district_content_id)
        # Skip the movie already shown in the first section.
        if key == (skip_bms, skip_district):
            continue
        if key in processed:
            continue
        processed.add(key)
        new += 1
        try:
            grouped = _provider_discover_cached(
                service,
                city,
                movie.title,
                movie.bms_event_code,
                movie.bms_slug,
                movie.district_content_id,
                movie.district_slug,
            )
            for prov, pnames in grouped.items():
                if pnames:
                    theatre_catalog.record_theatres(city, pnames, provider=prov)
        except Exception:  # noqa: BLE001 S110 - catalogue is best-effort, pass is intentional
            pass


def _not_listed_section(
    not_listed: list[str],
    city: str | None,
    selected: list[str],
    sig: tuple | None,
    discovery_ok: bool,
    movies_pending: int = 0,
) -> None:
    """Second dropdown: known city theatres not currently listed for this movie."""
    st.markdown(
        "<div class='sf-label' style='margin-top:12px'>Theatres not yet listed</div>",
        unsafe_allow_html=True,
    )
    _catalogue_meta_caption(city, movies_pending)
    note = (
        "Select theatres to monitor — known theatres in this city not currently "
        "listed for this movie and date."
        if discovery_ok
        else "Listing status unknown: current listings could not be checked. "
        "These are known theatres in this city."
    )
    st.markdown(
        f"<div class='sf-desc' style='color:#FBBF24'>{html.escape(note)}</div>",
        unsafe_allow_html=True,
    )
    empty_msg = (
        "Catalogue is building — more theatres appear as you open this dialog "
        "while movies are loaded."
        if movies_pending > 0
        else "No other known theatres for this city yet. Use 'Add manually'."
    )
    chosen = _picker(
        "modal_nl",
        not_listed,
        city,
        sig=sig,
        height=160,
        empty_msg=empty_msg,
    )
    st.caption(
        f"{len(chosen)} selected · {len(not_listed)} known theatre(s) not "
        "currently listed · catalogue may be incomplete"
    )
    if st.button(
        "Add selected theatres to monitor",
        type="primary",
        use_container_width=True,
        key="add_selected_nl",
        disabled=not chosen,
    ):
        _append_unique(selected, chosen, city)
        st.rerun()


@st.cache_data(ttl=600, show_spinner=False)
def _discover_cached(
    _service: SeatService,
    city: str,
    title: str,
    bms: str | None,
    bms_slug: str | None,
    district: str | None,
    district_slug: str | None,
    date: str,
) -> tuple[list[str], list[dict]]:
    """Cached venue discovery for one (city, movie, date). ``_service`` is not
    hashed; the cache key is city + title + provider IDs + date, so a different
    movie or date is a different cache entry.

    ``title`` must be the actual movie title so that District can resolve the
    movie by keyword search when no ``district`` content ID is available yet.
    Returns ``(venue_names, provider_warnings)`` so the caller can surface
    District failures rather than silently treating them as zero theatres.
    """
    selected = SelectedMovie(
        title=title,
        bms_event_code=bms,
        bms_slug=bms_slug,
        district_content_id=district,
        district_slug=district_slug,
    )
    return search.discover_venues(_service, city, selected, date)


@st.dialog("Add theatres")
def _add_dialog(
    service: SeatService, movie: SelectedMovie | None, date_str: str
) -> None:
    """Centered modal to discover and add theatres for the current movie.

    Discovery is scoped to this movie/city/date and runs (cached) when the
    dialog opens, so the list always belongs to the selected movie and never
    accumulates across movies. Added theatres go only to the preferred list.
    """
    ss = st.session_state
    selected = ss.selected_theatres
    city = ss.get("city")
    sig = _discovery_sig(movie, date_str)
    names: list[str] = []
    discovery_ok = False

    if movie is None or not movie.is_resolvable():
        st.caption("Pick a movie with a provider identifier to discover theatres.")
    else:
        try:
            with st.spinner("Finding theatres..."):
                names, disc_warnings = _discover_cached(
                    service,
                    city,
                    movie.title,
                    movie.bms_event_code,
                    movie.bms_slug,
                    movie.district_content_id,
                    movie.district_slug,
                    date_str,
                )
            ss.discovered = {"sig": sig, "names": names}
            discovery_ok = True
            provider_note = _provider_warning_note(disc_warnings)
            st.caption(
                f"{len(names)} theatre(s) discovered for this movie on {date_str}."
                + (f" {provider_note}" if provider_note else "")
            )
        except SeatfinderError as exc:
            ss.discovered = {"sig": sig, "names": []}
            st.caption(f"Discovery failed: {exc.message}")
        except Exception as exc:  # noqa: BLE001
            ss.discovered = {"sig": sig, "names": []}
            st.caption(f"Discovery failed unexpectedly: {exc}")

    available = _available(names, ss.get("theatre_options", []), selected, city)

    # A searchable checkbox list (not a BaseWeb multiselect) so the chips are
    # always readable and a long list stays usable. Checked names are collected
    # fresh on each run from the checkbox return values.
    st.markdown(
        "<div class='sf-label' style='margin-top:4px'>Choose from discovered / "
        "saved theatres</div>",
        unsafe_allow_html=True,
    )
    query = st.text_input(
        "Search theatres",
        key="modal_search",
        placeholder="Filter by name...",
        label_visibility="collapsed",
    )
    needle = (query or "").strip().lower()
    shown = [n for n in available if needle in n.lower()] if needle else available

    # --- Select-all state management ---
    # We distinguish a user toggle on the select-all checkbox from a rerun
    # triggered by something else (individual box, search query) by comparing
    # the current checkbox value against what we stored last run.
    curr_sa = ss.get("modal_sel_all", False)
    prev_sa = ss.get("_modal_sa_prev", curr_sa)
    sa_was_clicked = curr_sa != prev_sa

    # If the discovery context (city/movie/date) changed since the checkboxes
    # were last active, discard stale individual selections so a different
    # movie's theatres never appear pre-checked.
    last_sig = ss.get("_modal_sig")
    if sig != last_sig:
        for key in [k for k in ss if k.startswith("modal_chk_")]:
            del ss[key]
        ss["modal_sel_all"] = False
        ss["_modal_sa_prev"] = False
        ss["_modal_sig"] = sig
        curr_sa = False
        prev_sa = False
        sa_was_clicked = False

    if sa_was_clicked:
        # Propagate to items currently visible in the filtered list only;
        # items outside the filter retain their existing state.
        for name in shown:
            ss[f"modal_chk_{name}"] = curr_sa
        ss["_modal_sa_prev"] = curr_sa
        all_shown_checked = curr_sa
    else:
        # Rerun triggered by something else: sync select-all to reflect truth.
        # Partial selection (indeterminate) → show unchecked (Streamlit has no
        # native indeterminate state).
        all_shown_checked = bool(shown) and all(
            ss.get(f"modal_chk_{n}", False) for n in shown
        )
        ss["modal_sel_all"] = all_shown_checked
        ss["_modal_sa_prev"] = all_shown_checked

    sel_all_label = "Select all matching theatres" if needle else "Select all"

    with st.container(height=220):
        if not available:
            st.caption("No new theatres to add for this movie.")
        elif not shown:
            st.caption("No theatres match your search.")
        else:
            # Select all appears as the first item, with a subtle divider below.
            st.checkbox(sel_all_label, key="modal_sel_all")
            st.markdown(
                "<div style='border-top:1px solid #27272a;margin:4px 0 6px'></div>",
                unsafe_allow_html=True,
            )
            for name in shown:
                st.checkbox(name, key=f"modal_chk_{name}")

    # Count and "Add selected" operate on ALL checked items across the full
    # (unfiltered) available list, so selections survive a filter change.
    chosen = [n for n in available if ss.get(f"modal_chk_{n}", False)]
    st.caption(f"{len(chosen)} selected")
    if st.button(
        "Add selected",
        type="primary",
        use_container_width=True,
        key="add_selected",
        disabled=not chosen,
    ):
        _append_unique(selected, chosen, city)
        st.rerun()

    # --- Second section: known theatres not currently listed ----------------
    # Auto-populate the master catalogue from other loaded movies before showing
    # the second dropdown.  Uses the per-movie TTL cache so each movie is fetched
    # at most once per 10 minutes; previously cached results return instantly.
    _auto_populate_catalogue(
        service,
        city,
        movie.title if movie is not None else "",
        movie.bms_event_code if movie is not None else None,
        movie.district_content_id if movie is not None else None,
    )
    # Record current-movie venues + favourites + selections (existing behaviour).
    try:
        theatre_catalog.record_theatres(
            city, [*names, *ss.get("theatre_options", []), *selected]
        )
        catalogue = theatre_catalog.known_theatres(city)
    except Exception:  # noqa: BLE001 - the catalogue is a convenience only
        catalogue = []
    not_listed = _not_listed(catalogue, available, selected, city)

    # Count movies still pending auto-discovery for the compact status line.
    ss_proc = ss.get(f"_cat_proc_{city}", set())
    current_key = (
        movie.bms_event_code if movie is not None else None,
        movie.district_content_id if movie is not None else None,
    )
    total_resolvable = 0
    for c in ss.get("movie_cards", []):
        try:
            m = c.to_selected_movie()
            if (
                m.is_resolvable()
                and (m.bms_event_code, m.district_content_id) != current_key
            ):
                total_resolvable += 1
        except Exception:  # noqa: BLE001 S110
            pass
    movies_pending = max(0, total_resolvable - len(ss_proc))

    _not_listed_section(not_listed, city, selected, sig, discovery_ok, movies_pending)

    st.divider()
    with st.expander("Can't find your theatre? Add manually"):
        st.caption(
            "Type a theatre name exactly as the provider lists it. A manually "
            "entered name is unverified until a matching show appears."
        )
        typed = st.text_input("Add a theatre not listed", key="theatre_typed")
        save_perm = st.checkbox(
            "Also save as a permanent favourite for this city",
            key="theatre_save_perm",
        )
        if st.button("Add typed theatre", use_container_width=True, key="add_typed"):
            name = (typed or "").strip()
            if name and _canon(name, city) not in {_canon(n, city) for n in selected}:
                selected.append(name)
                if save_perm and name not in ss.theatre_options:
                    ss.theatre_options.append(name)
                st.rerun()
