"""Offline tests for the one-click launcher and controlled shutdown.

Every side effect (process spawning, port checks, the worker lock, the browser,
the credential store) is injected with a fake, so no real process is ever
started, no real port is probed and no real credentials are touched.
"""

from pathlib import Path

from seatfinder import launcher


class FakeStore:
    """Minimal stand-in for the credentials module used by build_config."""

    def __init__(self, token=None, chat=None, preferred=None):
        self._token = token
        self._chat = chat
        self._preferred = preferred

    def get_telegram_credentials(self):
        return (self._token, self._chat)

    def get_preferred_provider(self):
        return self._preferred


class FakeProc:
    def __init__(self, pid=4242, exited=False):
        self.pid = pid
        self._exit = 0 if exited else None

    def poll(self):
        return self._exit


# --------------------------------------------------------------------------- #
# build_config
# --------------------------------------------------------------------------- #


def test_build_config_uses_saved_telegram_credentials():
    store = FakeStore(token="123:abc", chat="987654321", preferred="telegram")
    cfg = launcher.build_config({}, store=store)
    assert cfg.provider == "telegram"
    assert cfg.notify_ready is True
    assert cfg.setup_needed is False
    assert cfg.env["SEATFINDER_TELEGRAM_BOT_TOKEN"] == "123:abc"
    assert cfg.env["SEATFINDER_TELEGRAM_CHAT_ID"] == "987654321"
    assert cfg.env["SEATFINDER_NOTIFIER"] == "telegram"
    assert cfg.env["SEATFINDER_CREDENTIALS_SOURCE"] == "keyring"


def test_environment_variables_take_precedence_over_store():
    store = FakeStore(token="saved:token", chat="saved", preferred="telegram")
    base = {
        "SEATFINDER_TELEGRAM_BOT_TOKEN": "env:token",
        "SEATFINDER_TELEGRAM_CHAT_ID": "envchat",
    }
    cfg = launcher.build_config(base, store=store)
    assert cfg.env["SEATFINDER_TELEGRAM_BOT_TOKEN"] == "env:token"
    assert cfg.env["SEATFINDER_TELEGRAM_CHAT_ID"] == "envchat"
    assert cfg.env["SEATFINDER_CREDENTIALS_SOURCE"] == "env"


def test_build_config_disabled_choice():
    cfg = launcher.build_config({"SEATFINDER_NOTIFIER": "disabled"}, store=FakeStore())
    assert cfg.provider == "disabled"
    assert cfg.env["SEATFINDER_NOTIFIER"] == "disabled"
    assert cfg.setup_needed is False


def test_build_config_ntfy_ready_and_unready():
    ready = launcher.build_config(
        {"SEATFINDER_NOTIFIER": "ntfy", "SEATFINDER_NTFY_TOPIC": "t"},
        store=FakeStore(),
    )
    assert ready.provider == "ntfy" and ready.notify_ready is True
    unready = launcher.build_config({"SEATFINDER_NOTIFIER": "ntfy"}, store=FakeStore())
    assert unready.provider == "ntfy" and unready.notify_ready is False
    assert unready.setup_needed is False  # ntfy is optional, never blocks


def test_build_config_missing_telegram_blocks_with_instructions():
    cfg = launcher.build_config({}, store=FakeStore(preferred="telegram"))
    assert cfg.setup_needed is True
    assert any("setup.ps1" in m for m in cfg.messages)


def test_build_config_missing_credentials_with_no_notify():
    cfg = launcher.build_config(
        {}, store=FakeStore(preferred="telegram"), allow_no_notify=True
    )
    assert cfg.setup_needed is False
    assert cfg.provider == "disabled"
    assert cfg.env["SEATFINDER_NOTIFIER"] == "disabled"


def test_build_config_nothing_configured_blocks():
    cfg = launcher.build_config({}, store=FakeStore())
    assert cfg.setup_needed is True


# --------------------------------------------------------------------------- #
# launch
# --------------------------------------------------------------------------- #


