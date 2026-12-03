"""Activity page: the real, stored history of what the monitor has done.

Everything shown here is read straight from the ``events`` table the worker and
UI write to. Nothing is mocked or fabricated: an empty database shows an empty
page. Events are grouped by day and shown newest-first; timestamps are IST.
"""

from __future__ import annotations

import html

import streamlit as st

from seatfinder import alerts as alerts_mod
from seatfinder import storage as storage_mod
from seatfinder.storage import AlertStore

from . import components
from .icons import icon

# Filter label -> stored category (None means "everything").
_FILTERS = {
    "All activity": None,
    "Matches": storage_mod.CAT_MATCH,
    "Notifications": storage_mod.CAT_NOTIFICATION,
    "Errors": storage_mod.CAT_ERROR,
}

# Event type -> icon glyph. Falls back to a category-based glyph.
_EVENT_ICON = {
    storage_mod.EVENT_MATCH_FOUND: "check-circle",
    storage_mod.EVENT_NOTIFICATION_ACCEPTED: "bell",
    storage_mod.EVENT_NOTIFICATION_FAILED: "bell",
    storage_mod.EVENT_PROVIDER_UNAVAILABLE: "info",
    storage_mod.EVENT_AVAILABILITY_CHECKED: "search",
    storage_mod.EVENT_BOOKINGS_NOT_LISTED: "calendar",
    storage_mod.EVENT_ALERT_CREATED: "plus",
    storage_mod.EVENT_ALERT_EDITED: "edit",
    storage_mod.EVENT_ALERT_PAUSED: "minus",
    storage_mod.EVENT_ALERT_RESUMED: "check",
    storage_mod.EVENT_ALERT_DELETED: "x",
    storage_mod.EVENT_ALERT_EXPIRED: "calendar",
    storage_mod.EVENT_WORKER_STARTED: "zap",
    storage_mod.EVENT_WORKER_STOPPED: "zap",
    storage_mod.EVENT_MONITORING_STARTED: "bell",
    storage_mod.EVENT_CHECK_REQUESTED: "refresh",
}
_CATEGORY_ICON = {
    storage_mod.CAT_MATCH: "check-circle",
    storage_mod.CAT_NOTIFICATION: "bell",
    storage_mod.CAT_ERROR: "info",
    storage_mod.CAT_ACTIVITY: "film",
}

_HISTORY_LIMIT = 300


def _moment(iso: str):
    return alerts_mod.parse_iso(iso)


def _time(iso: str) -> str:
    moment = _moment(iso)
    return moment.strftime("%H:%M:%S") if moment else iso


def _day_label(iso: str) -> str:
    moment = _moment(iso)
    if moment is None:
        return "Earlier"
    today = alerts_mod.now_ist().date()
    day = moment.date()
    delta = (today - day).days
    if delta == 0:
        return "Today"
    if delta == 1:
        return "Yesterday"
    return moment.strftime("%d %B %Y")


def render(store: AlertStore) -> None:
    st.markdown(
        "<div class='sf-page-head'><div class='sf-h1'>Activity</div>"
        "<div class='sf-sub'>View your monitoring history and ticket "
        "notifications. Times are IST.</div></div>",
        unsafe_allow_html=True,
    )

    choice = st.segmented_control(
        "Filter",
        list(_FILTERS.keys()),
        default="All activity",
        key="activity_filter",
        label_visibility="collapsed",
    )
    category = _FILTERS.get(choice or "All activity")

    events = store.list_events(category=category, limit=_HISTORY_LIMIT)
    if not events:
        components.empty_state(
            "film",
            "No activity yet",
            "Your monitoring checks and notifications will appear here.",
        )
        return

    current_day: str | None = None
    for event in events:
        day = _day_label(event.get("created_at", ""))
        if day != current_day:
            current_day = day
            st.markdown(
                f"<div class='sf-day'>{html.escape(day)}</div>",
                unsafe_allow_html=True,
            )
        _event_row(event)

    st.caption(
        "Showing the most recent events (newest first). Older history is pruned "
        "automatically to keep the database small."
    )


def _event_row(event: dict) -> None:
    category = event.get("category", "activity")
    event_type = event.get("type", "")
    message = event.get("message", "")
    when = _time(event.get("created_at", ""))
    glyph = _EVENT_ICON.get(event_type) or _CATEGORY_ICON.get(category, "film")
    st.markdown(
        f"<div class='sf-evt'><span class='dot {html.escape(category)}'></span>"
        f"<span class='when'>{html.escape(when)}</span>"
        f"<span class='msg'>{icon(glyph, 13)} {html.escape(message)}</span></div>",
        unsafe_allow_html=True,
    )
    detail = event.get("detail")
    if detail:
        with st.expander("Diagnostics"):
            st.json(detail)
