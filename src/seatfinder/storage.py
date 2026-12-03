"""SQLite persistence for alerts, checks, notifications and activity (Phase 2).

This is the single place that talks to the database. Everything else (the UI
and the worker) goes through :class:`AlertStore`, so the SQL, the schema and the
concurrency rules live in one file.

Design choices a beginner should know:

* **Where the file lives.** By default the database is kept in the operating
  system's per-user *data* directory (via ``platformdirs``), e.g.
  ``%LOCALAPPDATA%\\seatfinder`` on Windows. It is *outside* the project, so it
  is never committed to Git and never mixed up with the code. Set
  ``SEATFINDER_DB_PATH`` to override it (tests point it at a temp file).
* **WAL mode + busy timeout.** The UI and the worker are two separate programs
  opening the same file. Write-Ahead Logging lets one read while the other
  writes, and a busy timeout makes a connection wait briefly instead of failing
  if the file is momentarily locked.
* **Parameterised SQL everywhere.** Values are always passed as ``?`` bound
  parameters, never formatted into the query string, so a theatre name or alert
  title can never be read as SQL.
* **Foreign keys on, with cascade.** Deleting an alert also removes its checks,
  notifications and activity rows.
* **Versioned schema.** ``PRAGMA user_version`` records which migration has run,
  so the schema can evolve without losing saved alerts.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from platformdirs import user_data_dir

from .alerts import (
    Alert,
    now_ist,
    to_iso,
)

APP_NAME = "seatfinder"
DB_FILENAME = "alerts.db"
# v2 adds alerts.manual_check_at (records a "Check now" request so it survives a
# concurrently running check). Added additively; old databases are migrated.
SCHEMA_VERSION = 2

# A worker is considered online if it has sent a heartbeat this recently.
WORKER_STALE_AFTER = timedelta(seconds=120)

# --- Activity event types --------------------------------------------------- #
EVENT_ALERT_CREATED = "alert_created"
EVENT_ALERT_EDITED = "alert_edited"
EVENT_ALERT_PAUSED = "alert_paused"
EVENT_ALERT_RESUMED = "alert_resumed"
EVENT_ALERT_DELETED = "alert_deleted"
EVENT_ALERT_EXPIRED = "alert_expired"
EVENT_CHECK_REQUESTED = "check_requested"
EVENT_MONITORING_STARTED = "monitoring_started"
EVENT_AVAILABILITY_CHECKED = "availability_checked"
EVENT_BOOKINGS_NOT_LISTED = "bookings_not_listed"
EVENT_MATCH_FOUND = "match_found"
EVENT_PROVIDER_UNAVAILABLE = "provider_unavailable"
EVENT_NOTIFICATION_ACCEPTED = "notification_accepted"
EVENT_NOTIFICATION_FAILED = "notification_failed"
EVENT_WORKER_STARTED = "worker_started"
EVENT_WORKER_STOPPED = "worker_stopped"

# --- Activity categories (the compact filters on the Activity page) --------- #
CAT_ACTIVITY = "activity"
CAT_MATCH = "match"
CAT_NOTIFICATION = "notification"
CAT_ERROR = "error"

EVENT_CATEGORY: dict[str, str] = {
    EVENT_ALERT_CREATED: CAT_ACTIVITY,
    EVENT_ALERT_EDITED: CAT_ACTIVITY,
    EVENT_ALERT_PAUSED: CAT_ACTIVITY,
    EVENT_ALERT_RESUMED: CAT_ACTIVITY,
    EVENT_ALERT_DELETED: CAT_ACTIVITY,
    EVENT_ALERT_EXPIRED: CAT_ACTIVITY,
    EVENT_CHECK_REQUESTED: CAT_ACTIVITY,
    EVENT_MONITORING_STARTED: CAT_ACTIVITY,
    EVENT_AVAILABILITY_CHECKED: CAT_ACTIVITY,
    EVENT_BOOKINGS_NOT_LISTED: CAT_ACTIVITY,
    EVENT_MATCH_FOUND: CAT_MATCH,
    EVENT_PROVIDER_UNAVAILABLE: CAT_ERROR,
    EVENT_NOTIFICATION_ACCEPTED: CAT_NOTIFICATION,
    EVENT_NOTIFICATION_FAILED: CAT_ERROR,
    EVENT_WORKER_STARTED: CAT_ACTIVITY,
    EVENT_WORKER_STOPPED: CAT_ACTIVITY,
}

# Notification outbox statuses.
NOTIFY_PENDING = "pending"
NOTIFY_SENT = "sent"
NOTIFY_FAILED = "failed"


def default_db_path() -> Path:
    """Where the database lives unless ``SEATFINDER_DB_PATH`` overrides it."""
    override = os.environ.get("SEATFINDER_DB_PATH")
    if override:
        return Path(override)
    return Path(user_data_dir(APP_NAME)) / DB_FILENAME


@dataclass(slots=True)
class OutboxItem:
    """One row of the notification outbox."""

    id: str
    alert_id: str
    check_id: str | None
    fingerprint: str
    status: str
    payload: dict[str, Any]
    retry_count: int
    created_at: str
    attempted_at: str | None
    error: str | None


_SCHEMA = """
CREATE TABLE IF NOT EXISTS alerts (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    city            TEXT NOT NULL,
    movie_title     TEXT NOT NULL,
    movie_key       TEXT NOT NULL,
    bms_event_code  TEXT,
    district_content_id TEXT,
    preferences     TEXT NOT NULL,
    interval_seconds INTEGER NOT NULL,
    status          TEXT NOT NULL,
    notify_mode     TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    last_checked_at TEXT,
    next_check_at   TEXT,
    expires_at      TEXT,
    last_outcome    TEXT,
    claimed_at      TEXT,
    claimed_by      TEXT,
    failure_streak  INTEGER NOT NULL DEFAULT 0,
    notify_reset_at TEXT,
    manual_check_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_alerts_due ON alerts(status, next_check_at);
CREATE INDEX IF NOT EXISTS idx_alerts_movie ON alerts(city, movie_key);

CREATE TABLE IF NOT EXISTS check_runs (
    id              TEXT PRIMARY KEY,
    alert_id        TEXT NOT NULL REFERENCES alerts(id) ON DELETE CASCADE,
    started_at      TEXT NOT NULL,
    finished_at     TEXT,
    outcome         TEXT,
    eligible_theatres INTEGER NOT NULL DEFAULT 0,
    matched_theatres  INTEGER NOT NULL DEFAULT 0,
    provider_warnings TEXT,
    error_class     TEXT,
    result_snapshot TEXT
);
CREATE INDEX IF NOT EXISTS idx_checks_alert ON check_runs(alert_id, started_at);

CREATE TABLE IF NOT EXISTS notifications (
    id              TEXT PRIMARY KEY,
    alert_id        TEXT NOT NULL REFERENCES alerts(id) ON DELETE CASCADE,
    check_id        TEXT REFERENCES check_runs(id) ON DELETE SET NULL,
    fingerprint     TEXT NOT NULL,
    status          TEXT NOT NULL,
    payload         TEXT NOT NULL,
    retry_count     INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    attempted_at    TEXT,
    error           TEXT
);
CREATE INDEX IF NOT EXISTS idx_notif_alert ON notifications(alert_id, fingerprint);
CREATE INDEX IF NOT EXISTS idx_notif_status ON notifications(status);

CREATE TABLE IF NOT EXISTS worker_state (
    worker_id       TEXT PRIMARY KEY,
    last_heartbeat  TEXT NOT NULL,
    status          TEXT NOT NULL,
    info            TEXT
);

CREATE TABLE IF NOT EXISTS events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_id        TEXT REFERENCES alerts(id) ON DELETE CASCADE,
    check_id        TEXT,
    type            TEXT NOT NULL,
    category        TEXT NOT NULL,
    message         TEXT NOT NULL,
    detail          TEXT,
    created_at      TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_time ON events(created_at);
CREATE INDEX IF NOT EXISTS idx_events_alert ON events(alert_id);
CREATE INDEX IF NOT EXISTS idx_events_cat ON events(category, created_at);
"""


def connect(path: Path | str) -> sqlite3.Connection:
    """Open one configured SQLite connection (WAL, busy timeout, FKs on)."""
    path = Path(path)
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), check_same_thread=False, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


class AlertStore:
    """Thread-safe, parameterised access to the alerts database."""

    def __init__(
        self,
        path: Path | str | None = None,
        *,
        connection: sqlite3.Connection | None = None,
    ) -> None:
        self.path = Path(path) if path is not None else default_db_path()
        self._lock = threading.RLock()
        self._conn = connection or connect(self.path)
        self._init_schema()

    # -- lifecycle --------------------------------------------------------- #

    def _init_schema(self) -> None:
        with self._lock:
            version = self._conn.execute("PRAGMA user_version").fetchone()[0]
            if version < SCHEMA_VERSION:
                with self._conn:
                    self._conn.executescript(_SCHEMA)
                    self._migrate_columns()
                    self._conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def _migrate_columns(self) -> None:
        """Add columns introduced after v1 to a pre-existing database.

        ``_SCHEMA`` uses ``CREATE TABLE IF NOT EXISTS``, so it never alters an
        existing table; this adds any missing columns additively (no data loss).
        """
        existing = {
            row["name"]
            for row in self._conn.execute("PRAGMA table_info(alerts)").fetchall()
        }
        if "manual_check_at" not in existing:
            self._conn.execute("ALTER TABLE alerts ADD COLUMN manual_check_at TEXT")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- alerts ------------------------------------------------------------ #

    def create_alert(self, alert: Alert) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO alerts (
                    id, name, city, movie_title, movie_key, bms_event_code,
                    district_content_id, preferences, interval_seconds, status,
                    notify_mode, created_at, updated_at, last_checked_at,
                    next_check_at, expires_at, last_outcome, claimed_at,
                    claimed_by, failure_streak, notify_reset_at, manual_check_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    alert.id,
                    alert.name,
                    alert.city,
                    alert.movie_title,
                    alert.movie_key,
                    alert.bms_event_code,
                    alert.district_content_id,
                    json.dumps(alert.preferences),
                    alert.interval_seconds,
                    alert.status,
                    alert.notify_mode,
                    alert.created_at,
                    alert.updated_at,
                    alert.last_checked_at,
                    alert.next_check_at,
                    alert.expires_at,
                    alert.last_outcome,
                    alert.claimed_at,
                    alert.claimed_by,
                    alert.failure_streak,
                    alert.notify_reset_at,
                    alert.manual_check_at,
                ),
            )

    def get_alert(self, alert_id: str) -> Alert | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM alerts WHERE id = ?", (alert_id,)
            ).fetchone()
        return _row_to_alert(row) if row else None

    def list_alerts(self, *, statuses: list[str] | None = None) -> list[Alert]:
        query = "SELECT * FROM alerts"
        params: list[Any] = []
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            query += f" WHERE status IN ({placeholders})"
            params.extend(statuses)
        query += " ORDER BY created_at DESC"
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [_row_to_alert(row) for row in rows]

    def update_preferences(
        self,
        alert_id: str,
        *,
        snapshot: dict[str, Any],
        name: str | None = None,
        interval_seconds: int | None = None,
        notify_mode: str | None = None,
        expires_at: str | None = None,
        now: datetime | None = None,
    ) -> None:
        """Apply an edit: new snapshot, reset notification state, reschedule.

        ``notify_reset_at`` and ``next_check_at`` are both set to *now* so the
        de-duplication window starts fresh and the alert is re-checked promptly;
        ``last_outcome`` is cleared so stale results are not shown as current.
        """
        stamp = to_iso(now or now_ist())
        fields = [
            "preferences = ?",
            "updated_at = ?",
            "notify_reset_at = ?",
            "next_check_at = ?",
            "last_outcome = NULL",
            "failure_streak = 0",
            "expires_at = ?",
        ]
        params: list[Any] = [json.dumps(snapshot), stamp, stamp, stamp, expires_at]
        if name is not None:
            fields.append("name = ?")
            params.append(name)
        if interval_seconds is not None:
            fields.append("interval_seconds = ?")
            params.append(int(interval_seconds))
        if notify_mode is not None:
            fields.append("notify_mode = ?")
            params.append(notify_mode)
        params.append(alert_id)
        with self._lock, self._conn:
            self._conn.execute(
                f"UPDATE alerts SET {', '.join(fields)} WHERE id = ?", params
            )

    def set_status(
        self, alert_id: str, status: str, *, now: datetime | None = None
    ) -> None:
        stamp = to_iso(now or now_ist())
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE alerts SET status = ?, updated_at = ? WHERE id = ?",
                (status, stamp, alert_id),
            )

    def resume_alert(self, alert_id: str, *, now: datetime | None = None) -> None:
        """Resume a paused alert: active again, eligible for a fresh check."""
        stamp = to_iso(now or now_ist())
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE alerts
                SET status = 'active', updated_at = ?, next_check_at = ?,
                    notify_reset_at = ?, failure_streak = 0
                WHERE id = ?
                """,
                (stamp, stamp, stamp, alert_id),
            )

    def mark_due_now(self, alert_id: str, *, now: datetime | None = None) -> bool:
        """Bring the next check forward to now (the "Check now" action).

        Also records the request time in ``manual_check_at`` so a manual check
        requested while a check is already running is honoured afterwards rather
        than being overwritten by the regular interval. Only touches an *active*
        alert and never runs a check itself; the running worker picks the alert
        up on its next pass. Returns whether a row was updated.
        """
        stamp = to_iso(now or now_ist())
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE alerts SET next_check_at = ?, manual_check_at = ? "
                "WHERE id = ? AND status = 'active'",
                (stamp, stamp, alert_id),
            )
        return cur.rowcount > 0

    def clear_manual_check(self, alert_id: str) -> None:
        """Clear the "Check now" request flag once a check has serviced it."""
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE alerts SET manual_check_at = NULL WHERE id = ?", (alert_id,)
            )

    def delete_alert(self, alert_id: str) -> None:
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM alerts WHERE id = ?", (alert_id,))

    # -- scheduling / claiming -------------------------------------------- #

    def expire_due(self, now: datetime | None = None) -> list[str]:
        """Mark active alerts whose expiry has passed as expired; return ids."""
        stamp = to_iso(now or now_ist())
        with self._lock, self._conn:
            rows = self._conn.execute(
                """
                SELECT id FROM alerts
                WHERE status = 'active' AND expires_at IS NOT NULL
                  AND expires_at <= ?
                """,
                (stamp,),
            ).fetchall()
            ids = [row["id"] for row in rows]
            if ids:
                placeholders = ",".join("?" for _ in ids)
                self._conn.execute(
                    f"UPDATE alerts SET status='expired', updated_at=?, "
                    f"claimed_at=NULL, claimed_by=NULL WHERE id IN ({placeholders})",
                    [stamp, *ids],
                )
        return ids

    def due_alert_ids(
        self, *, now: datetime | None = None, limit: int = 50
    ) -> list[str]:
        """Active, unclaimed, not-expired alerts whose next check time has come."""
        stamp = to_iso(now or now_ist())
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id FROM alerts
                WHERE status = 'active'
                  AND claimed_at IS NULL
                  AND (next_check_at IS NULL OR next_check_at <= ?)
                  AND (expires_at IS NULL OR expires_at > ?)
                ORDER BY next_check_at IS NULL DESC, next_check_at ASC
                LIMIT ?
                """,
                (stamp, stamp, limit),
            ).fetchall()
        return [row["id"] for row in rows]

    def claim_alert(
        self, alert_id: str, worker_id: str, *, now: datetime | None = None
    ) -> bool:
        """Atomically claim an alert for checking. False if already claimed.

        The ``claimed_at IS NULL`` condition makes this safe against two workers
        racing: only one UPDATE changes a row, so only one worker runs the check.
        """
        stamp = to_iso(now or now_ist())
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                UPDATE alerts SET claimed_at = ?, claimed_by = ?
                WHERE id = ? AND claimed_at IS NULL AND status = 'active'
                """,
                (stamp, worker_id, alert_id),
            )
        return cur.rowcount == 1

    def release_claim(self, alert_id: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE alerts SET claimed_at = NULL, claimed_by = NULL WHERE id = ?",
                (alert_id,),
            )

    def reset_stale_claims(
        self, *, now: datetime | None = None, stale_after: timedelta
    ) -> int:
        """Clear claims older than ``stale_after`` (crashed/interrupted checks)."""
        cutoff = to_iso((now or now_ist()) - stale_after)
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE alerts SET claimed_at = NULL, claimed_by = NULL "
                "WHERE claimed_at IS NOT NULL AND claimed_at <= ?",
                (cutoff,),
            )
        return cur.rowcount

    def record_check_result(
        self,
        alert_id: str,
        *,
        outcome: str,
        next_check_at: str,
        failure_streak: int,
        now: datetime | None = None,
    ) -> None:
        """Save the outcome of a finished check and schedule the next one."""
        stamp = to_iso(now or now_ist())
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE alerts
                SET last_checked_at = ?, next_check_at = ?, last_outcome = ?,
                    failure_streak = ?, claimed_at = NULL, claimed_by = NULL
                WHERE id = ?
                """,
                (stamp, next_check_at, outcome, failure_streak, alert_id),
            )

    # -- check_runs -------------------------------------------------------- #

    def start_check_run(
        self, alert_id: str, check_id: str, *, now: datetime | None = None
    ) -> None:
        stamp = to_iso(now or now_ist())
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO check_runs (id, alert_id, started_at) VALUES (?,?,?)",
                (check_id, alert_id, stamp),
            )

    def finish_check_run(
        self,
        check_id: str,
        *,
        outcome: str,
        eligible_theatres: int,
        matched_theatres: int,
        provider_warnings: list[dict] | None = None,
        error_class: str | None = None,
        result_snapshot: dict[str, Any] | None = None,
        now: datetime | None = None,
    ) -> None:
        stamp = to_iso(now or now_ist())
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE check_runs
                SET finished_at = ?, outcome = ?, eligible_theatres = ?,
                    matched_theatres = ?, provider_warnings = ?, error_class = ?,
                    result_snapshot = ?
                WHERE id = ?
                """,
                (
                    stamp,
                    outcome,
                    eligible_theatres,
                    matched_theatres,
                    json.dumps(provider_warnings or []),
                    error_class,
                    json.dumps(result_snapshot) if result_snapshot else None,
                    check_id,
                ),
            )

    def latest_check_run(self, alert_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM check_runs WHERE alert_id = ? "
                "ORDER BY started_at DESC LIMIT 1",
                (alert_id,),
            ).fetchone()
        return _check_run_to_dict(row) if row else None

    # -- notifications (durable outbox) ----------------------------------- #

    def enqueue_notification(
        self,
        *,
        notif_id: str,
        alert_id: str,
        check_id: str | None,
        fingerprint: str,
        payload: dict[str, Any],
        now: datetime | None = None,
    ) -> None:
        stamp = to_iso(now or now_ist())
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO notifications
                    (id, alert_id, check_id, fingerprint, status, payload,
                     retry_count, created_at)
                VALUES (?,?,?,?,?,?,0,?)
                """,
                (
                    notif_id,
                    alert_id,
                    check_id,
                    fingerprint,
                    NOTIFY_PENDING,
                    json.dumps(payload),
                    stamp,
                ),
            )

    def pending_notifications(self, *, max_retries: int = 5) -> list[OutboxItem]:
        """Outbox rows still needing delivery (pending, or failed under cap)."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM notifications
                WHERE status = ? OR (status = ? AND retry_count < ?)
                ORDER BY created_at ASC
                """,
                (NOTIFY_PENDING, NOTIFY_FAILED, max_retries),
            ).fetchall()
        return [_row_to_outbox(row) for row in rows]

    def mark_notification_sent(
        self, notif_id: str, *, now: datetime | None = None
    ) -> None:
        stamp = to_iso(now or now_ist())
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE notifications SET status = ?, attempted_at = ?, error = NULL "
                "WHERE id = ?",
                (NOTIFY_SENT, stamp, notif_id),
            )

    def mark_notification_failed(
        self, notif_id: str, *, error: str, now: datetime | None = None
    ) -> None:
        stamp = to_iso(now or now_ist())
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE notifications
                SET status = ?, attempted_at = ?, error = ?,
                    retry_count = retry_count + 1
                WHERE id = ?
                """,
                (NOTIFY_FAILED, stamp, error, notif_id),
            )

    def has_notification(
        self,
        alert_id: str,
        *,
        fingerprint: str | None = None,
        since: str | None = None,
        statuses: tuple[str, ...] = (NOTIFY_SENT, NOTIFY_PENDING),
    ) -> bool:
        """Whether a matching notification already exists (de-dup check)."""
        query = "SELECT 1 FROM notifications WHERE alert_id = ?"
        params: list[Any] = [alert_id]
        if fingerprint is not None:
            query += " AND fingerprint = ?"
            params.append(fingerprint)
        if statuses:
            query += f" AND status IN ({','.join('?' for _ in statuses)})"
            params.extend(statuses)
        if since:
            query += " AND created_at >= ?"
            params.append(since)
        query += " LIMIT 1"
        with self._lock:
            row = self._conn.execute(query, params).fetchone()
        return row is not None

    def latest_notification_status(self, alert_id: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT status FROM notifications WHERE alert_id = ? "
                "ORDER BY created_at DESC LIMIT 1",
                (alert_id,),
            ).fetchone()
        return row["status"] if row else None

    # -- worker state ------------------------------------------------------ #

    def heartbeat(
        self,
        worker_id: str,
        *,
        status: str = "running",
        info: dict[str, Any] | None = None,
        now: datetime | None = None,
    ) -> None:
        stamp = to_iso(now or now_ist())
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO worker_state (worker_id, last_heartbeat, status, info)
                VALUES (?,?,?,?)
                ON CONFLICT(worker_id) DO UPDATE SET
                    last_heartbeat = excluded.last_heartbeat,
                    status = excluded.status,
                    info = excluded.info
                """,
                (worker_id, stamp, status, json.dumps(info or {})),
            )

    def worker_online(
        self,
        *,
        now: datetime | None = None,
        stale_after: timedelta = WORKER_STALE_AFTER,
    ) -> bool:
        cutoff = to_iso((now or now_ist()) - stale_after)
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM worker_state WHERE status = 'running' "
                "AND last_heartbeat >= ? LIMIT 1",
                (cutoff,),
            ).fetchone()
        return row is not None

    def list_workers(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM worker_state ORDER BY last_heartbeat DESC"
            ).fetchall()
        workers = []
        for row in rows:
            workers.append(
                {
                    "worker_id": row["worker_id"],
                    "last_heartbeat": row["last_heartbeat"],
                    "status": row["status"],
                    "info": _loads(row["info"]),
                }
            )
        return workers

    # -- events (activity log) -------------------------------------------- #

    def add_event(
        self,
        *,
        type: str,
        message: str,
        alert_id: str | None = None,
        check_id: str | None = None,
        category: str | None = None,
        detail: dict[str, Any] | None = None,
        now: datetime | None = None,
    ) -> None:
        stamp = to_iso(now or now_ist())
        cat = category or EVENT_CATEGORY.get(type, CAT_ACTIVITY)
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO events
                    (alert_id, check_id, type, category, message, detail, created_at)
                VALUES (?,?,?,?,?,?,?)
                """,
                (
                    alert_id,
                    check_id,
                    type,
                    cat,
                    message,
                    json.dumps(detail) if detail else None,
                    stamp,
                ),
            )

    def list_events(
        self,
        *,
        category: str | None = None,
        alert_id: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM events"
        clauses: list[str] = []
        params: list[Any] = []
        if category and category != "all":
            clauses.append("category = ?")
            params.append(category)
        if alert_id:
            clauses.append("alert_id = ?")
            params.append(alert_id)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [
            {
                "id": row["id"],
                "alert_id": row["alert_id"],
                "check_id": row["check_id"],
                "type": row["type"],
                "category": row["category"],
                "message": row["message"],
                "detail": _loads(row["detail"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def prune_events(self, *, keep: int = 5000) -> int:
        """Keep only the newest ``keep`` events to bound database growth."""
        with self._lock, self._conn:
            cur = self._conn.execute(
                """
                DELETE FROM events WHERE id NOT IN (
                    SELECT id FROM events ORDER BY id DESC LIMIT ?
                )
                """,
                (keep,),
            )
        return cur.rowcount

    def count_events(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]


# --------------------------------------------------------------------------- #
# Row mapping helpers
# --------------------------------------------------------------------------- #


def _loads(value: str | None) -> Any:
    if not value:
        return None
    try:
        return json.loads(value)
    except (ValueError, TypeError):
        return None


def _row_to_alert(row: sqlite3.Row) -> Alert:
    return Alert(
        id=row["id"],
        name=row["name"],
        city=row["city"],
        movie_title=row["movie_title"],
        movie_key=row["movie_key"],
        bms_event_code=row["bms_event_code"],
        district_content_id=row["district_content_id"],
        preferences=_loads(row["preferences"]) or {},
        interval_seconds=row["interval_seconds"],
        status=row["status"],
        notify_mode=row["notify_mode"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        last_checked_at=row["last_checked_at"],
        next_check_at=row["next_check_at"],
        expires_at=row["expires_at"],
        last_outcome=row["last_outcome"],
        claimed_at=row["claimed_at"],
        claimed_by=row["claimed_by"],
        failure_streak=row["failure_streak"],
        notify_reset_at=row["notify_reset_at"],
        manual_check_at=row["manual_check_at"],
    )


def _check_run_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "alert_id": row["alert_id"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "outcome": row["outcome"],
        "eligible_theatres": row["eligible_theatres"],
        "matched_theatres": row["matched_theatres"],
        "provider_warnings": _loads(row["provider_warnings"]) or [],
        "error_class": row["error_class"],
        "result_snapshot": _loads(row["result_snapshot"]),
    }


def _row_to_outbox(row: sqlite3.Row) -> OutboxItem:
    return OutboxItem(
        id=row["id"],
        alert_id=row["alert_id"],
        check_id=row["check_id"],
        fingerprint=row["fingerprint"],
        status=row["status"],
        payload=_loads(row["payload"]) or {},
        retry_count=row["retry_count"],
        created_at=row["created_at"],
        attempted_at=row["attempted_at"],
        error=row["error"],
    )
