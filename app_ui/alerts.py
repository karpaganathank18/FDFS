"""My Alerts page: create, list, edit, pause/resume, delete and inspect alerts.

This is pure presentation. Every value comes from the ``AlertStore`` (the
SQLite database the worker also uses) and every action calls a storage method;
no monitoring happens here. "Check now" only brings an alert's next check
forward so the already-running worker picks it up — the UI never starts its own
monitoring loop.
"""

from __future__ import annotations

import html
from datetime import datetime

import streamlit as st

from seatfinder import alerts as alerts_mod
from seatfinder import search
from seatfinder import storage as storage_mod
from seatfinder.notifications import validate_booking_url
from seatfinder.preferences import (
    SUPPORTED_LANGUAGES,
    Preferences,
    SelectedMovie,
    TheatrePreference,
    TimeWindow,
)
from seatfinder.storage import AlertStore

from . import (
    components,
    movies,
    notification_settings,
    state,
    theatre_catalog,
    theatres,
)
from .icons import icon
from .preferences_ui import DEFAULT_DATE, FIGMA_TIMINGS

# Compact outcome labels for the per-theatre "Latest results" rows. The real
# backend status drives this; a provider error is never shown as "no seats".
_OUTCOME_ROW = {
    search.MATCH: ("Matching seats found", "match"),
    search.LISTED_NO_BLOCK: ("No matching adjacent seats", "warn"),
    search.LISTED_NOT_ELIGIBLE: ("Outside selected preferences", "muted"),
    search.NOT_LISTED: ("Bookings not listed", "muted"),
    search.SEAT_UNKNOWN: ("Provider unavailable", "warn"),
    search.NOT_CHECKED: ("Not checked", "muted"),
}

_PLATFORM_LABEL = {"bms": "BookMyShow", "district": "District"}

# Human labels for the two notification modes.
_MODE_LABELS = {
    alerts_mod.NOTIFY_ONCE: "Notify once, then stop",
    alerts_mod.NOTIFY_PRIORITY: "Notify again when a higher-priority theatre opens",
    alerts_mod.NOTIFY_RECURRING: "Notify for each new matching show",
}
_PRESET_LABELS = {label: key for key, (label, _s, _e, _i) in FIGMA_TIMINGS.items()}


# --------------------------------------------------------------------------- #
# Formatting helpers
# --------------------------------------------------------------------------- #


def _fmt_datetime(iso: str | None) -> str:
    moment = alerts_mod.parse_iso(iso)
    if moment is None:
        return "—"
    hour = moment.hour % 12 or 12
    meridiem = "AM" if moment.hour < 12 else "PM"
    return (
        f"{moment.strftime('%d %b')}, {hour}:{moment.strftime('%M:%S')} {meridiem} IST"
    )


def _fmt_date(value: str) -> str:
    try:
        return datetime.strptime(value, "%Y-%m-%d").strftime("%d %b %Y")
    except ValueError:
        return value


