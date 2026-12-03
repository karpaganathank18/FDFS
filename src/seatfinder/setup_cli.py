"""One-time setup helper that stores Telegram credentials securely.

``setup.ps1`` collects the bot token (masked) and chat id in PowerShell, then
pipes them to this module as a JSON object on **stdin** — never on the command
line, so the token never appears in a process listing or shell history. This
module validates the token against the live Telegram API, optionally sends a
test notification, and only then saves the credentials in the OS secret store.

Run by hand to inspect or change what is stored:

    .venv\\Scripts\\python.exe -m seatfinder.setup_cli status
    .venv\\Scripts\\python.exe -m seatfinder.setup_cli remove

Secrets are never printed: success messages show only the backend name, the
bot's public username and a masked chat id.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from typing import Any

from . import credentials, notifications
from .notifications import PROVIDER_TELEGRAM, NotificationProvider, TelegramProvider

Emit = Callable[[str], None]
ProviderFactory = Callable[[str, str], NotificationProvider]


def _default_provider_factory(token: str, chat_id: str) -> NotificationProvider:
    return TelegramProvider(bot_token=token, chat_id=chat_id)


def run_configure(
    payload: dict[str, Any],
    *,
    store=credentials,
    provider_factory: ProviderFactory = _default_provider_factory,
    emit: Emit = print,
) -> int:
    """Validate and save credentials from a parsed setup payload.

    Returns a process exit code: 0 success, non-zero with a secret-free reason.
    """
    token = str(payload.get("token") or "").strip()
    chat_id = str(payload.get("chat_id") or "").strip()
    send_test = bool(payload.get("send_test"))

    if not token or not chat_id:
        emit("Setup failed: both a bot token and a chat id are required.")
        return 2

    # Refuse before any network call if we could not store the result securely.
    try:
        store.require_secure_backend()
    except store.BackendUnavailableError as exc:
        emit(f"Setup failed: {credentials.redact(str(exc), token)}")
        return 3

    provider = provider_factory(token, chat_id)

    auth = provider.validate()
    if not auth.ok:
        emit(
            "Setup failed: Telegram did not accept the bot token "
            f"({credentials.redact(auth.detail or 'unknown error', token)})."
        )
        return 4

    if send_test:
        result = provider.send(notifications.test_message())
        if not result.ok:
            emit(
                "Setup failed: the test notification was not delivered "
                f"({credentials.redact(result.detail or 'unknown error', token)}). "
                "Check the chat id."
            )
            return 5
        emit("Test notification accepted by Telegram.")

    try:
        store.set_telegram_credentials(token, chat_id)
    except store.CredentialError as exc:
        emit(f"Setup failed: {credentials.redact(str(exc), token)}")
        return 3
    store.set_preferred_provider(PROVIDER_TELEGRAM)

    emit(
        f"Telegram credentials saved securely in {store.backend_name()} "
        f"(service '{credentials.SERVICE_NAME}')."
    )
    emit(
        f"Bot @{auth.detail} is configured for chat "
        f"{notifications.mask_chat_id(chat_id)}. The bot token is never shown."
    )
    return 0


def run_status(*, store=credentials, emit: Emit = print) -> int:
    """Report what is configured, without revealing any secret."""
    provider = store.get_preferred_provider() or "auto-detect"
    emit(f"Preferred provider: {provider}")
    if not store.secure_backend_available():
        emit("Secure credential store: unavailable on this machine.")
        return 0
    emit(f"Secure credential store: {store.backend_name()}")
    token, chat_id = store.get_telegram_credentials()
    if token and chat_id:
        emit(f"Telegram: saved securely · chat {notifications.mask_chat_id(chat_id)}")
    else:
        emit("Telegram: no credentials saved yet. Run setup.ps1 to configure.")
    return 0


def run_remove(*, store=credentials, emit: Emit = print) -> int:
    """Delete saved Telegram credentials and the saved provider choice."""
    removed = store.delete_telegram_credentials()
    store.clear_preferred_provider()
    if removed:
        emit("Saved Telegram credentials removed from the secure store.")
    else:
        emit("No saved Telegram credentials were found; nothing to remove.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="seatfinder.setup_cli",
        description="Store or manage FDFS Telegram credentials securely.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("configure", help="Read a JSON payload from stdin and save it.")
    sub.add_parser("status", help="Show what is configured (no secrets).")
    sub.add_parser("remove", help="Delete saved credentials.")
    args = parser.parse_args(argv)

    if args.command == "configure":
        raw = sys.stdin.read()
        try:
            payload = json.loads(raw or "{}")
        except ValueError:
            print("Setup failed: could not read the setup input.")
            return 2
        if not isinstance(payload, dict):
            print("Setup failed: unexpected setup input.")
            return 2
        return run_configure(payload)
    if args.command == "status":
        return run_status()
    if args.command == "remove":
        return run_remove()
    return 2  # pragma: no cover - argparse requires a subcommand


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