def _launch(store, **overrides):
    spawned = []
    opened = []
    runfiles = []
    shut = []
    messages = []

    def spawn(name, cmd, env, cwd):
        spawned.append({"name": name, "cmd": cmd, "env": dict(env), "cwd": cwd})
        return FakeProc(pid=1000 + len(spawned))

    defaults = {
        "base_env": {},
        "store": store,
        "project_root": Path("/proj"),
        "python_exe": "py",
        "app_script": "app.py",
        "spawn": spawn,
        "port_in_use": lambda host, port: False,
        "lock_free": lambda path: True,
        "wait_ready": lambda host, port, proc: True,
        "open_browser": opened.append,
        "write_runfile": lambda procs: runfiles.append(procs),
        "waiter": lambda procs: None,
        "shutdown": lambda procs: shut.append(procs),
        "emit": messages.append,
    }
    defaults.update(overrides)
    code = launcher.launch(**defaults)
    return {
        "code": code,
        "spawned": spawned,
        "opened": opened,
        "runfiles": runfiles,
        "shut": shut,
        "messages": messages,
    }


def test_launch_starts_worker_and_app_with_same_env():
    store = FakeStore(token="123:abc", chat="987654321", preferred="telegram")
    res = _launch(store)
    assert res["code"] == 0
    names = [s["name"] for s in res["spawned"]]
    assert names == ["worker", "app"]
    worker_env = res["spawned"][0]["env"]
    app_env = res["spawned"][1]["env"]
    # Both children inherit exactly the same notification configuration.
    assert worker_env == app_env
    for env in (worker_env, app_env):
        assert env["SEATFINDER_TELEGRAM_BOT_TOKEN"] == "123:abc"
        assert env["SEATFINDER_TELEGRAM_CHAT_ID"] == "987654321"
        assert env["SEATFINDER_NOTIFIER"] == "telegram"
    assert res["opened"] == ["http://localhost:8501"]
    assert res["runfiles"] and res["shut"]  # runfile written, shutdown ran


def test_launch_never_prints_the_token():
    store = FakeStore(token="123:SECRET", chat="987654321", preferred="telegram")
    res = _launch(store)
    assert "123:SECRET" not in "\n".join(res["messages"])


def test_launch_reports_port_conflict_without_spawning():
    store = FakeStore(token="123:abc", chat="999", preferred="telegram")
    res = _launch(store, port_in_use=lambda host, port: True)
    assert res["code"] == 3
    assert res["spawned"] == []  # nothing started
    assert any("already in use" in m for m in res["messages"])


def test_launch_skips_duplicate_worker_when_lock_held():
    store = FakeStore(token="123:abc", chat="999", preferred="telegram")
    res = _launch(store, lock_free=lambda path: False)
    names = [s["name"] for s in res["spawned"]]
    assert names == ["app"]  # worker not started again
    assert any("already running" in m for m in res["messages"])


def test_launch_blocks_when_credentials_missing():
    res = _launch(FakeStore(preferred="telegram"))
    assert res["code"] == 2
    assert res["spawned"] == []
    assert any("setup.ps1" in m for m in res["messages"])


def test_launch_allows_monitoring_without_notifications():
    res = _launch(FakeStore(preferred="telegram"), allow_no_notify=True)
    assert res["code"] == 0
    names = [s["name"] for s in res["spawned"]]
    assert names == ["worker", "app"]
    assert res["spawned"][0]["env"]["SEATFINDER_NOTIFIER"] == "disabled"


def test_launch_cleans_up_on_spawn_failure():
    store = FakeStore(token="123:abc", chat="999", preferred="telegram")

    def boom(name, cmd, env, cwd):
        raise OSError("cannot start process")

    res = _launch(store, spawn=boom)
    assert res["code"] == 4
    assert res["shut"]  # shutdown invoked to clean up a partial launch


# --------------------------------------------------------------------------- #
# stop
# --------------------------------------------------------------------------- #


