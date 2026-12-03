"""Background monitoring worker: run it in its own terminal.

The worker is a plain Python program, completely separate from Streamlit. It
opens the same SQLite database the UI writes to, and on a steady tick it:

1. resets any check that a previous crash left half-claimed,
2. expires alerts whose show window has passed,
3. finds alerts whose next check is due and claims each one safely,
4. runs the existing search for each (reusing the Phase 1 engine),
5. stores results, decides on notifications and delivers queued ones,
6. writes a heartbeat so the UI can show "monitoring active".

Only one worker may run at a time. A file lock (``worker.lock`` in the data
directory) enforces that: a second worker started by mistake exits immediately
instead of double-checking every alert.

Run it (Windows PowerShell):

    .\\.venv\\Scripts\\python.exe -m seatfinder.worker

Stop it with Ctrl+C; it shuts down cleanly and records that it stopped.
"""

from __future__ import annotations

import argparse
import os
import signal
import socket
import threading
from pathlib import Path
from typing import Self

from . import storage
from .alerts import CLAIM_STALE_AFTER, now_ist
from .config import Config
from .monitor import ServiceFor, run_due_cycle
from .notifications import NotificationProvider, provider_from_env
from .service import SeatService
from .storage import AlertStore

DEFAULT_TICK_SECONDS = 15.0
PRUNE_EVERY_TICKS = 240  # roughly once an hour at the default tick
EVENT_RETENTION = 5000


class ProcessLock:
    """A best-effort single-instance lock backed by an OS file lock.

    ``acquire`` returns ``False`` (instead of raising) when another process
    already holds the lock, so the caller can exit with a friendly message.
    Works on Windows (``msvcrt``) and POSIX (``fcntl``).
    """

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._handle = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self.path, "a+")  # noqa: SIM115 - held for the lock's lifetime
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False
        self._handle = handle
        return True

    def release(self) -> None:
        if self._handle is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                self._handle.seek(0)
                msvcrt.locking(self._handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            self._handle.close()
            self._handle = None

    def __enter__(self) -> Self:
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


def build_service_factory(config: Config) -> ServiceFor:
    """Return a function that gives one cached SeatService per platform.

    Alerts can be saved for ``both``, ``bms`` or ``district``; each distinct
    platform gets its own service, built once and reused across checks.
    """
    cache: dict[str, SeatService] = {}

    def service_for(platform: str) -> SeatService:
        key = platform if platform in {"both", "bms", "district"} else "both"
        if key not in cache:
            cache[key] = SeatService(config, platform=key)
        return cache[key]

    return service_for


def default_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def run_worker(
    store: AlertStore,
    service_for: ServiceFor,
    notifier: NotificationProvider,
    *,
    worker_id: str,
    stop_event: threading.Event,
    tick_seconds: float = DEFAULT_TICK_SECONDS,
    pace_seconds: float = 1.0,
) -> None:
    """Run the monitoring loop until ``stop_event`` is set."""
    store.reset_stale_claims(stale_after=CLAIM_STALE_AFTER)
    info = {"host": socket.gethostname(), "pid": os.getpid(), "tick": tick_seconds}
    store.heartbeat(worker_id, status="running", info=info)
    store.add_event(
        type=storage.EVENT_WORKER_STARTED,
        message=f"Monitoring worker started ({worker_id}).",
    )
    _log(
        f"worker {worker_id} started; tick {tick_seconds}s; "
        f"notifications: {notifier.describe()}"
    )

    ticks = 0
    try:
        while not stop_event.is_set():
            ticks += 1
            try:
                summary = run_due_cycle(
                    store,
                    service_for,
                    notifier,
                    worker_id=worker_id,
                    pace_seconds=pace_seconds,
                )
                if any(summary.values()):
                    _log(f"cycle: {summary}")
            except Exception as exc:  # noqa: BLE001 - keep the worker alive
                _log(f"cycle error (continuing): {exc}")
            store.heartbeat(worker_id, status="running", info=info)
            if ticks % PRUNE_EVERY_TICKS == 0:
                store.prune_events(keep=EVENT_RETENTION)
            stop_event.wait(tick_seconds)
    finally:
        store.heartbeat(worker_id, status="stopped", info=info)
        store.add_event(
            type=storage.EVENT_WORKER_STOPPED,
            message=f"Monitoring worker stopped ({worker_id}).",
        )
        _log(f"worker {worker_id} stopped")


def _log(message: str) -> None:
    """Timestamped line on stdout (stdout is fine for a dedicated process)."""
    print(f"[{now_ist().strftime('%Y-%m-%d %H:%M:%S')} IST] {message}", flush=True)


def _install_signal_handlers(stop_event: threading.Event) -> None:
    def handle(signum: int, _frame: object) -> None:
        _log(f"signal {signum} received; shutting down")
        stop_event.set()

    for name in ("SIGINT", "SIGTERM", "SIGBREAK"):
        sig = getattr(signal, name, None)
        if sig is not None:
            try:
                signal.signal(sig, handle)
            except (ValueError, OSError):  # not on the main thread / unsupported
                pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="seatfinder-worker",
        description="SeatFinder background monitoring worker.",
    )
    parser.add_argument(
        "--db", default=None, help="Path to the alerts database (overrides default)."
    )
    parser.add_argument(
        "--tick",
        type=float,
        default=DEFAULT_TICK_SECONDS,
        help="Seconds between scheduler passes (not the per-alert interval).",
    )
    parser.add_argument(
        "--once", action="store_true", help="Run a single pass and exit."
    )
    args = parser.parse_args(argv)

    db_path = Path(args.db) if args.db else storage.default_db_path()
    lock_path = db_path.parent / "worker.lock"
    lock = ProcessLock(lock_path)
    if not lock.acquire():
        _log(
            "another worker already holds the lock "
            f"({lock_path}); exiting to avoid duplicate monitoring."
        )
        return 1

    store = AlertStore(db_path)
    notifier = provider_from_env()
    service_for = build_service_factory(Config.load())
    worker_id = default_worker_id()
    stop_event = threading.Event()

    try:
        if args.once:
            store.reset_stale_claims(stale_after=CLAIM_STALE_AFTER)
            store.heartbeat(worker_id, status="running")
            summary = run_due_cycle(store, service_for, notifier, worker_id=worker_id)
            store.heartbeat(worker_id, status="stopped")
            _log(f"single pass complete: {summary}")
        else:
            _install_signal_handlers(stop_event)
            run_worker(
                store,
                service_for,
                notifier,
                worker_id=worker_id,
                stop_event=stop_event,
                tick_seconds=args.tick,
            )
    finally:
        store.close()
        lock.release()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
