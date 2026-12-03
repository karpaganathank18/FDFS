"""Small, reusable presentational helpers shared across the FDFS pages.

These are pure view helpers: each returns an HTML string (rendered by the caller
with ``st.markdown(..., unsafe_allow_html=True)``) or renders a simple block.
They keep the dark, minimal Figma-derived look consistent across My Alerts,
Activity and Notification settings without repeating markup.

Nothing here touches the backend; callers pass already-computed, escaped-safe
values. Dynamic text is HTML-escaped at the call sites that interpolate it.
"""

from __future__ import annotations

import html

import streamlit as st

from .icons import icon

# Semantic kind -> (dot colour class, pill class). Kept in sync with styles.py.
_KIND_CLASS = {
    "green": "match",
    "active": "match",
    "match": "match",
    "amber": "checking",
    "paused": "paused",
    "checking": "checking",
    "red": "error",
    "error": "error",
    "grey": "expired",
    "expired": "expired",
    "neutral": "",
}


def status_pill(label: str, kind: str = "neutral") -> str:
    """A compact status pill (text + colour). Text carries the meaning, not
    colour alone, for accessibility."""
    cls = _KIND_CLASS.get(kind, "")
    return f"<span class='sf-astatus {cls}'>{html.escape(label)}</span>"


def dot(kind: str = "neutral") -> str:
    """A small coloured status dot (paired with a text label by the caller)."""
    cls = _KIND_CLASS.get(kind, "")
    return f"<span class='sf-sdot {cls}'></span>"


def empty_state(icon_name: str, title: str, body: str) -> None:
    """A centred, branded empty state (no fake data, just guidance)."""
    st.markdown(
        f"<div class='sf-empty'><div class='sf-empty-ic'>{icon(icon_name, 22)}</div>"
        f"<div class='sf-empty-t'>{html.escape(title)}</div>"
        f"<div class='sf-empty-b'>{html.escape(body)}</div></div>",
        unsafe_allow_html=True,
    )


def notice(text: str, kind: str = "neutral") -> None:
    """A compact inline notice (replaces oversized Streamlit banners).

    ``text`` is shown verbatim and HTML-escaped; colour reinforces the text but
    never replaces it.
    """
    cls = _KIND_CLASS.get(kind, "")
    st.markdown(
        f"<div class='sf-inline-notice {cls}'>{html.escape(text)}</div>",
        unsafe_allow_html=True,
    )
