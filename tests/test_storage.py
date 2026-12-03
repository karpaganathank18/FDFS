"""Offline tests for the SQLite storage layer (temp databases only)."""

from datetime import datetime, timedelta, timezone

import pytest

from seatfinder import alerts, storage
from seatfinder.preferences import (
    Preferences,
    SelectedMovie,
    TheatrePreference,
    TimeWindow,
)

IST = timezone(timedelta(hours=5, minutes=30))


def _prefs(date="2026-12-17"):
    return Preferences(
        city="Chennai",
        movie=SelectedMovie(title="Avengers: Doomsday", district_content_id="176735"),
        date=date,
        theatres=[TheatrePreference(name="Rakki Cinemas")],
        languages=["Tamil"],
        time_windows=[TimeWindow(360, 720, "Morning")],
        min_adjacent_seats=2,
    )


@pytest.fixture
def store(tmp_path):
    db = tmp_path / "alerts.db"
    s = storage.AlertStore(db)
    yield s
    s.close()


def _make_alert(now=None, **kw):
    return alerts.build_alert(
        name=kw.pop("name", "Test alert"),
        preferences=kw.pop("preferences", _prefs()),
        now=now,
        **kw,
    )


def test_schema_initialises_and_sets_version(tmp_path):
    db = tmp_path / "alerts.db"
    s = storage.AlertStore(db)
    version = s._conn.execute("PRAGMA user_version").fetchone()[0]
    assert version == storage.SCHEMA_VERSION
    assert db.exists()
    s.close()


def test_create_and_persist_across_reopen(tmp_path):
    db = tmp_path / "alerts.db"
    s = storage.AlertStore(db)
    alert = _make_alert()
    s.create_alert(alert)
    s.close()

    # A brand-new store on the same file (simulating a restart) still has it.
    reopened = storage.AlertStore(db)
    got = reopened.get_alert(alert.id)
    assert got is not None
    assert got.name == "Test alert"
    assert [t.name for t in got.preferences_obj().theatres] == ["Rakki Cinemas"]
    reopened.close()


def test_migrates_v1_database_adds_manual_check_column(tmp_path):
    db = tmp_path / "alerts.db"
    # Build a v1-style alerts table WITHOUT manual_check_at, with one row.
    conn = storage.connect(db)
    conn.executescript(
        """
        CREATE TABLE alerts (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, city TEXT NOT NULL,
            movie_title TEXT NOT NULL, movie_key TEXT NOT NULL, bms_event_code TEXT,
            district_content_id TEXT, preferences TEXT NOT NULL,
            interval_seconds INTEGER NOT NULL, status TEXT NOT NULL,
            notify_mode TEXT NOT NULL, created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL, last_checked_at TEXT, next_check_at TEXT,
            expires_at TEXT, last_outcome TEXT, claimed_at TEXT, claimed_by TEXT,
            failure_streak INTEGER NOT NULL DEFAULT 0, notify_reset_at TEXT
        );
        """
    )
    conn.execute(
        "INSERT INTO alerts (id, name, city, movie_title, movie_key, preferences, "
        "interval_seconds, status, notify_mode, created_at, updated_at) "
        "VALUES ('a1','Old','Chennai','M','m','{}',300,'active','once','t','t')"
    )
    conn.execute("PRAGMA user_version=1")
    conn.commit()
    conn.close()

    # Opening the store migrates the schema additively, preserving the old row.
    s = storage.AlertStore(db)
    cols = {r["name"] for r in s._conn.execute("PRAGMA table_info(alerts)").fetchall()}
    assert "manual_check_at" in cols
    version = s._conn.execute("PRAGMA user_version").fetchone()[0]
    assert version == storage.SCHEMA_VERSION
    got = s.get_alert("a1")
    assert got is not None and got.manual_check_at is None
    s.close()


def test_mark_due_now_sets_and_clear_manual_check(store):
    alert = _make_alert()
    store.create_alert(alert)
    assert store.get_alert(alert.id).manual_check_at is None
    store.mark_due_now(alert.id)
    assert store.get_alert(alert.id).manual_check_at is not None
    store.clear_manual_check(alert.id)
    assert store.get_alert(alert.id).manual_check_at is None


def test_pause_resume_delete(store):
    alert = _make_alert()
    store.create_alert(alert)

    store.set_status(alert.id, alerts.STATUS_PAUSED)
    assert store.get_alert(alert.id).status == "paused"
    # A paused alert is never due.
    assert store.due_alert_ids(now=alerts.now_ist() + timedelta(days=1)) == []

    store.resume_alert(alert.id)
    assert store.get_alert(alert.id).status == "active"

    store.delete_alert(alert.id)
    assert store.get_alert(alert.id) is None


def test_due_eligibility(store):
    now = datetime(2026, 12, 1, 10, 0, tzinfo=IST)
    alert = _make_alert(now=now)
    store.create_alert(alert)
    # Due at its scheduled time.
    assert alert.id in store.due_alert_ids(now=now)
    # Not due five minutes before.
    assert alert.id not in store.due_alert_ids(now=now - timedelta(minutes=5))


