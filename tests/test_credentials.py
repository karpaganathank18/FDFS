"""Offline tests for the secure credential store and provider preference.

A fake keyring is injected in place of the real one, so no test ever reads or
writes real Windows / macOS / Linux credentials. The provider-preference file
is redirected to a temp directory with SEATFINDER_CONFIG_DIR.
"""

import pytest

from seatfinder import credentials

# --------------------------------------------------------------------------- #
# Fake keyring backends and module
# --------------------------------------------------------------------------- #


class WinVaultKeyring:
    """A name with no insecure marker -> treated as a secure backend."""


class FailKeyring:
    """Name contains 'fail' -> treated as no backend available."""


class PlaintextKeyring:
    """Name contains 'plaintext' -> treated as insecure."""


class ChainerBackend:
    def __init__(self, members):
        self.backends = members


class FakeKeyring:
    def __init__(self, backend):
        self._backend = backend
        self.store: dict[tuple[str, str], str] = {}

    def get_keyring(self):
        return self._backend

    def set_password(self, service, entry, value):
        self.store[(service, entry)] = value

    def get_password(self, service, entry):
        return self.store.get((service, entry))

    def delete_password(self, service, entry):
        try:
            del self.store[(service, entry)]
        except KeyError as exc:
            raise RuntimeError("no such password") from exc


@pytest.fixture
def secure(monkeypatch, tmp_path):
    fake = FakeKeyring(WinVaultKeyring())
    monkeypatch.setattr(credentials, "_load_keyring", lambda: fake)
    monkeypatch.setenv("SEATFINDER_CONFIG_DIR", str(tmp_path))
    return fake


# --------------------------------------------------------------------------- #
# Backend detection
# --------------------------------------------------------------------------- #


def test_secure_backend_detected(secure):
    assert credentials.secure_backend_available() is True
    assert "WinVault" in credentials.backend_name()


def test_fail_backend_is_not_secure(monkeypatch):
    monkeypatch.setattr(
        credentials, "_load_keyring", lambda: FakeKeyring(FailKeyring())
    )
    assert credentials.secure_backend_available() is False


def test_plaintext_backend_is_rejected(monkeypatch):
    monkeypatch.setattr(
        credentials, "_load_keyring", lambda: FakeKeyring(PlaintextKeyring())
    )
    assert credentials.secure_backend_available() is False


def test_chainer_is_secure_only_with_a_secure_member(monkeypatch):
    insecure = FakeKeyring(ChainerBackend([FailKeyring()]))
    monkeypatch.setattr(credentials, "_load_keyring", lambda: insecure)
    assert credentials.secure_backend_available() is False

    secure = FakeKeyring(ChainerBackend([FailKeyring(), WinVaultKeyring()]))
    monkeypatch.setattr(credentials, "_load_keyring", lambda: secure)
    assert credentials.secure_backend_available() is True


def test_missing_keyring_package_is_unavailable(monkeypatch):
    def boom():
        raise credentials.BackendUnavailableError("not installed")

    monkeypatch.setattr(credentials, "_load_keyring", boom)
    assert credentials.secure_backend_available() is False
    assert credentials.get_telegram_credentials() == (None, None)
    with pytest.raises(credentials.BackendUnavailableError):
        credentials.require_secure_backend()


# --------------------------------------------------------------------------- #
# Store / retrieve / update / delete
# --------------------------------------------------------------------------- #


def test_set_and_get_roundtrip(secure):
    credentials.set_telegram_credentials("123:abc", "999")
    assert credentials.get_telegram_credentials() == ("123:abc", "999")
    assert credentials.has_telegram_credentials() is True


def test_get_returns_none_when_nothing_saved(secure):
    assert credentials.get_telegram_credentials() == (None, None)
    assert credentials.has_telegram_credentials() is False


def test_set_requires_both_values(secure):
    with pytest.raises(credentials.CredentialError):
        credentials.set_telegram_credentials("", "999")
    with pytest.raises(credentials.CredentialError):
        credentials.set_telegram_credentials("123:abc", "")


def test_update_overwrites_previous(secure):
    credentials.set_telegram_credentials("111:aaa", "111")
    credentials.set_telegram_credentials("222:bbb", "222")
    assert credentials.get_telegram_credentials() == ("222:bbb", "222")


def test_delete_removes_credentials(secure):
    credentials.set_telegram_credentials("123:abc", "999")
    assert credentials.delete_telegram_credentials() is True
    assert credentials.get_telegram_credentials() == (None, None)
    # Deleting again is harmless and reports nothing removed.
    assert credentials.delete_telegram_credentials() is False


def test_never_stores_without_secure_backend(monkeypatch):
    fake = FakeKeyring(FailKeyring())
    monkeypatch.setattr(credentials, "_load_keyring", lambda: fake)
    with pytest.raises(credentials.BackendUnavailableError):
        credentials.set_telegram_credentials("123:abc", "999")
    # Nothing was written to the (insecure) backend.
    assert fake.store == {}


# --------------------------------------------------------------------------- #
# Preferred provider (non-secret)
# --------------------------------------------------------------------------- #


def test_preferred_provider_roundtrip(monkeypatch, tmp_path):
    monkeypatch.setenv("SEATFINDER_CONFIG_DIR", str(tmp_path))
    assert credentials.get_preferred_provider() is None
    credentials.set_preferred_provider("telegram")
    assert credentials.get_preferred_provider() == "telegram"
    credentials.clear_preferred_provider()
    assert credentials.get_preferred_provider() is None


def test_preferred_provider_file_is_plain_non_secret(monkeypatch, tmp_path):
    monkeypatch.setenv("SEATFINDER_CONFIG_DIR", str(tmp_path))
    credentials.set_preferred_provider("ntfy")
    text = credentials.provider_config_path().read_text(encoding="utf-8")
    assert "ntfy" in text
    assert "token" not in text.lower()  # secrets never live in this file


# --------------------------------------------------------------------------- #
# Redaction
# --------------------------------------------------------------------------- #


def test_redact_replaces_every_secret():
    out = credentials.redact("token=ABC chat=XYZ", "ABC", "XYZ")
    assert "ABC" not in out
    assert "XYZ" not in out
    assert out == "token=*** chat=***"


def test_redact_ignores_empty_secrets():
    assert credentials.redact("hello", None, "") == "hello"
