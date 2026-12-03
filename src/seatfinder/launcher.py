"""One-click startup and shutdown for FDFS (the worker + the Streamlit app).

``start.ps1`` calls ``python -m seatfinder.launcher``. The launcher:

1. reads the saved Telegram credentials from the secure store (or honours
   credentials already in the environment),
2. builds one explicit environment dictionary and passes it to **both** child
   processes, so the worker and the app always agree on how to notify,
3. refuses to start a second instance (an occupied port 8501 or a held worker
   lock is reported, never force-killed),
4. starts the background worker and the Streamlit app, opens the browser, and
5. on Ctrl+C shuts **only its own** children down gracefully, leaving the SQLite
   database and notification history intact.

Every side effect (spawning processes, checking the port, opening a browser,
reading the credential store) is injected, so the whole flow is unit-tested
with fakes and never launches a real process or touches real credentials.

Secrets are never printed: status lines show only the provider, a masked chat
id and the backend name.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import credentials, notifications
from .notifications import PROVIDER_NTFY, PROVIDER_TELEGRAM
from .storage import default_db_path
from .worker import ProcessLock

HOST = "localhost"
PORT = 8501


@dataclass(slots=True)
class LaunchConfig:
    """The resolved plan for a launch: which provider, and the child env."""

    provider: str
    env: dict[str, str]
    notify_ready: bool
    messages: list[str] = field(default_factory=list)
    setup_needed: bool = False


# --------------------------------------------------------------------------- #
# Resolving the notification configuration
# --------------------------------------------------------------------------- #


def build_config(
    base_env: dict[str, str],
    *,
    store=credentials,
    allow_no_notify: bool = False,
) -> LaunchConfig:
    """Decide the active provider and the environment the children inherit.

    An explicit environment variable always wins over the secure store, so the
    Phase 2.1 environment-variable workflow keeps working. Otherwise the saved
    provider choice and the saved Telegram credentials are used.
    """
    env = dict(base_env)
    messages: list[str] = []

    choice = (base_env.get("SEATFINDER_NOTIFIER") or "").strip().lower()
    if not choice:
        choice = (store.get_preferred_provider() or "").strip().lower()

    env_token = (base_env.get("SEATFINDER_TELEGRAM_BOT_TOKEN") or "").strip()
    env_chat = (base_env.get("SEATFINDER_TELEGRAM_CHAT_ID") or "").strip()
    saved_token, saved_chat = store.get_telegram_credentials()
    token = env_token or (saved_token or "")
    chat = env_chat or (saved_chat or "")
    from_keyring = bool(not env_token and saved_token)

    if not choice:
        # No explicit choice: use Telegram if we have credentials, else nothing.
        choice = PROVIDER_TELEGRAM if (token and chat) else ""

    if choice in notifications._DISABLED_ALIASES:
        env["SEATFINDER_NOTIFIER"] = "disabled"
        messages.append("Notifications: disabled (monitoring still runs).")
        return LaunchConfig("disabled", env, False, messages)

    if choice == PROVIDER_NTFY:
        env["SEATFINDER_NOTIFIER"] = "ntfy"
        ntfy_ready = bool((base_env.get("SEATFINDER_NTFY_TOPIC") or "").strip())
        messages.append(
            "Notifications: ntfy (configured)."
            if ntfy_ready
            else "Notifications: ntfy selected but no topic is set."
        )
        return LaunchConfig("ntfy", env, ntfy_ready, messages)

    if choice == PROVIDER_TELEGRAM:
        if token and chat:
            env["SEATFINDER_TELEGRAM_BOT_TOKEN"] = token
            env["SEATFINDER_TELEGRAM_CHAT_ID"] = chat
            env["SEATFINDER_NOTIFIER"] = "telegram"
            env["SEATFINDER_CREDENTIALS_SOURCE"] = "keyring" if from_keyring else "env"
            messages.append(
                "Notifications: Telegram (configured) · chat "
                f"{notifications.mask_chat_id(chat)}."
            )
            return LaunchConfig("telegram", env, True, messages)
        if allow_no_notify:
            env["SEATFINDER_NOTIFIER"] = "disabled"
            messages.append(
                "Telegram is not configured; starting without notifications."
            )
            return LaunchConfig("disabled", env, False, messages)
        messages.extend(_setup_instructions())
        return LaunchConfig("telegram", env, False, messages, setup_needed=True)

    # Nothing configured at all.
    if allow_no_notify:
        env["SEATFINDER_NOTIFIER"] = "disabled"
        messages.append("No notifications configured; starting monitoring only.")
        return LaunchConfig("disabled", env, False, messages)
    messages.extend(_setup_instructions())
    return LaunchConfig("", env, False, messages, setup_needed=True)


def _setup_instructions() -> list[str]:
    return [
        "Telegram notifications are not configured yet.",
        "Run the one-time setup first:",
        "    .\\setup.ps1",
        "Or start without notifications (monitoring only):",
        "    .\\start.ps1 -NoNotify",
    ]


# --------------------------------------------------------------------------- #
# Launch
# --------------------------------------------------------------------------- #

Spawn = Callable[[str, list[str], dict[str, str], Path], Any]
Emit = Callable[[str], None]


def launch(
    base_env: dict[str, str] | None = None,
    *,
    allow_no_notify: bool = False,
    store=credentials,
    project_root: Path | None = None,
    python_exe: str | None = None,
    app_script: str | None = None,
    host: str = HOST,
    port: int = PORT,
    ready_timeout: float = 30.0,
    spawn: Spawn | None = None,
    port_in_use: Callable[[str, int], bool] | None = None,
    lock_free: Callable[[Path], bool] | None = None,
    wait_ready: Callable[[str, int, Any], bool] | None = None,
    open_browser: Callable[[str], Any] | None = None,
    write_runfile: Callable[[list[tuple[str, Any]]], None] | None = None,
    waiter: Callable[[list[tuple[str, Any]]], None] | None = None,
    shutdown: Callable[[list[tuple[str, Any]]], None] | None = None,
    emit: Emit = print,
) -> int:
    """Start the worker and the app. Returns a process exit code."""
    base_env = dict(os.environ) if base_env is None else base_env
    project_root = project_root or _project_root()
    python_exe = python_exe or sys.executable
    app_script = app_script or str(project_root / "streamlit_app.py")
    spawn = spawn or _spawn
    port_in_use = port_in_use or _port_in_use
    lock_free = lock_free or _worker_lock_free
    open_browser = open_browser or _open_browser
    write_runfile = write_runfile or _write_runfile
    waiter = waiter or _wait_for_exit
    shutdown = shutdown or _graceful_shutdown
    if wait_ready is None:

        def wait_ready(h: str, p: int, proc: Any) -> bool:
            return _wait_for_server(
                h, p, proc, timeout=ready_timeout, port_in_use=port_in_use
            )

    config = build_config(base_env, store=store, allow_no_notify=allow_no_notify)
    for message in config.messages:
        emit(message)
    if config.setup_needed:
        return 2

    if port_in_use(host, port):
        emit(
            f"Port {port} is already in use. FDFS may already be running, or "
            "another program holds the port. Not starting a second instance."
        )
        return 3

    env = config.env
    procs: list[tuple[str, Any]] = []
    try:
        if lock_free(_worker_lock_path()):
            worker = spawn(
                "worker",
                [python_exe, "-m", "seatfinder.worker"],
                env,
                project_root,
            )
            procs.append(("worker", worker))
        else:
            emit("A monitoring worker is already running; not starting another.")
        app = spawn(
            "app",
            [
                python_exe,
                "-m",
                "streamlit",
                "run",
                app_script,
                "--server.port",
                str(port),
                "--server.address",
                host,
                "--server.headless",
                "true",
            ],
            env,
            project_root,
        )
        procs.append(("app", app))
    except Exception as exc:  # noqa: BLE001 - never leave a half-started launch
        emit(f"Startup failed: {exc}")
        shutdown(procs)
        return 4

    write_runfile(procs)
    url = f"http://{host}:{port}"

    # Wait for the server to actually accept connections before opening the
    # browser, so the user never sees ERR_CONNECTION_REFUSED. This is a bounded
    # readiness poll, not a fixed sleep, and it aborts early if the app exits.
    emit(f"Starting FDFS at {url} ...")
    if wait_ready(host, port, app):
        emit(f"FDFS is ready at {url}  (press Ctrl+C to stop)")
        # A missing/unavailable browser must never fail startup.
        with contextlib.suppress(Exception):
            open_browser(url)
    elif app.poll() is not None:
        # The app process exited during startup: a genuine failure.
        emit("Startup failed: the app server exited before it was ready.")
        shutdown(procs)
        _remove_runfile()
        return 4
    else:
        # Still starting but slow: leave it running and let the user open it.
        emit(
            f"FDFS did not become ready within {ready_timeout:.0f}s; it may still "
            f"be starting. Open {url} manually once it loads. (Ctrl+C to stop.)"
        )

    try:
        waiter(procs)
    except KeyboardInterrupt:
        emit("Shutting down FDFS...")
    finally:
        shutdown(procs)
        _remove_runfile()
    return 0


# --------------------------------------------------------------------------- #
# Stop
# --------------------------------------------------------------------------- #


def stop(
    *,
    reader: Callable[[], dict[str, Any]] | None = None,
    inspector: Callable[[int], bool] | None = None,
    terminator: Callable[[str, int], None] | None = None,
    remover: Callable[[], None] | None = None,
    emit: Emit = print,
) -> int:
    """Stop the FDFS processes recorded by a previous launch.

    Each recorded PID is verified to still be an FDFS process before it is
    touched, so a recycled PID belonging to something else is never terminated.
    """
    reader = reader or _read_runfile
    inspector = inspector or _pid_is_fdfs
    terminator = terminator or _terminate_pid
    remover = remover or _remove_runfile

    data = reader()
    recorded = [
        (key[:-4], int(data[key])) for key in ("worker_pid", "app_pid") if data.get(key)
    ]
    if not recorded:
        emit(
            "No FDFS run record found. If FDFS is running, stop it with Ctrl+C "
            "in the window that started it."
        )
        return 0

    stopped = 0
    for name, pid in recorded:
        if inspector(pid):
            terminator(name, pid)
            emit(f"Stopped FDFS {name} (pid {pid}).")
            stopped += 1
        else:
            emit(f"Skipping pid {pid}: not an FDFS process (it likely exited).")
    remover()
    emit(f"Stopped {stopped} FDFS process(es). Alerts and history are preserved.")
    return 0


# --------------------------------------------------------------------------- #
# Default side-effecting implementations (replaced by fakes in tests)
# --------------------------------------------------------------------------- #


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _worker_lock_path() -> Path:
    return default_db_path().parent / "worker.lock"


def _runfile_path() -> Path:
    return default_db_path().parent / "launcher.run.json"


def _spawn(name: str, cmd: list[str], env: dict[str, str], cwd: Path) -> Any:
    creationflags = 0
    if os.name == "nt":
        # A new process group lets us send Ctrl+Break to the worker on shutdown.
        creationflags = subprocess.CREATE_NEW_PROCESS_GROUP
    return subprocess.Popen(cmd, env=env, cwd=str(cwd), creationflags=creationflags)


def _port_in_use(host: str, port: int) -> bool:
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((host, port)) == 0


def _worker_lock_free(lock_path: Path) -> bool:
    probe = ProcessLock(lock_path)
    if probe.acquire():
        probe.release()
        return True
    return False


def _wait_for_server(
    host: str,
    port: int,
    app_proc: Any,
    *,
    timeout: float,
    port_in_use: Callable[[str, int], bool],
    sleeper: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    interval: float = 0.25,
) -> bool:
    """Poll until the server accepts TCP connections, bounded by ``timeout``.

    Returns ``True`` once the port is accepting connections, ``False`` if the
    timeout elapses or the app process exits first (so the caller can report a
    startup failure instead of opening a dead URL).
    """
    deadline = clock() + max(0.0, timeout)
    while clock() < deadline:
        if app_proc is not None and app_proc.poll() is not None:
            return False
        if port_in_use(host, port):
            return True
        sleeper(interval)
    return False


def _open_browser(url: str) -> None:
    import webbrowser

    webbrowser.open(url)


def _wait_for_exit(procs: list[tuple[str, Any]]) -> None:
    """Block until any child exits (or the user presses Ctrl+C)."""
    while True:
        for _name, proc in procs:
            if proc.poll() is not None:
                return
        time.sleep(0.5)


def _graceful_shutdown(procs: list[tuple[str, Any]]) -> None:
    """Stop only our own children: Ctrl+Break the worker, terminate the app."""
    import signal

    for name, proc in procs:
        if proc.poll() is not None:
            continue
        # Best-effort: a child that already died is fine.
        with contextlib.suppress(Exception):
            if name == "worker" and os.name == "nt":
                proc.send_signal(signal.CTRL_BREAK_EVENT)
            else:
                proc.terminate()
    for _name, proc in procs:
        try:
            proc.wait(timeout=10)
        except Exception:  # noqa: BLE001 - fall back to a hard stop
            with contextlib.suppress(Exception):
                proc.kill()


def _write_runfile(procs: list[tuple[str, Any]]) -> None:
    data: dict[str, Any] = {"launcher_pid": os.getpid()}
    for name, proc in procs:
        data[f"{name}_pid"] = getattr(proc, "pid", None)
    path = _runfile_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _read_runfile() -> dict[str, Any]:
    try:
        return json.loads(_runfile_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _remove_runfile() -> None:
    try:
        _runfile_path().unlink()
    except FileNotFoundError:
        pass


_FDFS_MARKERS = ("seatfinder.worker", "streamlit", "seatfinder.launcher")


def _process_cmdline(pid: int) -> str:
    try:
        if os.name == "nt":
            completed = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    f'(Get-CimInstance Win32_Process -Filter "ProcessId={int(pid)}").CommandLine',
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        else:
            completed = subprocess.run(
                ["ps", "-p", str(int(pid)), "-o", "args="],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        return completed.stdout or ""
    except Exception:  # noqa: BLE001
        return ""


def _pid_is_fdfs(pid: int) -> bool:
    cmdline = _process_cmdline(pid)
    return bool(cmdline) and any(marker in cmdline for marker in _FDFS_MARKERS)


def _terminate_pid(name: str, pid: int) -> None:
    with contextlib.suppress(Exception):
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(int(pid)), "/T"],
                capture_output=True,
                timeout=10,
                check=False,
            )
        else:
            import signal

            os.kill(int(pid), signal.SIGTERM)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="seatfinder.launcher",
        description="Launch or stop FDFS (worker + Streamlit app).",
    )
    parser.add_argument(
        "--no-notify",
        action="store_true",
        help="Start monitoring without notifications (no credentials needed).",
    )
    parser.add_argument(
        "--stop",
        action="store_true",
        help="Stop the FDFS processes started by a previous launch.",
    )
    args = parser.parse_args(argv)
    if args.stop:
        return stop()
    return launch(allow_no_notify=args.no_notify)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