def _interval_label(seconds: int) -> str:
    for label, value in alerts_mod.INTERVAL_CHOICES:
        if value == seconds:
            return label
    minutes = max(1, seconds // 60)
    return f"Every {minutes} minutes"


def _status_class(label: str) -> str:
    lowered = label.lower()
    if "match" in lowered:
        return "match"
    if "paused" in lowered:
        return "paused"
    if "expired" in lowered:
        return "expired"
    if "fail" in lowered or "unavailable" in lowered:
        return "error"
    if "checking" in lowered or "queued" in lowered:
        return "checking"
    return ""


def _poster(alert: alerts_mod.Alert) -> str:
    """Resolve an alert's poster with the SAME logic Explore uses.

    Priority matches ``movies._poster_url``: provider metadata, then TMDB (only
    if a key is set), then the local poster manifest, then a branded SVG
    placeholder. The provider URL is recovered from a matching movie card that
    is currently loaded on Explore (same identity), so an alert shows the exact
    poster Explore shows. When nothing resolves, a clean placeholder is used —
    never a broken image.
    """
    movie = alert.preferences.get("movie") or {}
    year = (movie.get("release_date") or "")[:4] or None
    provider_url = _session_poster(alert, movie)
    return movies._poster_url(alert.movie_title, provider_url, year)


def _session_poster(alert: alerts_mod.Alert, movie: dict) -> str | None:
    """A provider poster for this movie from the currently loaded catalogue."""
    district_id = movie.get("district_content_id")
    bms_code = movie.get("bms_event_code")
    wanted = (alert.movie_title or "").strip().casefold()
    for card in st.session_state.get("movie_cards") or []:
        poster = getattr(card, "poster", None)
        if not poster:
            continue
        if district_id and getattr(card, "district_content_id", None) == district_id:
            return poster
        if bms_code and getattr(card, "bms_event_code", None) == bms_code:
            return poster
        if (card.title or "").strip().casefold() == wanted:
            return poster
    return None


# --------------------------------------------------------------------------- #
# Collecting the current Explore selections into a snapshot
# --------------------------------------------------------------------------- #


def collect_current_preferences() -> tuple[Preferences, list[str]] | None:
    """Build a ``Preferences`` from whatever is selected on the Explore page.

    Returns ``(preferences, manual_theatres)`` or ``None`` if there is no
    resolvable movie selected yet. ``manual_theatres`` are the preferred
    theatres that were typed in rather than discovered, so they can be shown and
    are always kept for monitoring.
    """
    ss = st.session_state
    card = state.selected_movie_card()
    if card is None:
        return None
    movie = card.to_selected_movie()

    show_prefs = ss.get("_show_prefs")
    if show_prefs is not None:
        date = show_prefs.date.isoformat()
        languages = list(show_prefs.languages)
        include_unknown = show_prefs.include_unknown
        windows = show_prefs.time_windows()
        min_seats = show_prefs.min_seats
    else:  # a safe fallback if Explore has not rendered this session
        date = (ss.get("pref_date") or DEFAULT_DATE).isoformat()
        languages = list(ss.get("pref_languages", []))
        include_unknown = bool(ss.get("pref_include_unknown"))
        windows = [
            TimeWindow(FIGMA_TIMINGS[k][1], FIGMA_TIMINGS[k][2], FIGMA_TIMINGS[k][0])
            for k in ss.get("pref_timings", [])
            if k in FIGMA_TIMINGS
        ]
        min_seats = int(ss.get("pref_seats", 2))

    city = ss.get("city")
    theatre_names = list(ss.get("selected_theatres", []))
    preferences = Preferences(
        city=city,
        movie=movie,
        date=date,
        theatres=[
            TheatrePreference(name=n, aliases=theatre_catalog.aliases_for(city, n))
            for n in theatre_names
        ],
        languages=languages,
        include_unknown_languages=include_unknown,
        time_windows=windows,
        min_adjacent_seats=min_seats,
    )
    return preferences, _manual_theatres(theatre_names, city)


def _manual_theatres(theatre_names: list[str], city: str | None) -> list[str]:
    discovered = (st.session_state.get("discovered") or {}).get("names") or []
    discovered_keys = {theatres._canon(n, city) for n in discovered}
    return [n for n in theatre_names if theatres._canon(n, city) not in discovered_keys]


# --------------------------------------------------------------------------- #
# Create / edit / delete dialogs
# --------------------------------------------------------------------------- #


@st.dialog("Create alert")
def create_alert_dialog(store: AlertStore) -> None:
    """Snapshot the current Explore preferences into a new saved alert."""
    collected = collect_current_preferences()
    if collected is None:
        st.warning("Pick a movie on the Explore page first.")
        return
    preferences, manual = collected

    if not preferences.movie.is_resolvable():
        st.warning(
            "This movie has no BookMyShow or District identifier yet. Search for "
            "it on Explore and pick it from the results, then create the alert."
        )
        return

    st.markdown(
        "<div class='sf-desc'>This saves a snapshot of your current Explore "
        "choices. It is independent of Explore afterwards — changing movies "
        "there will not touch this alert.</div>",
        unsafe_allow_html=True,
    )
    _preference_summary(preferences, manual)

    name = st.text_input("Alert name", value=preferences.movie.title, key="create_name")
    interval_seconds, notify_mode, expires_at = _schedule_inputs(preferences, "create")

    problems = alerts_mod.validate_new_alert(
        name=name,
        interval_seconds=interval_seconds,
        notify_mode=notify_mode,
        preferences=preferences,
    )
    if problems:
        st.markdown("Fix these first:")
        for problem in problems:
            st.markdown(f"- {problem}")

    if st.button(
        "Create alert",
        type="primary",
        use_container_width=True,
        key="create_submit",
        disabled=bool(problems),
    ):
        alert = alerts_mod.build_alert(
            name=name,
            preferences=preferences,
            interval_seconds=interval_seconds,
            notify_mode=notify_mode,
            manual_theatres=manual,
            expires_at=expires_at,
        )
        store.create_alert(alert)
        store.add_event(
            type=storage_mod.EVENT_ALERT_CREATED,
            message=f"Alert '{alert.name}' created for {alert.movie_title}.",
            alert_id=alert.id,
        )
        store.add_event(
            type=storage_mod.EVENT_MONITORING_STARTED,
            message=f"Monitoring started for '{alert.name}'.",
            alert_id=alert.id,
        )
        st.session_state["_alert_toast"] = f"Alert '{alert.name}' created."
        st.rerun()


@st.dialog("Edit alert")
def edit_alert_dialog(store: AlertStore, alert_id: str) -> None:
    alert = store.get_alert(alert_id)
    if alert is None:
        st.warning("This alert no longer exists.")
        return
    snapshot = alert.preferences
    movie_data = snapshot.get("movie") or {}

    st.caption(
        f"{alert.movie_title} · {alert.city} — movie and city are fixed for an "
        "alert. Create a new alert to watch a different film."
    )
    name = st.text_input("Alert name", value=alert.name, key="edit_name")

    date_value = _safe_date(snapshot.get("date"))
    new_date = st.date_input(
        "Show date", value=date_value, format="DD/MM/YYYY", key="edit_date"
    )

    seats = st.number_input(
        "Adjacent seats",
        min_value=1,
        max_value=10,
        value=int(snapshot.get("min_adjacent_seats", 2)),
        key="edit_seats",
    )

    languages = st.multiselect(
        "Languages",
        SUPPORTED_LANGUAGES,
        default=[
            lang
            for lang in snapshot.get("languages", [])
            if lang in SUPPORTED_LANGUAGES
        ],
        key="edit_langs",
    )
    include_unknown = st.checkbox(
        "Include unknown languages",
        value=bool(snapshot.get("include_unknown_languages")),
        key="edit_unknown",
    )

    present = {w.get("label") for w in snapshot.get("time_windows", [])}
    preset_default = [label for label in _PRESET_LABELS if label in present]
    chosen_presets = st.multiselect(
        "Time windows",
        list(_PRESET_LABELS.keys()),
        default=preset_default,
        key="edit_timings",
    )

    theatre_text = st.text_area(
        "Preferred theatres (one per line, top = highest priority)",
        value="\n".join(t.get("name", "") for t in snapshot.get("theatres", [])),
        key="edit_theatres",
        height=120,
    )

    windows = _windows_from_presets(chosen_presets)
    windows.extend(_preserved_custom_windows(snapshot))
    theatre_lines = [line.strip() for line in theatre_text.splitlines() if line.strip()]

    preferences = Preferences(
        city=alert.city,
        movie=SelectedMovie(
            title=movie_data.get("title", alert.movie_title),
            bms_event_code=movie_data.get("bms_event_code"),
            bms_slug=movie_data.get("bms_slug"),
            district_content_id=movie_data.get("district_content_id"),
            district_slug=movie_data.get("district_slug"),
            language=movie_data.get("language"),
        ),
        date=new_date.isoformat(),
        theatres=[
            TheatrePreference(
                name=n, aliases=theatre_catalog.aliases_for(alert.city, n)
            )
            for n in theatre_lines
        ],
        languages=languages,
        include_unknown_languages=include_unknown,
        time_windows=windows,
        min_adjacent_seats=int(seats),
    )

    interval_seconds, notify_mode, expires_at = _schedule_inputs(
        preferences, "edit", alert=alert
    )

    problems = alerts_mod.validate_new_alert(
        name=name,
        interval_seconds=interval_seconds,
        notify_mode=notify_mode,
        preferences=preferences,
    )
    if problems:
        st.markdown("Fix these first:")
        for problem in problems:
            st.markdown(f"- {problem}")

    if st.button(
        "Save changes",
        type="primary",
        use_container_width=True,
        key="edit_submit",
        disabled=bool(problems),
    ):
        manual = snapshot.get("manual_theatres") or []
        new_snapshot = alerts_mod.snapshot_from_preferences(
            preferences,
            platform=alerts_mod.snapshot_platform(snapshot),
            manual_theatres=manual,
        )
        store.update_preferences(
            alert.id,
            snapshot=new_snapshot,
            name=name,
            interval_seconds=interval_seconds,
            notify_mode=notify_mode,
            expires_at=expires_at,
        )
        store.add_event(
            type=storage_mod.EVENT_ALERT_EDITED,
            message=(
                f"Alert '{name}' edited; previous results invalidated and "
                "notifications reset."
            ),
            alert_id=alert.id,
        )
        st.session_state["_alert_toast"] = f"Alert '{name}' updated."
        st.rerun()


@st.dialog("Delete alert")
def delete_alert_dialog(store: AlertStore, alert_id: str) -> None:
    alert = store.get_alert(alert_id)
    if alert is None:
        st.rerun()
        return
    st.markdown(
        f"Delete **{html.escape(alert.name)}**? This removes the alert and its "
        "check history. This cannot be undone."
    )
    cols = st.columns(2)
    if cols[0].button("Cancel", use_container_width=True, key="del_cancel"):
        st.rerun()
    if cols[1].button(
        "Delete", type="primary", use_container_width=True, key="del_confirm"
    ):
        # Logged without alert_id so the record survives the cascade delete.
        store.add_event(
            type=storage_mod.EVENT_ALERT_DELETED,
            message=f"Alert '{alert.name}' deleted.",
        )
        store.delete_alert(alert.id)
        st.session_state["_alert_toast"] = f"Alert '{alert.name}' deleted."
        st.rerun()


def _schedule_inputs(
    preferences: Preferences, prefix: str, *, alert: alerts_mod.Alert | None = None
) -> tuple[int, str, str | None]:
    """Shared interval / mode / expiry inputs for the create and edit dialogs."""
    labels = [label for label, _ in alerts_mod.INTERVAL_CHOICES]
    default_index = 0
    if alert is not None:
        current = _interval_label(alert.interval_seconds)
        if current in labels:
            default_index = labels.index(current)
    interval_label = st.selectbox(
        "Check every", labels, index=default_index, key=f"{prefix}_interval"
    )
    interval_seconds = {
        label: seconds for label, seconds in alerts_mod.INTERVAL_CHOICES
    }[interval_label]

    mode_options = list(_MODE_LABELS.keys())
    mode_index = 0
    if alert is not None and alert.notify_mode in mode_options:
        mode_index = mode_options.index(alert.notify_mode)
    notify_mode = st.radio(
        "Notifications",
        mode_options,
        index=mode_index,
        format_func=lambda m: _MODE_LABELS[m],
        key=f"{prefix}_mode",
    )

    snapshot = alerts_mod.snapshot_from_preferences(preferences)
    auto = st.checkbox(
        "Expire automatically after the show window",
        value=True,
        key=f"{prefix}_autoexpiry",
    )
    if auto:
        expires_at = alerts_mod.compute_expiry(snapshot)
    else:
        exp_date = st.date_input(
            "Expiry date",
            value=_safe_date(snapshot.get("date")),
            key=f"{prefix}_expdate",
        )
        end = datetime(
            exp_date.year, exp_date.month, exp_date.day, 23, 59, tzinfo=alerts_mod.IST
        )
        expires_at = alerts_mod.to_iso(end)
    return interval_seconds, notify_mode, expires_at


def _preference_summary(preferences: Preferences, manual: list[str]) -> None:
    langs = ", ".join(preferences.languages) or "Any"
    if preferences.include_unknown_languages:
        langs += " (+ unknown)"
    windows = ", ".join(
        w.label or f"{w.start_minute}-{w.end_minute}" for w in preferences.time_windows
    )
    theatres_line = " › ".join(t.name for t in preferences.theatres)
    manual_note = f" · manual: {', '.join(manual)}" if manual else ""
    st.markdown(
        f"<div class='sf-summary' style='display:block'>"
        f"<b>{html.escape(preferences.movie.title)}</b> · "
        f"{html.escape(preferences.city or '')} · {_fmt_date(preferences.date)}<br>"
        f"{html.escape(theatres_line)}{html.escape(manual_note)}<br>"
        f"{html.escape(langs)} · {html.escape(windows)} · "
        f"{preferences.min_adjacent_seats} adjacent seats</div>",
        unsafe_allow_html=True,
    )


def _windows_from_presets(labels: list[str]) -> list[TimeWindow]:
    windows = []
    for label in labels:
        key = _PRESET_LABELS.get(label)
        if key:
            _l, start, end, _icon = FIGMA_TIMINGS[key]
            windows.append(TimeWindow(start, end, label))
    return windows


def _preserved_custom_windows(snapshot: dict) -> list[TimeWindow]:
    """Keep any non-preset (custom) windows that were set on Explore."""
    preset_labels = set(_PRESET_LABELS.keys())
    kept = []
    for w in snapshot.get("time_windows", []):
        label = w.get("label", "")
        if label not in preset_labels:
            kept.append(
                TimeWindow(
                    int(w.get("start_minute", 0)), int(w.get("end_minute", 0)), label
                )
            )
    return kept


def _safe_date(value: str | None):
    try:
        return datetime.strptime(value or "", "%Y-%m-%d").date()
    except ValueError:
        return DEFAULT_DATE


# --------------------------------------------------------------------------- #
# Page
# --------------------------------------------------------------------------- #


def render(service, catalog, store: AlertStore, notifier) -> None:
    toast = st.session_state.pop("_alert_toast", None)
    if toast:
        st.toast(toast)

    head = st.columns([6, 2], vertical_alignment="center")
    with head[0]:
        st.markdown(
            "<div class='sf-page-head'><div class='sf-h1'>My Alerts</div>"
            "<div class='sf-sub'>Track your favourite movies and receive alerts "
            "when tickets become available.</div></div>",
            unsafe_allow_html=True,
        )
    with head[1]:
        if st.button(
            "＋  Create Alert",
            use_container_width=True,
            key="alerts_create",
            type="primary",
        ):
            create_alert_dialog(store)

    all_alerts = store.list_alerts()
    _monitoring_status(store)
    _stats(all_alerts)

    with st.expander("Notification settings"):
        notification_settings.render(store, notifier)

    if not all_alerts:
        components.empty_state(
            "bell",
            "No alerts yet",
            "Create your first movie alert and we'll notify you when matching "
            "tickets are found.",
        )
        if st.button("＋  Create Alert", key="empty_create", type="primary"):
            create_alert_dialog(store)
        return

    worker_online = store.worker_online()
    for alert in all_alerts:
        _alert_card(store, alert, worker_online)


def _monitoring_status(store: AlertStore) -> None:
    """A compact monitoring indicator (never claims active when offline)."""
    if store.worker_online():
        workers = store.list_workers()
        beat = _fmt_datetime(workers[0].get("last_heartbeat")) if workers else "—"
        st.markdown(
            f"<div class='sf-monitor'>{components.dot('green')}"
            "<span class='label'>Monitoring active</span>"
            f"<span class='sub'>· last checked {html.escape(beat)}</span></div>",
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            f"<div class='sf-monitor off'>{components.dot('error')}"
            "<span class='label'>Monitoring offline</span>"
            "<span class='sub'>· automatic checks are not running</span></div>",
            unsafe_allow_html=True,
        )


def _stats(all_alerts: list[alerts_mod.Alert]) -> None:
    active = [a for a in all_alerts if a.status == alerts_mod.STATUS_ACTIVE]
    matches = [a for a in active if a.last_outcome == alerts_mod.OUTCOME_MATCH]
    paused = [a for a in all_alerts if a.status == alerts_mod.STATUS_PAUSED]
    expired = [a for a in all_alerts if a.status == alerts_mod.STATUS_EXPIRED]
    cells = [
        ("Active alerts", len(active)),
        ("Matches found", len(matches)),
        ("Paused", len(paused)),
        ("Expired", len(expired)),
    ]
    html_cells = "".join(
        f"<div class='sf-stat'><div class='v'>{value}</div>"
        f"<div class='l'>{label}</div></div>"
        for label, value in cells
    )
    st.markdown(f"<div class='sf-stats'>{html_cells}</div>", unsafe_allow_html=True)


def _fmt_show_dt(starts_at: str) -> tuple[str, str]:
    """('17 Dec 2026', '9:00 AM') from an ISO show time; ('','') if unparseable."""
    moment = alerts_mod.parse_iso(starts_at)
    if moment is None:
        return "", ""
    hour = moment.hour % 12 or 12
    meridiem = "AM" if moment.hour < 12 else "PM"
    return moment.strftime("%d %b %Y"), f"{hour}:{moment.strftime('%M')} {meridiem}"


def _alert_card(
    store: AlertStore, alert: alerts_mod.Alert, worker_online: bool
) -> None:
    snapshot = alert.preferences
    status_label = alerts_mod.display_status(
        status=alert.status,
        claimed_at=alert.claimed_at,
        last_outcome=alert.last_outcome,
        last_notification_status=store.latest_notification_status(alert.id),
        manual_check_at=alert.manual_check_at,
    )
    if alert.status == alerts_mod.STATUS_ACTIVE and not worker_online:
        # A queued manual check is still queued when the worker is offline.
        if alert.manual_check_at:
            status_label = "Queued (worker offline)"
        else:
            status_label = "Active (worker offline)"
    status_cls = _status_class(status_label)

    langs = ", ".join(snapshot.get("languages") or []) or "Any"
    if snapshot.get("include_unknown_languages"):
        langs += " (+unknown)"
    windows = (
        ", ".join(
            w.get("label") or f"{w.get('start_minute')}-{w.get('end_minute')}"
            for w in snapshot.get("time_windows") or []
        )
        or "Any"
    )
    theatre_names = [t.get("name", "") for t in snapshot.get("theatres") or []]
    theatres_line = " › ".join(theatre_names)

    cells = [
        ("Language", langs),
        ("Time window", windows),
        ("Adjacent seats", str(snapshot.get("min_adjacent_seats", 2))),
        ("Interval", _interval_label(alert.interval_seconds)),
        ("Last checked", _fmt_datetime(alert.last_checked_at)),
        ("Next check", _fmt_datetime(alert.next_check_at)),
    ]
    if alert.manual_check_at:
        # Distinguish when the user asked (request time) from when it last ran.
        cells.insert(4, ("Check requested", _fmt_datetime(alert.manual_check_at)))
    meta_cells = "".join(
        f"<div class='cell'><div class='k'>{html.escape(k)}</div>"
        f"<div class='val'>{html.escape(v)}</div></div>"
        for k, v in cells
    )

    with st.container(border=True):
        st.markdown(
            f"<div class='sf-acard-head'>"
            f"<img src='{html.escape(_poster(alert))}' alt='{html.escape(alert.movie_title)} poster'/>"
            f"<div style='flex:1'>"
            f"<div style='display:flex;justify-content:space-between;align-items:center;gap:10px'>"
            f"<div class='sf-acard-name'>{html.escape(alert.movie_title)}</div>"
            f"<span class='sf-astatus {status_cls}'>{html.escape(status_label)}</span>"
            f"</div>"
            f"<div class='sf-acard-sub'>{html.escape(alert.name)} · "
            f"{html.escape(alert.city)} · {_fmt_date(snapshot.get('date', ''))}</div>"
            f"<div class='sf-acard-sub' style='margin-top:4px'>"
            f"Theatres: {html.escape(theatres_line)}</div>"
            f"<div class='sf-meta'>{meta_cells}</div>"
            f"</div></div>",
            unsafe_allow_html=True,
        )

        run, fresh = _latest_run(store, alert)
        snapshot_run = (run or {}).get("result_snapshot") or {}
        if fresh and snapshot_run.get("recommended"):
            _match_card(snapshot_run["recommended"])

        _actions(store, alert, worker_online)
        _results_section(run, fresh, snapshot_run)


def _actions(store: AlertStore, alert: alerts_mod.Alert, worker_online: bool) -> None:
    """The four alert actions. Keys and handlers are unchanged; only the primary
    emphasis and layout are polished (Check now is the white primary when it is
    the most relevant action)."""
    actions = st.columns(4)
    active = alert.status == alerts_mod.STATUS_ACTIVE
    if actions[0].button(
        "Check now",
        key=f"check_{alert.id}",
        use_container_width=True,
        disabled=not active,
        type="primary" if active else "secondary",
    ):
        store.mark_due_now(alert.id)
        store.add_event(
            type=storage_mod.EVENT_CHECK_REQUESTED,
            message=f"Manual check requested for '{alert.name}'.",
            alert_id=alert.id,
        )
        if worker_online:
            st.toast("Check queued — the worker will run it shortly.")
        else:
            st.toast(
                "Check queued — start the worker (or run .\\start.ps1) and it will run."
            )
        st.rerun()

    if alert.status == alerts_mod.STATUS_PAUSED:
        if actions[1].button(
            "Resume", key=f"resume_{alert.id}", use_container_width=True
        ):
            store.resume_alert(alert.id)
            store.add_event(
                type=storage_mod.EVENT_ALERT_RESUMED,
                message=f"Alert '{alert.name}' resumed.",
                alert_id=alert.id,
            )
            st.rerun()
    else:
        if actions[1].button(
            "Pause",
            key=f"pause_{alert.id}",
            use_container_width=True,
            disabled=alert.status == alerts_mod.STATUS_EXPIRED,
        ):
            store.set_status(alert.id, alerts_mod.STATUS_PAUSED)
            store.add_event(
                type=storage_mod.EVENT_ALERT_PAUSED,
                message=f"Alert '{alert.name}' paused.",
                alert_id=alert.id,
            )
            st.rerun()

    if actions[2].button("Edit", key=f"edit_{alert.id}", use_container_width=True):
        edit_alert_dialog(store, alert.id)
    if actions[3].button("Delete", key=f"del_{alert.id}", use_container_width=True):
        delete_alert_dialog(store, alert.id)


def _latest_run(store: AlertStore, alert: alerts_mod.Alert) -> tuple[dict | None, bool]:
    """Return the latest check run and whether it post-dates the last edit."""
    run = store.latest_check_run(alert.id)
    if run is None or not run.get("started_at"):
        return None, False
    fresh = not (alert.updated_at and run["started_at"] < alert.updated_at)
    return run, fresh


def _match_card(rec: dict) -> None:
    """A prominent confirmed-match block with a white Book Tickets CTA."""
    date_txt, time_txt = _fmt_show_dt(str(rec.get("starts_at", "")))
    language = (rec.get("language") or "").strip()
    seats = rec.get("seats") or []
    price = rec.get("price")
    provider = _PLATFORM_LABEL.get(rec.get("platform"), rec.get("platform") or "")

    bits = [f"<b>{html.escape(rec.get('theatre', ''))}</b>"]
    if date_txt:
        bits.append(html.escape(date_txt))
    if time_txt:
        bits.append(html.escape(time_txt))
    if language:
        bits.append(html.escape(language))
    if seats:
        bits.append(html.escape(f"{len(seats)} adjacent seats"))
    if isinstance(price, (int, float)):
        bits.append(html.escape(f"₹{price:.0f} per seat"))
    if provider:
        bits.append(html.escape(provider))

    url = validate_booking_url(rec.get("booking_url"))
    book = ""
    if url:
        book = (
            f"<a class='sf-book' href='{html.escape(url)}' target='_blank'>"
            f"Book Tickets {icon('external-link', 14)}</a>"
        )
    st.markdown(
        f"<div class='sf-match'><div class='mhead'>{icon('check-circle', 15)} "
        "Matching seats found</div>"
        f"<div class='mrow'>{' · '.join(bits)}</div>{book}"
        "<div class='note'>Availability may change. Seats are not reserved.</div>"
        "</div>",
        unsafe_allow_html=True,
    )


def _results_section(run: dict | None, fresh: bool, snapshot: dict) -> None:
    """Compact per-theatre result rows, with full diagnostics tucked away."""
    with st.expander("Latest results"):
        if run is None:
            st.caption("No check has run yet.")
            return
        if not fresh:
            st.caption(
                "No results since this alert was last edited. A fresh check is due."
            )
            return
        st.caption(
            f"Started {_fmt_datetime(run.get('started_at'))} · "
            f"Completed {_fmt_datetime(run.get('finished_at') or run.get('started_at'))}"
            f" · {run.get('eligible_theatres', 0)} eligible · "
            f"{run.get('matched_theatres', 0)} matched"
        )
        _result_rows(snapshot)

    if fresh and (snapshot.get("theatres") or snapshot.get("provider_warnings")):
        with st.expander("Diagnostics"):
            _diagnostics(snapshot)


def _result_rows(snapshot: dict) -> None:
    theatres = snapshot.get("theatres") or []
    if not theatres:
        st.caption("No theatre outcomes recorded for this check.")
        return
    rows = []
    for theatre in theatres:
        label, cls = _OUTCOME_ROW.get(
            theatre.get("status"), (_humanize(theatre.get("status")), "muted")
        )
        rows.append(
            f"<div class='sf-tresult'><span class='prio'>#{theatre.get('priority')}"
            f"</span><span class='name'>{html.escape(theatre.get('name', ''))}</span>"
            f"<span class='oc {cls}'>{html.escape(label)}</span></div>"
        )
    st.markdown("".join(rows), unsafe_allow_html=True)


def _diagnostics(snapshot: dict) -> None:
    for theatre in snapshot.get("theatres") or []:
        st.markdown(
            f"<div class='sf-muted' style='font-size:12px'>Priority "
            f"{theatre.get('priority')}: {html.escape(theatre.get('name', ''))} — "
            f"{html.escape(theatre.get('reason', ''))}</div>",
            unsafe_allow_html=True,
        )
    warnings = snapshot.get("provider_warnings") or []
    if warnings:
        st.caption(f"{len(warnings)} provider warning(s) during this check.")


def _humanize(status: str | None) -> str:
    return (status or "unknown").replace("_", " ").capitalize()
