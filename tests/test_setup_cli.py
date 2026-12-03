"""Offline tests for the setup CLI (store/validate/manage Telegram credentials).

The credential store uses an injected fake keyring, and the Telegram API is a
fake provider, so nothing hits the network or real credentials.
"""

import pytest
from test_credentials import FailKeyring, FakeKeyring, WinVaultKeyring

from seatfinder import credentials, setup_cli
from seatfinder.notifications import (
    RESULT_FAILED,
    RESULT_SENT,
    NotificationResult,
)

TOKEN = "123456:SECRET-token"
CHAT = "987654321"


class FakeProvider:
    """Stand-in for TelegramProvider with scripted validate()/send() outcomes."""

    def __init__(self, *, valid=True, username="fdfs_bot", test_ok=True, detail=""):
        self._valid = valid
        self._username = username
        self._test_ok = test_ok
        self._detail = detail
        self.sent = 0

    def validate(self):
        if self._valid:
            return NotificationResult(RESULT_SENT, ok=True, detail=self._username)
        return NotificationResult(
            RESULT_FAILED, ok=False, detail=self._detail or "Unauthorized"
        )

    def send(self, message):
        self.sent += 1
        if self._test_ok:
            return NotificationResult(RESULT_SENT, ok=True, status_code=200)
        return NotificationResult(
            RESULT_FAILED, ok=False, detail=self._detail or "chat not found"
        )


@pytest.fixture
def secure(monkeypatch, tmp_path):
    fake = FakeKeyring(WinVaultKeyring())
    monkeypatch.setattr(credentials, "_load_keyring", lambda: fake)
    monkeypatch.setenv("SEATFINDER_CONFIG_DIR", str(tmp_path))
    return fake


def _run(payload, *, provider, emit):
    return setup_cli.run_configure(
        payload,
        store=credentials,
        provider_factory=lambda token, chat: provider,
        emit=emit.append,
    )


def test_configure_saves_after_validation(secure):
    out: list[str] = []
    code = _run(
        {"token": TOKEN, "chat_id": CHAT, "send_test": False},
        provider=FakeProvider(username="fdfs_bot"),
        emit=out,
    )
    assert code == 0
    assert credentials.get_telegram_credentials() == (TOKEN, CHAT)
    assert credentials.get_preferred_provider() == "telegram"
    joined = "\n".join(out)
    assert "saved securely" in joined.lower()
    assert "fdfs_bot" in joined
    assert "4321" in joined  # masked chat tail shown
    assert TOKEN not in joined  # never the token


def test_configure_with_test_notification(secure):
    out: list[str] = []
    provider = FakeProvider(test_ok=True)
    code = _run(
        {"token": TOKEN, "chat_id": CHAT, "send_test": True},
        provider=provider,
        emit=out,
    )
    assert code == 0
    assert provider.sent == 1
    assert any("Test notification accepted" in line for line in out)


def test_configure_rejects_missing_fields(secure):
    out: list[str] = []
    code = _run({"token": "", "chat_id": CHAT}, provider=FakeProvider(), emit=out)
    assert code == 2
    assert credentials.get_telegram_credentials() == (None, None)


def test_configure_rejects_invalid_token_without_saving(secure):
    out: list[str] = []
    code = _run(
        {"token": TOKEN, "chat_id": CHAT},
        provider=FakeProvider(valid=False, detail=f"bad token {TOKEN}"),
        emit=out,
    )
    assert code == 4
    assert credentials.get_telegram_credentials() == (None, None)
    assert TOKEN not in "\n".join(out)  # secret redacted even in failure


def test_configure_failed_test_does_not_save(secure):
    out: list[str] = []
    code = _run(
        {"token": TOKEN, "chat_id": CHAT, "send_test": True},
        provider=FakeProvider(test_ok=False),
        emit=out,
    )
    assert code == 5
    assert credentials.get_telegram_credentials() == (None, None)


def test_configure_requires_secure_backend(monkeypatch, tmp_path):
    monkeypatch.setattr(
        credentials, "_load_keyring", lambda: FakeKeyring(FailKeyring())
    )
    monkeypatch.setenv("SEATFINDER_CONFIG_DIR", str(tmp_path))
    out: list[str] = []
    code = _run({"token": TOKEN, "chat_id": CHAT}, provider=FakeProvider(), emit=out)
    assert code == 3
    assert any("Setup failed" in line for line in out)
    assert TOKEN not in "\n".join(out)


def test_status_reports_without_secrets(secure):
    credentials.set_telegram_credentials(TOKEN, CHAT)
    credentials.set_preferred_provider("telegram")
    out: list[str] = []
    assert setup_cli.run_status(store=credentials, emit=out.append) == 0
    joined = "\n".join(out)
    assert "telegram" in joined.lower()
    assert "4321" in joined
    assert TOKEN not in joined


def test_remove_deletes_everything(secure):
    credentials.set_telegram_credentials(TOKEN, CHAT)
    credentials.set_preferred_provider("telegram")
    out: list[str] = []
    assert setup_cli.run_remove(store=credentials, emit=out.append) == 0
    assert credentials.get_telegram_credentials() == (None, None)
    assert credentials.get_preferred_provider() is None