def test_stop_terminates_only_verified_fdfs_processes():
    terminated = []
    removed = []
    msgs = []
    code = launcher.stop(
        reader=lambda: {"worker_pid": 111, "app_pid": 222},
        inspector=lambda pid: pid == 111,  # only 111 is really an FDFS process
        terminator=lambda name, pid: terminated.append((name, pid)),
        remover=lambda: removed.append(True),
        emit=msgs.append,
    )
    assert code == 0
    assert terminated == [("worker", 111)]  # 222 skipped, not terminated
    assert removed == [True]
    assert any("Skipping pid 222" in m for m in msgs)


def _fake_clock():
    state = {"v": 0.0}

    def clock():
        state["v"] += 0.1
        return state["v"]

    return clock


# ---------------------------------------------------------------------------
# Server readiness before the browser opens
# ---------------------------------------------------------------------------


def test_wait_for_server_true_once_port_accepts():
    calls = {"n": 0}

    def port_in_use(host, port):
        calls["n"] += 1
        return calls["n"] >= 3  # not ready for the first two polls

    slept = []
    ready = launcher._wait_for_server(
        "localhost",
        8501,
        FakeProc(),
        timeout=10,
        port_in_use=port_in_use,
        sleeper=slept.append,
        clock=_fake_clock(),
    )
    assert ready is True
    assert slept  # bounded polling, not a single fixed sleep


def test_wait_for_server_times_out_when_never_ready():
    ticks = iter([0.0, 0.1, 0.2, 5.0])  # clock jumps past the 1s timeout
    ready = launcher._wait_for_server(
        "localhost",
        8501,
        FakeProc(),
        timeout=1.0,
        port_in_use=lambda h, p: False,
        sleeper=lambda s: None,
        clock=lambda: next(ticks),
    )
    assert ready is False


def test_wait_for_server_aborts_if_app_exits():
    ready = launcher._wait_for_server(
        "localhost",
        8501,
        FakeProc(exited=True),
        timeout=10,
        port_in_use=lambda h, p: False,
        sleeper=lambda s: None,
        clock=_fake_clock(),
    )
    assert ready is False


def test_launch_opens_browser_only_when_ready():
    store = FakeStore(token="123:abc", chat="999", preferred="telegram")
    res = _launch(store, wait_ready=lambda h, p, proc: True)
    assert res["code"] == 0
    assert res["opened"] == ["http://localhost:8501"]


def test_launch_slow_start_does_not_open_browser_but_keeps_running():
    store = FakeStore(token="123:abc", chat="999", preferred="telegram")
    res = _launch(store, wait_ready=lambda h, p, proc: False)
    assert res["code"] == 0  # app may still be starting; do not fail
    assert res["opened"] == []  # never open a URL that refuses connections
    assert any("did not become ready" in m for m in res["messages"])


def test_launch_reports_failure_if_app_exits_before_ready():
    store = FakeStore(token="123:abc", chat="999", preferred="telegram")
    shut = []
    opened = []

    def spawn(name, cmd, env, cwd):
        return FakeProc(exited=(name == "app"))

    code = launcher.launch(
        base_env={},
        store=store,
        project_root=Path("/proj"),
        python_exe="py",
        app_script="app.py",
        spawn=spawn,
        port_in_use=lambda h, p: False,
        lock_free=lambda path: True,
        wait_ready=lambda h, p, proc: False,
        open_browser=opened.append,
        write_runfile=lambda procs: None,
        waiter=lambda procs: None,
        shutdown=lambda procs: shut.append(procs),
        emit=lambda m: None,
    )
    assert code == 4
    assert opened == []
    assert shut  # cleaned up


def test_stop_with_no_runfile_is_safe():
    msgs = []
    code = launcher.stop(
        reader=dict,
        inspector=lambda pid: True,
        terminator=lambda name, pid: msgs.append("should-not-run"),
        remover=lambda: None,
        emit=msgs.append,
    )
    assert code == 0
    assert "should-not-run" not in msgs
    assert any("No FDFS run record" in m for m in msgs)
