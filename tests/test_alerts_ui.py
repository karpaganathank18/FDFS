"""Streamlit UI tests for the Phase 2 pages (My Alerts, Activity, Create alert).

Like ``test_app_ui``, these run only where Streamlit is installed and stay
offline: the alert store is a temporary SQLite database injected through
session state, the notifier is a mock, and all network boundaries are stubbed.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

pytest.importorskip("streamlit")

from streamlit.testing.v1 import AppTest

import seatfinder.discovery as disc
from app_ui import datesync, movies
from app_ui import theatres as thr
from seatfinder import alerts as alerts_mod
from seatfinder import search, storage
from seatfinder.notifications import MockNotificationProvider
from seatfinder.preferences import (
    Preferences,
    SelectedMovie,
    TheatrePreference,
    TimeWindow,
)

APP = str(Path(__file__).resolve().parent.parent / "streamlit_app.py")
IST = timezone(timedelta(hours=5, minutes=30))


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setattr(datesync, "_fetch_show_dates", lambda *a, **k: [])
    monkeypatch.setattr(movies, "_district_lookup", lambda *a, **k: [])
    thr._discover_cached.clear()


@pytest.fixture
def store(tmp_path):
    s = storage.AlertStore(tmp_path / "alerts.db")
    yield s
    s.close()


def _prefs(date="2026-12-17", theatres=("Rakki Cinemas",)):
    return Preferences(
        city="Chennai",
        movie=SelectedMovie(title="Avengers: Doomsday", district_content_id="176735"),
        date=date,
        theatres=[TheatrePreference(name=n) for n in theatres],
        languages=["Tamil"],
        time_windows=[TimeWindow(360, 720, "Morning")],
        min_adjacent_seats=2,
    )


def _make_alert(store, name="Doomsday Chennai", now=None, **kw):
    alert = alerts_mod.build_alert(
        name=name, preferences=kw.pop("preferences", _prefs()), now=now, **kw
    )
    store.create_alert(alert)
    return alert


def _app(store, page="alerts", notifier=None, **session):
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["catalogue_city"] = "Chennai"
    at.session_state["date_context"] = ("Chennai", "avengers doomsday")
    at.session_state["_store"] = store
    at.session_state["_notifier"] = notifier or MockNotificationProvider()
    at.session_state["page"] = page
    for key, value in session.items():
        at.session_state[key] = value
    return at.run()


def _markdown(at) -> str:
    return " ".join(m.value for m in at.markdown)


def test_my_alerts_empty_state(store):
    at = _app(store, page="alerts")
    assert not at.exception
    assert "No alerts yet" in _markdown(at)
    assert any(b.key == "empty_create" for b in at.button)


def test_my_alerts_lists_alert_and_counts(store):
    _make_alert(store, name="Doomsday Chennai")
    at = _app(store, page="alerts")
    assert not at.exception
    text = _markdown(at)
    assert "Doomsday Chennai" in text
    assert "Avengers: Doomsday" in text
    assert "Active" in text  # the counts row


def test_worker_offline_banner_shown_when_no_heartbeat(store):
    _make_alert(store)
    at = _app(store, page="alerts")
    assert "offline" in _markdown(at).lower()


def test_worker_online_banner_when_heartbeat_fresh(store):
    _make_alert(store)
    store.heartbeat("w1", status="running")
    at = _app(store, page="alerts")
    assert "Monitoring active" in _markdown(at)


def test_pause_then_resume_alert(store):
    alert = _make_alert(store)
    at = _app(store, page="alerts")
    at.button(key=f"pause_{alert.id}").click().run()
    assert store.get_alert(alert.id).status == alerts_mod.STATUS_PAUSED
    # The paused card now offers Resume.
    at.button(key=f"resume_{alert.id}").click().run()
    assert store.get_alert(alert.id).status == alerts_mod.STATUS_ACTIVE


def test_check_now_requests_a_check_through_storage(store, monkeypatch):
    now = datetime(2026, 12, 1, 10, 0, tzinfo=IST)
    # Keep storage clock deterministic so the alert is not expired by wall time.
    monkeypatch.setattr(storage, "now_ist", lambda: now)
    alert = _make_alert(store, now=now)
    # Push the next check into the future so "Check now" has a visible effect.
    store.record_check_result(
        alert.id,
        outcome=alerts_mod.OUTCOME_WAITING,
        next_check_at=alerts_mod.to_iso(now + timedelta(hours=5)),
        failure_streak=0,
        now=now,
    )
    at = _app(store, page="alerts")
    at.button(key=f"check_{alert.id}").click().run()
    # A manual-check event is recorded and the alert is due again now.
    types = {e["type"] for e in store.list_events(alert_id=alert.id)}
    assert storage.EVENT_CHECK_REQUESTED in types
    assert alert.id in store.due_alert_ids()


def test_check_now_while_worker_offline_shows_queued(store):
    now = datetime(2026, 12, 1, 10, 0, tzinfo=IST)
    alert = _make_alert(store, now=now)
    # Push the next check into the future so "Check now" has a visible effect.
    store.record_check_result(
        alert.id,
        outcome=alerts_mod.OUTCOME_WAITING,
        next_check_at=alerts_mod.to_iso(now + timedelta(hours=5)),
        failure_streak=0,
        now=now,
    )
    at = _app(store, page="alerts")  # no heartbeat -> worker offline
    at.button(key=f"check_{alert.id}").click().run()
    # The request is recorded and the card shows a clear Queued state.
    assert store.get_alert(alert.id).manual_check_at is not None
    assert "Queued" in _markdown(at)


def test_delete_button_opens_confirmation(store):
    alert = _make_alert(store)
    at = _app(store, page="alerts")
    at.button(key=f"del_{alert.id}").click().run()
    # The confirmation dialog is shown (not an immediate delete).
    assert any(b.key == "del_confirm" for b in at.button)
    assert store.get_alert(alert.id) is not None


def test_activity_page_shows_real_events(store):
    alert = _make_alert(store)
    store.add_event(
        type=storage.EVENT_MATCH_FOUND,
        message="Match at Rakki Cinemas",
        alert_id=alert.id,
    )
    store.add_event(
        type=storage.EVENT_NOTIFICATION_FAILED, message="Delivery failed once"
    )
    at = _app(store, page="activity")
    assert not at.exception
    text = _markdown(at)
    assert "Match at Rakki Cinemas" in text
    assert "Delivery failed once" in text


def test_activity_empty_state(store):
    at = _app(store, page="activity")
    assert "No activity yet" in _markdown(at)


def test_create_alert_button_on_explore_opens_dialog(store):
    at = _app(store, page="explore")
    assert any(b.key == "explore_create_alert" for b in at.button)
    at.button(key="explore_create_alert").click().run()
    assert not at.exception
    # The dialog rendered its submit control (defaults are prefilled).
    assert any(b.key == "create_submit" for b in at.button)


def test_my_alerts_has_create_button(store):
    at = _app(store, page="alerts")
    assert any(b.key == "alerts_create" for b in at.button)


# ---------------------------------------------------------------------------
# Notification settings panel
# ---------------------------------------------------------------------------


def test_notification_provider_selector_offers_three_options(store):
    at = _app(store, page="alerts")
    radios = [r for r in at.radio if r.key == "notif_provider"]
    assert radios, "the provider selector radio is rendered"
    # .options exposes the formatted labels; check all three providers appear.
    labels = radios[0].options
    assert len(labels) == 3
    assert any(label.startswith("Telegram") for label in labels)
    assert any(label.startswith("ntfy") for label in labels)
    assert any(label.startswith("Disabled") for label in labels)


def test_send_test_notification_reports_success(store):
    # A configured (mock) provider: the test button reports an accepted send.
    at = _app(store, page="alerts", notifier=MockNotificationProvider())
    at.radio(key="notif_provider").set_value("telegram").run()
    at.button(key="notif_test").click().run()
    assert not at.exception
    assert any("Test notification sent" in s.value for s in at.success)
    assert any("Accepted by Telegram" in s.value for s in at.success)


def test_send_test_notification_disabled_when_unconfigured(store):
    at = _app(
        store,
        page="alerts",
        notifier=MockNotificationProvider(configured=False),
    )
    at.radio(key="notif_provider").set_value("telegram").run()
    test_btn = next(b for b in at.button if b.key == "notif_test")
    assert test_btn.disabled is True


def test_telegram_credential_status_masks_chat_and_shows_secure(store, monkeypatch):
    from seatfinder.notifications import TelegramProvider

    monkeypatch.setenv("SEATFINDER_CREDENTIALS_SOURCE", "keyring")
    notifier = TelegramProvider(bot_token="123:SECRET", chat_id="987654321")
    at = _app(store, page="alerts", notifier=notifier)

    text = " ".join(
        el.value
        for group in ("markdown", "caption", "success")
        for el in getattr(at, group, [])
    )
    assert "Saved securely on this device" in text
    assert "4321" in text  # masked chat tail is shown
    assert "987654321" not in text  # the full chat id is not
    assert "123:SECRET" not in text  # the bot token is never shown


def test_send_test_notification_has_no_raw_svg(store):
    # Regression: the success feedback must not leak raw <svg> markup as text.
    at = _app(store, page="alerts", notifier=MockNotificationProvider())
    at.radio(key="notif_provider").set_value("telegram").run()
    at.button(key="notif_test").click().run()
    for element in (*at.success, *at.error, *at.info):
        assert "<svg" not in element.value


# ---------------------------------------------------------------------------
# Alert cards: poster reuse, match card, compact result rows
# ---------------------------------------------------------------------------


def _write_run(store, alert_id, snapshot, *, outcome, now):
    store.start_check_run(alert_id, "chk_test", now=now)
    store.finish_check_run(
        "chk_test",
        outcome=outcome,
        eligible_theatres=1,
        matched_theatres=1 if snapshot.get("recommended") else 0,
        result_snapshot=snapshot,
        now=now,
    )


def test_alert_card_reuses_explore_poster(store):
    # An alert reuses the poster from the matching Explore card (same movie id).
    _make_alert(store, name="Doomsday Chennai", preferences=_prefs())
    card = disc.MovieCard(
        title="Avengers: Doomsday",
        booking_status=disc.UNKNOWN,
        district_content_id="176735",
        poster="https://img/dd.jpg",
    )
    at = _app(store, page="alerts", movie_cards=[card])
    assert "https://img/dd.jpg" in _markdown(at)


def test_alert_match_card_shows_book_tickets(store):
    now = datetime(2026, 12, 1, 10, 0, tzinfo=IST)
    alert = _make_alert(store, name="Doomsday", now=now, preferences=_prefs())
    snapshot = {
        "recommended": {
            "theatre": "Rakki Cinemas",
            "priority": 1,
            "starts_at": "2026-12-17T09:00:00+05:30",
            "language": "Tamil",
            "platform": "district",
            "seats": ["A1", "A2"],
            "price": 150.0,
            "booking_url": "https://www.district.in/movies/doomsday",
        },
        "theatres": [
            {
                "name": "Rakki Cinemas",
                "priority": 1,
                "status": search.MATCH,
                "reason": "matched",
                "eligible_count": 1,
            }
        ],
        "provider_warnings": [],
    }
    _write_run(store, alert.id, snapshot, outcome=alerts_mod.OUTCOME_MATCH, now=now)
    at = _app(store, page="alerts")
    text = _markdown(at)
    assert "Matching seats found" in text
    assert "Book Tickets" in text
    assert "district.in/movies/doomsday" in text
    assert "₹150 per seat" in text
    assert "Seats are not reserved" in text


def test_latest_results_rows_distinguish_provider_error(store):
    now = datetime(2026, 12, 1, 10, 0, tzinfo=IST)
    alert = _make_alert(store, name="Doomsday", now=now, preferences=_prefs())
    snapshot = {
        "recommended": None,
        "theatres": [
            {
                "name": "Rakki Cinemas",
                "priority": 1,
                "status": search.LISTED_NO_BLOCK,
                "reason": "no block",
                "eligible_count": 1,
            },
            {
                "name": "Devi Cinemas",
                "priority": 2,
                "status": search.SEAT_UNKNOWN,
                "reason": "seat read failed",
                "eligible_count": 1,
            },
        ],
        "provider_warnings": [],
    }
    _write_run(store, alert.id, snapshot, outcome=alerts_mod.OUTCOME_NO_BLOCK, now=now)
    at = _app(store, page="alerts")
    text = _markdown(at)
    assert "No matching adjacent seats" in text
    # A provider/seat-read error is shown as unavailable, never "no seats".
    assert "Provider unavailable" in text


def test_activity_groups_events_by_day(store):
    alert = _make_alert(store)
    store.add_event(
        type=storage.EVENT_MATCH_FOUND,
        message="Match at Rakki Cinemas",
        alert_id=alert.id,
    )
    at = _app(store, page="activity")
    text = _markdown(at)
    assert "Today" in text
    assert "Match at Rakki Cinemas" in text
