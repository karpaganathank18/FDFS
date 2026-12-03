"""Header brand + the BookMyShow-style city selection modal."""

from __future__ import annotations

import streamlit as st

from seatfinder.catalog import Catalog, normalize

from . import state
from .assets import POPULAR_CITIES, landmark_data_uri
from .icons import icon

_GRID_COLUMNS = 5


def _go(page: str) -> None:
    """Switch the active page and rerun."""
    st.session_state.page = page
    st.rerun()


def _nav_button(label: str, key: str, target: str, current: str) -> None:
    active = current == target
    if st.button(
        label,
        key=key,
        type="primary" if active else "secondary",
        use_container_width=True,
    ):
        _go(target)


def render_header(catalog: Catalog, page: str = "explore") -> None:
    """Top navigation bar: brand + working nav links (left), city + actions.

    Explore, My Alerts and Activity are real buttons that switch pages; the
    active one is highlighted. The bell and settings icons open the alerts page
    (where notification settings and the worker status live). The city control
    opens the existing selection dialog.
    """
    left, right = st.columns([7, 3.4], vertical_alignment="center")
    with left:
        brand, c_exp, c_alerts, c_act = st.columns(
            [2.4, 1, 1.25, 1.1], vertical_alignment="center"
        )
        with brand:
            st.markdown(
                f"<div class='sf-brand'><span class='mark'>{icon('seat', 18)}</span>"
                "FDFS</div>",
                unsafe_allow_html=True,
            )
        with c_exp:
            _nav_button("Explore", "nav_explore", "explore", page)
        with c_alerts:
            _nav_button("My Alerts", "nav_alerts", "alerts", page)
        with c_act:
            _nav_button("Activity", "nav_activity", "activity", page)
    with right:
        c_city, c_bell, c_set = st.columns([3, 1, 1], vertical_alignment="center")
        with c_city:
            city = st.session_state.get("city", state.DEFAULT_CITY)
            if st.button(f"{city}  ⌄", key="nav_city", use_container_width=True):
                _city_dialog(catalog)
        with c_bell:
            if st.button(" ", key="nav_bell", help="Alerts & notifications"):
                _go("alerts")
        with c_set:
            if st.button(" ", key="nav_settings", help="Notification settings"):
                _go("alerts")
    st.markdown(
        "<div style='border-bottom:1px solid var(--border);margin:8px -24px 0'></div>",
        unsafe_allow_html=True,
    )


@st.dialog("Select your city", width="large")
def _city_dialog(catalog: Catalog) -> None:
    query = st.text_input(
        "Search for your city",
        key="city_search",
        placeholder="Type a city name...",
    )
    normalized_query = normalize(query)
    current = st.session_state.get("city")

    if not normalized_query:
        st.markdown(
            "<div class='sf-icon-label'>Popular cities</div>", unsafe_allow_html=True
        )
        _popular_grid(catalog, current)
        with st.expander("View all cities"):
            _all_cities_grid(
                catalog, current, exclude={c for _l, c, _s in POPULAR_CITIES}
            )
    else:
        matches = [
            city
            for city in catalog.cities
            if normalized_query in normalize(city.name)
            or any(normalized_query in normalize(a) for a in city.aliases)
        ]
        st.markdown(
            f"<div class='sf-icon-label'>{len(matches)} match(es)</div>",
            unsafe_allow_html=True,
        )
        if not matches:
            st.caption("No supported city matches that search.")
        _city_button_grid(
            [(c.name, c.name) for c in matches], current, catalog, key_prefix="match"
        )


def _popular_grid(catalog: Catalog, current: str | None) -> None:
    rows = [
        POPULAR_CITIES[i : i + _GRID_COLUMNS]
        for i in range(0, len(POPULAR_CITIES), _GRID_COLUMNS)
    ]
    for row in rows:
        cols = st.columns(_GRID_COLUMNS)
        for col, (label, catalog_name, _stem) in zip(cols, row):
            with col:
                selected = current == catalog_name
                color = "#fafafa" if selected else "#a1a1aa"
                uri = landmark_data_uri(catalog_name, color)
                st.markdown(
                    f"<div style='text-align:center;height:52px'>"
                    f"<img src='{uri}' width='46' height='46' alt='{label}'/></div>",
                    unsafe_allow_html=True,
                )
                if st.button(
                    label,
                    key=f"pop_{catalog_name}",
                    use_container_width=True,
                    type="primary" if selected else "secondary",
                ):
                    state.set_city(catalog_name, catalog)
                    st.rerun()


def _all_cities_grid(catalog: Catalog, current: str | None, exclude: set[str]) -> None:
    names = [c.name for c in catalog.cities if c.name not in exclude]
    _city_button_grid([(n, n) for n in names], current, catalog, key_prefix="all")


def _city_button_grid(
    items: list[tuple[str, str]],
    current: str | None,
    catalog: Catalog,
    *,
    key_prefix: str,
) -> None:
    for i in range(0, len(items), _GRID_COLUMNS):
        row = items[i : i + _GRID_COLUMNS]
        cols = st.columns(_GRID_COLUMNS)
        for col, (label, catalog_name) in zip(cols, row):
            with col:
                selected = current == catalog_name
                if st.button(
                    label,
                    key=f"{key_prefix}_{catalog_name}",
                    use_container_width=True,
                    type="primary" if selected else "secondary",
                ):
                    state.set_city(catalog_name, catalog)
                    st.rerun()
