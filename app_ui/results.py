"""Search results: header, summary bar, best-match card, alternatives, activity.

Every visible value is bound to the real ``search.SearchResult`` from the
backend. The best-match card, seat strip and alternative rows are rendered as
styled HTML to match the Figma layout; interactive controls (Edit preferences)
use native Streamlit buttons.
"""

from __future__ import annotations

import html
from datetime import datetime

import streamlit as st

from seatfinder import search

from .icons import icon

_STATUS_LABEL = {
    search.MATCH: ("Seats confirmed", "open"),
    search.LISTED_NO_BLOCK: ("No matching adjacent block", "upcoming"),
    search.LISTED_NOT_ELIGIBLE: ("Listed, filtered out", "unknown"),
    search.NOT_LISTED: ("Not listed", "unknown"),
    search.SEAT_UNKNOWN: ("Availability unknown", "upcoming"),
    search.NOT_CHECKED: ("Not checked", "unknown"),
}


def _platform(name: str) -> str:
    return {"bms": "BookMyShow", "district": "District"}.get(name, name)


def _fmt_time(starts_at: str) -> str:
    try:
        dt = datetime.fromisoformat(starts_at)
        return dt.strftime("%I:%M %p").lstrip("0")
    except (ValueError, TypeError):
        return starts_at[11:16]


def _fmt_date(starts_at: str) -> str:
    try:
        return datetime.fromisoformat(starts_at).strftime("%d %b %Y")
    except (ValueError, TypeError):
        return starts_at[:10]


def render(
    result: search.SearchResult,
    *,
    poster_url: str,
    requested_seats: int,
    stale: bool,
    summary: dict,
) -> None:
    _header(result)
    _summary_bar(summary, poster_url)
    if stale:
        st.markdown(
            "<div class='sf-notice' style='color:#eab308'>"
            "These results are from a previous search; edit then "
            "'Search again with updated preferences'.</div>",
            unsafe_allow_html=True,
        )
    if result.error:
        st.error(f"Could not complete the search: {result.error}")

    if result.recommended is not None:
        _uncertainty(result)
        _best_match(result, poster_url, requested_seats)
        _alternatives(result)
    else:
        _no_recommendation(result)

    _activity(result)


def _header(result: search.SearchResult) -> None:
    checked = _fmt_time(result.checked_at) if result.checked_at else "just now"
    st.markdown(
        "<div class='sf-res-head'><div class='sf-h2'>Search results</div>"
        f"<div class='sf-muted' style='font-size:12px'><span class='sf-dot'></span>"
        f"Last checked · {html.escape(checked)}</div></div>",
        unsafe_allow_html=True,
    )


def _summary_bar(summary: dict, poster_url: str) -> None:
    cols = st.columns([8, 1.6], vertical_alignment="center")
    with cols[0]:
        langs = ", ".join(summary.get("languages") or []) or "Any"
        timings = ", ".join(summary.get("timings") or []) or "Any"
        st.markdown(
            f"<div class='sf-summary'><img src='{html.escape(poster_url)}'/>"
            f"<b>{html.escape(summary.get('movie', ''))}</b> · "
            f"{html.escape(summary.get('date', ''))} · "
            f"{summary.get('theatres', 0)} theatres · {html.escape(langs)} · "
            f"{html.escape(timings)} · {summary.get('seats', 2)} seats</div>",
            unsafe_allow_html=True,
        )
    with cols[1]:
        if st.button("Edit preferences", key="edit_prefs", use_container_width=True):
            st.toast("Edit your preferences above, then Search again.")


def _uncertainty(result: search.SearchResult) -> None:
    names = result.uncertain_before_recommendation
    if names:
        st.markdown(
            "<div class='sf-notice' style='color:#eab308'>Higher-priority "
            f"theatre(s) could not be verified ({html.escape(', '.join(names))}); "
            "the recommendation below is the best confirmed match.</div>",
            unsafe_allow_html=True,
        )