def test_expired_alert_is_not_due_and_can_be_expired(store):
    now = datetime(2026, 12, 1, 10, 0, tzinfo=IST)
    store.create_alert(_make_alert(now=now))
    after_show = datetime(2026, 12, 18, 10, 0, tzinfo=IST)
    # Past expiry: not selected as due...
    assert store.due_alert_ids(now=after_show) == []
    # ...and expire_due flips the lifecycle status.
    expired = store.expire_due(now=after_show)
    assert len(expired) == 1
    assert store.get_alert(expired[0]).status == "expired"


def test_claim_prevents_overlap(store):
    now = datetime(2026, 12, 1, 10, 0, tzinfo=IST)
    alert = _make_alert(now=now)
    store.create_alert(alert)
    assert store.claim_alert(alert.id, "worker-a", now=now) is True
    assert store.claim_alert(alert.id, "worker-b", now=now) is False
    # A claimed alert is not returned as due.
    assert store.due_alert_ids(now=now) == []


def test_reset_stale_claims_recovers_interrupted_check(store):
    now = datetime(2026, 12, 1, 10, 0, tzinfo=IST)
    alert = _make_alert(now=now)
    store.create_alert(alert)
    store.claim_alert(alert.id, "worker-a", now=now)
    # A fresh claim is left alone.
    assert store.reset_stale_claims(now=now, stale_after=timedelta(minutes=10)) == 0
    # Much later, the stale claim is cleared so the alert can run again.
    later = now + timedelta(minutes=20)
    assert store.reset_stale_claims(now=later, stale_after=timedelta(minutes=10)) == 1
    assert store.claim_alert(alert.id, "worker-b", now=later) is True


def test_mark_due_now_only_affects_active_alert(store):
    now = datetime(2026, 12, 1, 10, 0, tzinfo=IST)
    future = _prefs(date="2027-01-01")
    alert = _make_alert(preferences=future, now=now)
    # Push its next check far out, then bring it forward ("Check now").
    store.create_alert(alert)
    store.record_check_result(
        alert.id,
        outcome=alerts.OUTCOME_WAITING,
        next_check_at=alerts.to_iso(now + timedelta(hours=5)),
        failure_streak=0,
        now=now,
    )
    assert alert.id not in store.due_alert_ids(now=now)
    assert store.mark_due_now(alert.id, now=now) is True
    assert alert.id in store.due_alert_ids(now=now)
    # Pausing then "check now" does nothing (not active).
    store.set_status(alert.id, alerts.STATUS_PAUSED)
    assert store.mark_due_now(alert.id, now=now) is False


def test_edit_resets_notification_state_and_reschedules(store):
    now = datetime(2026, 12, 1, 10, 0, tzinfo=IST)
    later = now + timedelta(hours=1)
    alert = _make_alert(now=now)
    store.create_alert(alert)
    new_snap = alerts.snapshot_from_preferences(_prefs(date="2026-12-20"))
    store.update_preferences(
        alert.id,
        snapshot=new_snap,
        name="Renamed",
        interval_seconds=600,
        expires_at=alerts.compute_expiry(new_snap),
        now=later,
    )
    got = store.get_alert(alert.id)
    assert got.name == "Renamed"
    assert got.interval_seconds == 600
    assert got.preferences_obj().date == "2026-12-20"
    assert got.notify_reset_at == alerts.to_iso(later)  # dedup window reset
    assert got.next_check_at == alerts.to_iso(later)  # rescheduled promptly
    assert got.last_outcome is None  # old outcome invalidated


def test_worker_heartbeat_and_online(store):
    now = datetime(2026, 12, 1, 10, 0, tzinfo=IST)
    assert store.worker_online(now=now) is False
    store.heartbeat("w1", status="running", now=now)
    assert store.worker_online(now=now) is True
    # A stale heartbeat is treated as offline.
    assert store.worker_online(now=now + timedelta(minutes=5)) is False
    store.heartbeat("w1", status="stopped", now=now)
    assert store.worker_online(now=now) is False


def test_events_round_trip_filter_and_prune(store):
    alert = _make_alert()
    store.create_alert(alert)
    store.add_event(type=storage.EVENT_ALERT_CREATED, message="made", alert_id=alert.id)
    store.add_event(type=storage.EVENT_MATCH_FOUND, message="match", alert_id=alert.id)
    store.add_event(type=storage.EVENT_NOTIFICATION_FAILED, message="boom")

    all_events = store.list_events()
    assert len(all_events) == 3
    matches = store.list_events(category=storage.CAT_MATCH)
    assert len(matches) == 1 and matches[0]["message"] == "match"
    errors = store.list_events(category=storage.CAT_ERROR)
    assert len(errors) == 1

    for i in range(10):
        store.add_event(type=storage.EVENT_ALERT_CREATED, message=f"x{i}")
    removed = store.prune_events(keep=5)
    assert removed > 0
    assert store.count_events() == 5


def test_cascade_delete_removes_children(store):
    alert = _make_alert()
    store.create_alert(alert)
    store.start_check_run(alert.id, "chk1")
    store.enqueue_notification(
        notif_id="ntf1",
        alert_id=alert.id,
        check_id="chk1",
        fingerprint="fp",
        payload={"title": "t", "body": "b"},
    )
    store.add_event(type=storage.EVENT_ALERT_CREATED, message="m", alert_id=alert.id)
    store.delete_alert(alert.id)
    # Foreign keys with ON DELETE CASCADE remove the children.
    assert store.latest_check_run(alert.id) is None
    assert store.pending_notifications() == []
    assert store.list_events(alert_id=alert.id) == []
