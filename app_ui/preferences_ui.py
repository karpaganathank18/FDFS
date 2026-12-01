"""The unified two-column preferences panel (Figma Section - PreferencesPanel).

Left column: preferred theatres (rendered by ``theatres.render_column``).
Right column: show date, language chips, a 2x2 timing-card grid and the
adjacent-seat stepper. Advanced preferences (unknown languages, custom time
window) are a separate collapsed accordion below the panel.

The visible timing presets use the Figma ranges (Afternoon 12-4, Evening 4-8,
Night 8-12). These are mapped here onto the backend's ``TimeWindow`` model
without changing the filtering engine. Early-morning and fully custom windows
remain available through the custom-time control in Advanced preferences.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, time

import streamlit as st

from seatfinder.preferences import SUPPORTED_LANGUAGES, TimeWindow

from . import theatres

DEFAULT_DATE = date(2026, 12, 17)

# Figma timing presets -> (label, start_minute, end_minute, icon).
FIGMA_TIMINGS = {
    "morning": ("Morning", 360, 720, "sunrise"),
    "afternoon": ("Afternoon", 720, 960, "sun"),
    "evening": ("Evening", 960, 1200, "sunset"),
    "night": ("Night", 1200, 1440, "moon"),
}


@dataclass(slots=True)
class ShowPreferences:
    date: date
    languages: list[str]
    timing_keys: list[str]
    include_unknown: bool
    custom_window: TimeWindow | None
    min_seats: int

    def time_windows(self) -> list[TimeWindow]:
        windows = [
            TimeWindow(FIGMA_TIMINGS[k][1], FIGMA_TIMINGS[k][2], FIGMA_TIMINGS[k][0])
            for k in self.timing_keys
            if k in FIGMA_TIMINGS
        ]
        if self.custom_window is not None:
            windows.append(self.custom_window)
        return windows


def render(service, movie, date_str: str) -> ShowPreferences:
    ss = st.session_state
    with st.container(border=True):
        left, right = st.columns(2, gap="large")
        with left:
            theatres.render_column(service, movie, date_str)
        with right:
            _show_date()
            _languages()
            _timings()
            _seats()

    include_unknown, custom_window = _advanced()

    return ShowPreferences(
        date=ss.get("pref_date") or DEFAULT_DATE,
        languages=list(ss.get("pref_languages", [])),
        timing_keys=list(ss.get("pref_timings", [])),
        include_unknown=include_unknown,
        custom_window=custom_window,
        min_seats=int(ss.get("pref_seats", 2)),
    )


def _show_date() -> None:
    st.markdown("<div class='sf-label'>Show date</div>", unsafe_allow_html=True)
    st.date_input(
        "Show date",
        label_visibility="collapsed",
        format="DD/MM/YYYY",
        key="pref_date",
    )
    message = st.session_state.get("date_message")
    if message:
        st.caption(message)


def _languages() -> None:
    ss = st.session_state
    st.markdown(
        "<div class='sf-label' style='margin-top:14px'>Preferred languages</div>",
        unsafe_allow_html=True,
    )
    selected = set(ss.get("pref_languages", []))
    cols = st.columns(len(SUPPORTED_LANGUAGES))
    for col, lang in zip(cols, SUPPORTED_LANGUAGES):
        is_on = lang in selected
        if col.button(
            lang,
            key=f"chip_{lang}",
            type="primary" if is_on else "secondary",
            use_container_width=True,
        ):
            if is_on:
                selected.discard(lang)
            else:
                selected.add(lang)
            ss.pref_languages = [x for x in SUPPORTED_LANGUAGES if x in selected]
            st.rerun()


def _timings() -> None:
    ss = st.session_state
    head = st.columns([3, 2], vertical_alignment="center")
    head[0].markdown(
        "<div class='sf-label' style='margin-top:14px'>Preferred timings</div>",
        unsafe_allow_html=True,
    )
    chosen = set(ss.get("pref_timings", []))
    keys = list(FIGMA_TIMINGS.keys())
    for row in (keys[:2], keys[2:]):
        cols = st.columns(2, gap="small")
        for col, key in zip(cols, row):
            label = FIGMA_TIMINGS[key][0]
            is_on = key in chosen
            if col.button(
                label,
                key=f"tcard_{key}",
                type="primary" if is_on else "secondary",
                use_container_width=True,
            ):
                if is_on:
                    chosen.discard(key)
                else:
                    chosen.add(key)
                ss.pref_timings = [k for k in keys if k in chosen]
                st.rerun()


def _seats() -> None:
    ss = st.session_state
    st.markdown(
        "<div style='margin-top:16px' class='sf-label'>Adjacent seats</div>"
        "<div class='sf-desc' style='margin-top:-6px;margin-bottom:8px'>"
        "Seats together in the same row.</div>",
        unsafe_allow_html=True,
    )
    c_minus, c_count, c_plus, _sp = st.columns([1, 1, 1, 4])
    if c_minus.button("−", key="seat_minus"):
        ss.pref_seats = max(1, int(ss.get("pref_seats", 2)) - 1)
        st.rerun()
    c_count.markdown(
        f"<div class='sf-seatcount' style='padding-top:6px'>{int(ss.get('pref_seats', 2))}</div>",
        unsafe_allow_html=True,
    )
    if c_plus.button("+", key="seat_plus"):
        ss.pref_seats = min(10, int(ss.get("pref_seats", 2)) + 1)
        st.rerun()


def _advanced() -> tuple[bool, TimeWindow | None]:
    with st.expander("Advanced preferences"):
        include_unknown = st.checkbox(
            "Include unknown languages (results labelled 'language unverified')",
            value=st.session_state.get("pref_include_unknown", False),
            key="pref_include_unknown",
        )
        use_custom = st.checkbox("Add a custom time window", value=False)
        custom_window: TimeWindow | None = None
        if use_custom:
            c1, c2 = st.columns(2)
            start_t = c1.time_input("Custom start", value=time(0, 0))
            end_t = c2.time_input("Custom end", value=time(6, 0))
            custom_window = _window_from_inputs(start_t, end_t)
        st.caption(
            "Custom windows and early-morning shows are supported here "
            "without changing the main timing presets."
        )
    return include_unknown, custom_window


def _window_from_inputs(start_t: time, end_t: time) -> TimeWindow:
    start = start_t.hour * 60 + start_t.minute
    end = end_t.hour * 60 + end_t.minute
    if end == 0:
        end = 1440
    return TimeWindow(
        start_minute=start,
        end_minute=end,
        label=f"Custom {start_t.strftime('%H:%M')}-{end_t.strftime('%H:%M')}",
    )