def _best_match(result: search.SearchResult, poster_url: str, requested: int) -> None:
    rec = result.recommended
    show = rec.show
    block = rec.best_blocks[0] if rec.best_blocks else {}
    seats = block.get("seats") or []
    row = block.get("row") or ""
    language_known = bool((show.language or "").strip())
    language = show.language.strip() if language_known else "Unknown"
    lang_cls = "" if language_known else "unknown"
    price = block.get("price")
    price_text = f"₹{price:.0f} each" if isinstance(price, (int, float)) else "—"
    available = rec.seat_summary.get("available") if rec.seat_summary else None
    fmt = show.format or show.screen or "—"
    suggested = " • ".join(f"{row}{s}" for s in seats[:requested]) or "—"

    seat_chips = []
    for i, seat in enumerate(seats):
        cls = "white" if i < requested else "green"
        seat_chips.append(f"<div class='sf-seat {cls}'>{html.escape(str(seat))}</div>")
    seats_row = f"<div class='sf-seatrow'>{''.join(seat_chips)}</div>"
    highlight_note = f"Seats {html.escape(' & '.join(str(s) for s in seats[:requested]))} highlighted"

    provider = _platform(show.platform)
    booking = ""
    if show.booking_url:
        booking = (
            f"<a class='sf-booking' href='{html.escape(show.booking_url)}' "
            f"target='_blank'>Continue to {html.escape(provider)} "
            f"{icon('external-link', 16)}</a>"
        )

    st.markdown(
        f"""
        <div class='sf-card sf-best'>
          <div style='display:flex;align-items:center;justify-content:space-between'>
            <div class='flag'>{icon("check-circle", 16)} Best match found</div>
            <div class='sf-prio-tag'>Priority #{result.recommended_priority} · {html.escape(show.venue_name)}</div>
          </div>
          <div style='display:flex;gap:20px;margin-top:20px'>
            <img class='sf-poster-thumb' src='{html.escape(poster_url)}'/>
            <div style='flex:1'>
              <div class='theatre'>{html.escape(show.venue_name)}</div>
              <div style='display:flex;align-items:center;gap:10px;margin-top:6px;flex-wrap:wrap'>
                <span class='sf-time'>{_fmt_time(show.starts_at)}</span>
                <span class='sf-muted' style='font-size:12px'>{_fmt_date(show.starts_at)}</span>
                <span class='sf-lang-tag {lang_cls}'>{html.escape(language)}</span>
                <span class='sf-muted' style='font-size:12px'>{html.escape(fmt)}</span>
              </div>
              <div style='display:flex;gap:16px;margin-top:16px'>
                {_metric("Available", f"{len(seats)} together", green=True)}
                {_metric("Suggested", suggested)}
                {_metric("Price", price_text)}
                {_metric("Provider", provider)}
              </div>
            </div>
          </div>
          <div style='margin-top:20px'>
            <div style='display:flex;justify-content:space-between;margin-bottom:8px'>
              <span class='sf-metric-v' style='color:var(--text-3)'>Suggested seats • Row {html.escape(row)}</span>
              <span class='sf-muted' style='font-size:11px'>{highlight_note}</span>
            </div>
            {seats_row}
          </div>
          <div style='margin-top:20px'>
            {booking}
            <div class='sf-disclaimer'>Availability may change. Seats are not reserved.</div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    if available is not None and available != len(seats):
        st.caption(f"Snapshot: {available} seats free overall at this show.")


def _metric(label: str, value: str, *, green: bool = False) -> str:
    cls = "sf-metric-v green" if green else "sf-metric-v"
    return (
        f"<div style='flex:1'><div class='sf-metric-l'>{html.escape(label)}</div>"
        f"<div class='{cls}'>{html.escape(value)}</div></div>"
    )


def _alternatives(result: search.SearchResult) -> None:
    if not result.alternatives:
        return
    for theatre in result.alternatives:
        match = next((c for c in theatre.checks if c.block_found), None)
        if match is None:
            continue
        show = match.show
        block = match.best_blocks[0] if match.best_blocks else {}
        seats = block.get("seats") or []
        language_known = bool((show.language or "").strip())
        lang = show.language.strip() if language_known else "language unverified"
        view = ""
        if show.booking_url:
            view = (
                f"<a class='sf-viewshow' href='{html.escape(show.booking_url)}' "
                f"target='_blank'>View show {icon('external-link', 14)}</a>"
            )
        st.markdown(
            f"<div class='sf-alt'><div class='info'><span class='sf-dot'></span>"
            f"<b>{html.escape(show.venue_name)}</b> #{theatre.priority} · "
            f"{_fmt_time(show.starts_at)} · {html.escape(lang)} · "
            f"{html.escape(show.format or show.screen or '—')} · "
            f"{len(seats)} together · {_platform(show.platform)}</div>{view}</div>",
            unsafe_allow_html=True,
        )


def _no_recommendation(result: search.SearchResult) -> None:
    listed = [t for t in result.theatres if t.listed_for_date]
    if not listed:
        st.warning(
            "None of your preferred theatres have shows listed for this movie on "
            "this date. Try another date or add theatres."
        )
    elif any(t.status == search.SEAT_UNKNOWN for t in result.theatres):
        st.warning(
            "No confirmed adjacent-seat block was found. Some seat layouts could "
            "not be read, so availability there is unknown — see search activity."
        )
    else:
        st.info(
            "Your theatres have shows, but none currently has a block of adjacent "
            "seats for the selected languages and time windows."
        )


def _activity(result: search.SearchResult) -> None:
    counts = {"matched": 0, "filtered": 0, "unavailable": 0, "unknown": 0}
    for t in result.theatres:
        if t.status == search.MATCH:
            counts["matched"] += 1
        elif t.status == search.LISTED_NOT_ELIGIBLE:
            counts["filtered"] += 1
        elif t.status == search.NOT_LISTED:
            counts["unavailable"] += 1
        elif t.status == search.SEAT_UNKNOWN:
            counts["unknown"] += 1
    header = (
        f"Theatre search activity · {counts['matched']} matched · "
        f"{counts['filtered']} filtered · {counts['unavailable']} unavailable · "
        f"{counts['unknown']} unknown"
    )
    with st.expander(header):
        st.caption(
            f"City: {result.city_name} · Movie: {result.movie_title} · "
            f"Date: {result.date} · Checked at: {result.checked_at}"
        )
        for theatre in result.theatres:
            label, cls = _STATUS_LABEL.get(theatre.status, (theatre.status, "unknown"))
            st.markdown(
                f"**Priority {theatre.priority}: {html.escape(theatre.name)}** "
                f"<span class='sf-pill mv-tag {cls}'>{label}</span>",
                unsafe_allow_html=True,
            )
            st.caption(theatre.reason)
            for check in theatre.checks:
                when = _fmt_time(check.show.starts_at)
                lang = check.show.language.strip() or "Unknown"
                if check.seat_error:
                    detail = f"could not read seats ({check.seat_error.get('code', 'error')})"
                elif check.block_found:
                    block = check.best_blocks[0] if check.best_blocks else {}
                    detail = (
                        f"match — row {block.get('row', '?')} seats "
                        f"{', '.join(block.get('seats', []))}"
                    )
                else:
                    avail = (
                        check.seat_summary.get("available")
                        if check.seat_summary
                        else "?"
                    )
                    detail = f"no adjacent block ({avail} seats free overall)"
                st.markdown(
                    f"<div class='sf-muted' style='margin-left:1rem;font-size:12px'>"
                    f"• {when} · {_platform(check.show.platform)} · {lang} · {detail}"
                    "</div>",
                    unsafe_allow_html=True,
                )
            for excluded in theatre.excluded[:5]:
                sh = excluded.show
                st.markdown(
                    f"<div class='sf-muted' style='margin-left:1rem;font-size:12px;"
                    f"opacity:.8'>✗ {_fmt_time(sh.starts_at)} · "
                    f"{_platform(sh.platform)} — excluded: "
                    f"{html.escape('; '.join(excluded.reasons))}</div>",
                    unsafe_allow_html=True,
                )
