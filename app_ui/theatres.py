"""Preferred-theatre priority list with per-row reorder controls."""

from __future__ import annotations

import html

import streamlit as st

from seatfinder import search
from seatfinder.catalog import normalize
from seatfinder.errors import SeatfinderError
from seatfinder.preferences import SelectedMovie
from seatfinder.service import SeatService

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


@st.cache_data(ttl=600, show_spinner=False)
def _discover_cached(
    _service: SeatService,
    city: str,
    bms: str | None,
    bms_slug: str | None,
    district: str | None,
    district_slug: str | None,
    date: str,
) -> list[str]:
    """Cached venue discovery for one (city, movie, date). ``_service`` is not
    hashed; the cache key is the city + provider IDs + date, so a different
    movie or date is a different cache entry (never cross-contaminated)."""
    selected = SelectedMovie(
        title="",
        bms_event_code=bms,
        bms_slug=bms_slug,
        district_content_id=district,
        district_slug=district_slug,
    )
    names, _warnings = search.discover_venues(_service, city, selected, date)
    return names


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

    if movie is None or not movie.is_resolvable():
        st.caption("Pick a movie with a provider identifier to discover theatres.")
    else:
        try:
            with st.spinner("Finding theatres..."):
                names = _discover_cached(
                    service,
                    city,
                    movie.bms_event_code,
                    movie.bms_slug,
                    movie.district_content_id,
                    movie.district_slug,
                    date_str,
                )
            ss.discovered = {"sig": sig, "names": names}
            st.caption(
                f"{len(names)} theatre(s) discovered for this movie on {date_str}."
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
        selected_keys = {_canon(n, city) for n in selected}
        for name in chosen:
            if _canon(name, city) not in selected_keys:
                selected.append(name)
                selected_keys.add(_canon(name, city))
        st.rerun()

    st.divider()
    typed = st.text_input("Add a theatre not listed", key="theatre_typed")
    save_perm = st.checkbox(
        "Also save as a permanent favourite for this city", key="theatre_save_perm"
    )
    if st.button("Add typed theatre", use_container_width=True, key="add_typed"):
        name = (typed or "").strip()
        if name and _canon(name, city) not in {_canon(n, city) for n in selected}:
            selected.append(name)
            if save_perm and name not in ss.theatre_options:
                ss.theatre_options.append(name)
            st.rerun()
