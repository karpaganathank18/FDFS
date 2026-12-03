"""Secure, persistent storage for Telegram credentials (and the provider choice).

Phase 2.1 kept the Telegram bot token and chat id in temporary PowerShell
environment variables, so they vanished when the terminal closed. This module
stores them once in the operating system's own secret store through the
`keyring` library — Windows Credential Manager on Windows, the Keychain on
macOS, SecretService on Linux — so they survive restarts and are never written
to disk in plaintext, to SQLite, to the repository or to ``.env``.

Design notes for a beginner:

* **keyring** is a thin, cross-platform wrapper over the OS secret store. We ask
  it to save a password under a *service name* (our namespace, ``FDFS``) and an
  *entry name* (``telegram_bot_token`` / ``telegram_chat_id``).
* We **refuse to fall back to plaintext**. If the only backend available is the
  "do nothing" one, or an insecure plaintext file, we raise an error instead of
  saving. On a machine with no secure store (for example Linux CI), reads simply
  return ``None`` and nothing is written.
* The **token is a secret**; it is never printed, logged or returned in an error
  string. :func:`redact` strips any secret out of a message, and the chat id is
  only ever shown masked.
* The **preferred notification provider** (``telegram`` / ``ntfy`` /
  ``disabled``) is *not* a secret, so it lives in a small JSON file in the
  per-user config directory rather than in the credential store.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from platformdirs import user_config_dir

from .config import APP_NAME

# Namespace for FDFS credentials inside the OS secret store.
SERVICE_NAME = "FDFS"
TOKEN_ENTRY = "telegram_bot_token"
CHAT_ENTRY = "telegram_chat_id"

PROVIDER_CONFIG_FILENAME = "notifier.json"

# Backend class names we treat as NOT secure (we never store secrets in these).
_INSECURE_MARKERS = ("fail", "null", "plaintext")


class CredentialError(RuntimeError):
    """A credential operation could not be completed."""


class BackendUnavailableError(CredentialError):
    """No secure OS credential store is available."""


# --------------------------------------------------------------------------- #
# keyring access (indirected so tests can inject a fake, never the real store)
# --------------------------------------------------------------------------- #


def _load_keyring():
    """Import and return the ``keyring`` module, or raise if it is missing."""
    try:
        import keyring
    except Exception as exc:
        raise BackendUnavailableError(
            "The 'keyring' package is not installed. Install the app extra: "
            'uv pip install --python .\\.venv\\Scripts\\python.exe -e ".[app]"'
        ) from exc
    return keyring


def _backend_is_secure(backend: object) -> bool:
    """Whether a keyring backend stores secrets securely (not plaintext/no-op)."""
    name = f"{type(backend).__module__}.{type(backend).__name__}".lower()
    if any(marker in name for marker in _INSECURE_MARKERS):
        return False
    members = getattr(backend, "backends", None)
    if members is not None:
        # A chainer backend is secure only if one of its members is secure.
        return any(_backend_is_secure(member) for member in members)
    return True


def secure_backend_available() -> bool:
    """True when a secure OS credential store can be used."""
    try:
        keyring = _load_keyring()
        backend = keyring.get_keyring()
    except Exception:  # noqa: BLE001 - treat any failure as "unavailable"
        return False
    return _backend_is_secure(backend)


def backend_name() -> str:
    """A human-readable backend name for status messages (never a secret)."""
    try:
        keyring = _load_keyring()
        backend = keyring.get_keyring()
    except Exception:  # noqa: BLE001
        return "unavailable"
    return f"{type(backend).__module__}.{type(backend).__name__}"


def require_secure_backend() -> None:
    """Raise :class:`BackendUnavailableError` unless a secure store is present."""
    if not secure_backend_available():
        raise BackendUnavailableError(
            "No secure credential store is available (Windows Credential "
            "Manager, macOS Keychain or Linux SecretService). Refusing to save "
            "credentials in plaintext."
        )


# --------------------------------------------------------------------------- #
# Telegram credentials
# --------------------------------------------------------------------------- #


def set_telegram_credentials(token: str, chat_id: str) -> None:
    """Store the bot token and chat id securely. Requires a secure backend."""
    token = (token or "").strip()
    chat_id = (chat_id or "").strip()
    if not token or not chat_id:
        raise CredentialError("Both a bot token and a chat id are required.")
    require_secure_backend()
    keyring = _load_keyring()
    keyring.set_password(SERVICE_NAME, TOKEN_ENTRY, token)
    try:
        keyring.set_password(SERVICE_NAME, CHAT_ENTRY, chat_id)
    except Exception:
        # Never leave a half-saved secret behind.
        _safe_delete(keyring, TOKEN_ENTRY)
        raise


def get_telegram_credentials() -> tuple[str | None, str | None]:
    """Return ``(token, chat_id)``; ``(None, None)`` if unset or unavailable.

    Reading never raises: on a machine with no secure store this just reports
    "nothing saved", so the app keeps working with environment variables.
    """
    if not secure_backend_available():
        return None, None
    keyring = _load_keyring()
    try:
        token = keyring.get_password(SERVICE_NAME, TOKEN_ENTRY)
        chat_id = keyring.get_password(SERVICE_NAME, CHAT_ENTRY)
    except Exception:  # noqa: BLE001
        return None, None
    return (token or None), (chat_id or None)


def has_telegram_credentials() -> bool:
    token, chat_id = get_telegram_credentials()
    return bool(token and chat_id)


def delete_telegram_credentials() -> bool:
    """Remove saved credentials. Returns whether anything was removed."""
    if not secure_backend_available():
        return False
    keyring = _load_keyring()
    removed_token = _safe_delete(keyring, TOKEN_ENTRY)
    removed_chat = _safe_delete(keyring, CHAT_ENTRY)
    return removed_token or removed_chat


def _safe_delete(keyring, entry: str) -> bool:
    try:
        keyring.delete_password(SERVICE_NAME, entry)
        return True
    except Exception:  # noqa: BLE001 - absent entry / backend quirk is not fatal
        return False


# --------------------------------------------------------------------------- #
# Preferred provider (non-secret local config)
# --------------------------------------------------------------------------- #


def _config_dir() -> Path:
    override = os.environ.get("SEATFINDER_CONFIG_DIR")
    return Path(override) if override else Path(user_config_dir(APP_NAME))


def provider_config_path() -> Path:
    return _config_dir() / PROVIDER_CONFIG_FILENAME


def get_preferred_provider() -> str | None:
    """The saved provider choice (``telegram`` / ``ntfy`` / ``disabled``)."""
    path = provider_config_path()
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    provider = str(data.get("provider") or "").strip().lower()
    return provider or None


def set_preferred_provider(name: str) -> None:
    name = (name or "").strip().lower()
    path = provider_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"provider": name}, indent=2), encoding="utf-8")


def clear_preferred_provider() -> None:
    try:
        provider_config_path().unlink()
    except FileNotFoundError:
        pass


# --------------------------------------------------------------------------- #
# Redaction
# --------------------------------------------------------------------------- #


def redact(text: str, *secrets: str | None) -> str:
    """Replace each non-empty secret in ``text`` with ``***``."""
    safe = text or ""
    for secret in secrets:
        if secret:
            safe = safe.replace(secret, "***")
    return safe
