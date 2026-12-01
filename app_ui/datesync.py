"""Keep the date picker in step with the selected movie and city.

When the selected movie (or the city) changes, we compute a sensible default
date and write it into ``st.session_state['pref_date']`` **before** the date
widget is created that run, which is the Streamlit-safe way to control a widget
programmatically (no "state set after widget" error).

A manual date change does not change the movie/city, so the recompute is
skipped and the user's choice is preserved across ordinary reruns.
"""

from __future__ import annotations

from datetime import date

import streamlit as st

from seatfinder import dates as dates_mod
from seatfinder import search
from seatfinder.preferences import SelectedMovie
from seatfinder.service import SeatService

from . import state


@st.cache_data(ttl=600, show_spinner=False)
def _fetch_show_dates(
    _service: SeatService,
    city: str,
    bms_code: str | None,
    bms_slug: str | None,
    district_id: str | None,
    district_slug: str | None,
    release_date: str | None,
) -> list[str]:
    """Cached verified show dates for one movie in a city (one network call).

    ``_service`` is prefixed with an underscore so Streamlit does not try to
    hash it; the cache key is the city + provider identifiers.
    """
    selected = SelectedMovie(
        title="",
        bms_event_code=bms_code,
        bms_slug=bms_slug,
        district_content_id=district_id,
        district_slug=district_slug,
    )
    show_dates, _warnings = search.show_dates_for(
        _service, city, selected, release_date
    )
    return show_dates


def sync(service: SeatService) -> None:
    """Refresh the suggested date if the movie or city changed since last run."""
    ss = st.session_state
    card = state.selected_movie_card()
    city = ss.get("city")
    context = (city, card.key if card else None)
    if ss.get("date_context") == context:
        return  # unchanged: keep the current date (including a manual override)

    today = dates_mod.today_ist()
    show_dates: list[str] = []
    if card is not None and card.to_selected_movie().is_resolvable():
        try:
            with st.spinner("Checking show dates..."):
                show_dates = _fetch_show_dates(
                    service,
                    city,
                    card.bms_event_code,
                    card.bms_slug,
                    card.district_content_id,
                    card.district_slug,
                    card.release_date,
                )
        except Exception:  # noqa: BLE001 - provider failure must not crash the UI
            show_dates = []

    release = card.release_date if card else None
    suggestion = dates_mod.suggest_date(today, release, show_dates)
    try:
        ss["pref_date"] = date.fromisoformat(suggestion.date)
    except ValueError:
        ss["pref_date"] = date.fromisoformat(today)
    ss["date_reason"] = suggestion.reason
    ss["date_message"] = suggestion.message
    ss["date_context"] = context
    # The movie or city changed, so any previous search result is now outdated.
    ss["result"] = None
    ss["result_signature"] = None
