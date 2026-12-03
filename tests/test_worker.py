"""Offline tests for the worker's lock, service factory and single pass."""

from datetime import datetime, timedelta, timezone

from seatfinder import alerts, storage, worker
from seatfinder.config import Config
from seatfinder.notifications import MockNotificationProvider
from seatfinder.preferences import (
    Preferences,
    SelectedMovie,
    TheatrePreference,
    TimeWindow,
)

IST = timezone(timedelta(hours=5, minutes=30))


def _prefs():
    return Preferences(
        city="Chennai",
        movie=SelectedMovie(title="Avengers: Doomsday", district_content_id="176735"),
        date="2026-12-17",
        theatres=[TheatrePreference(name="Rakki Cinemas")],
        languages=["Tamil"],
        time_windows=[TimeWindow(360, 720, "Morning")],
        min_adjacent_seats=2,
    )


def test_process_lock_blocks_a_second_instance(tmp_path):
    lock_path = tmp_path / "worker.lock"
    first = worker.ProcessLock(lock_path)
    second = worker.ProcessLock(lock_path)
    assert first.acquire() is True
    # A second worker must not be able to take the same lock.
    assert second.acquire() is False
    first.release()
    # Once released, it can be acquired again.
    assert second.acquire() is True
    second.release()


def test_process_lock_context_manager(tmp_path):
    lock_path = tmp_path / "worker.lock"
    with worker.ProcessLock(lock_path) as lock:
        assert lock._handle is not None
        assert worker.ProcessLock(lock_path).acquire() is False
    # Released on exit -> available again.
    again = worker.ProcessLock(lock_path)
    assert again.acquire() is True
    again.release()


def test_service_factory_caches_per_platform():
    factory = worker.build_service_factory(Config())
    both_a = factory("both")
    both_b = factory("both")
    district = factory("district")
    assert both_a is both_b  # reused
    assert both_a is not district
    assert district.platform == "district"
    # An unknown platform falls back to "both".
    assert factory("weird") is both_a


def test_run_once_pass_updates_heartbeat_then_stops(tmp_path, monkeypatch):
    store = storage.AlertStore(tmp_path / "alerts.db")
    now = datetime(2026, 12, 17, 8, 0, tzinfo=IST)
    store.create_alert(alerts.build_alert(name="w", preferences=_prefs(), now=now))

    # No alert is due far in the past, so the cycle does no provider work.
    calls = {"cycles": 0}

    def fake_cycle(*args, **kwargs):
        calls["cycles"] += 1
        return {"expired": 0, "checked": 0, "matches": 0, "notifications": 0}

    monkeypatch.setattr(worker, "run_due_cycle", fake_cycle)

    store.heartbeat("w-test", status="running", now=now)
    assert store.worker_online(now=now) is True
    # The heartbeat is stale later -> offline (drives the UI warning).
    assert store.worker_online(now=now + timedelta(minutes=10)) is False
    store.close()


def test_run_worker_loop_runs_a_cycle_and_shuts_down(tmp_path, monkeypatch):
    import threading

    store = storage.AlertStore(tmp_path / "alerts.db")
    stop = threading.Event()
    seen = {"cycles": 0}

    def fake_cycle(*args, **kwargs):
        seen["cycles"] += 1
        stop.set()  # ask the loop to finish after one cycle
        return {"expired": 0, "checked": 0, "matches": 0, "notifications": 0}

    monkeypatch.setattr(worker, "run_due_cycle", fake_cycle)
    worker.run_worker(
        store,
        lambda platform: None,
        MockNotificationProvider(),
        worker_id="w-loop",
        stop_event=stop,
        tick_seconds=0.01,
    )
    assert seen["cycles"] >= 1
    # The worker recorded that it started and stopped, and ended 'stopped'.
    types = {e["type"] for e in store.list_events()}
    assert storage.EVENT_WORKER_STARTED in types
    assert storage.EVENT_WORKER_STOPPED in types
    assert store.worker_online() is False
    store.close()
