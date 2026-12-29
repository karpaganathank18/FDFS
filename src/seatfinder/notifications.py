"""Mobile notifications: a small provider interface plus an ntfy integration.

The worker never talks to a notification service directly. It builds a
:class:`NotificationMessage` and hands it to a :class:`NotificationProvider`.
That indirection means:

* **ntfy** is the first real provider, but another (email, Pushover, ...) can be
  added later by writing one more class with a ``send`` method.
* Tests use :class:`MockNotificationProvider`, so the suite never sends a real
  push and needs no credentials.
* When nothing is configured, :class:`NullProvider` reports "not configured"
  and monitoring still works and still stores results.

Security notes:

* The ntfy access token is read from the environment (``SEATFINDER_NTFY_TOKEN``)
  and only ever placed in the ``Authorization`` header. It is never written to
  the database, the activity log, the UI or an error string.
* Remote delivery is HTTPS-only (plain HTTP is allowed only for a localhost
  server, for people self-hosting ntfy on their own machine).
* A booking link is validated against the real booking hosts before it is put
  in a notification, so a notification can never carry a fabricated deep link.
"""

from __future__ import annotations

import html
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import urlparse

DEFAULT_NTFY_SERVER = "https://ntfy.sh"
DEFAULT_TELEGRAM_API = "https://api.telegram.org"

# Telegram allows roughly one message per second to the same chat. We pace our
# own sends to stay comfortably under that, so a burst of matches never trips
# the "Too Many Requests" (429) limit.
TELEGRAM_MIN_INTERVAL_SECONDS = 1.0

# Hosts a booking link is allowed to point at. A link to anything else is
# dropped rather than shown, so a notification never links somewhere unexpected.
_OFFICIAL_BOOKING_HOSTS = ("bookmyshow.com", "district.in")

_PROVIDER_LABEL = {"bms": "BookMyShow", "district": "District"}

# Names used to choose a provider (the SEATFINDER_NOTIFIER value and the UI).
PROVIDER_TELEGRAM = "telegram"
PROVIDER_NTFY = "ntfy"
PROVIDER_DISABLED = "disabled"
# Values that all mean "send nothing".
_DISABLED_ALIASES = frozenset({"disabled", "none", "off", "no", "false", "0"})

# Fixed wording for a confirmed-match notification (rich providers only).
TELEGRAM_MATCH_HEADING = "🎟 FDFS — Tickets Available!"
MATCH_FOOTER = "Availability may change. Seats are not reserved."
BOOK_BUTTON_TEXT = "Book Tickets"

# Status strings returned to callers (and used by the UI).
RESULT_SENT = "sent"
RESULT_FAILED = "failed"
RESULT_NOT_CONFIGURED = "not_configured"


@dataclass(slots=True)
class NotificationResult:
    """Outcome of one delivery attempt.

    ``ok`` means the notification service *accepted* the request (a 2xx HTTP
    response). That is not a guarantee it reached the phone, only that it was
    handed off successfully.
    """

    status: str
    ok: bool
    detail: str = ""
    status_code: int | None = None
    retry_after: int | None = None

    @property
    def accepted(self) -> bool:
        return self.ok


@dataclass(slots=True)
class NotificationMessage:
    """A provider-agnostic message ready to send.

    ``title`` and ``body`` are the plain form every provider understands; ntfy
    uses them unchanged. The optional ``heading`` / ``fields`` / ``footer`` /
    ``button_text`` carry the same facts in a structured form that a *rich*
    provider (Telegram) can lay out as labelled lines with a tappable button.
    A provider that does not understand them simply falls back to title + body,
    so adding these never affects ntfy.
    """

    title: str
    body: str
    click_url: str | None = None
    priority: str = "default"
    tags: list[str] = field(default_factory=list)
    heading: str | None = None
    fields: list[tuple[str, str]] = field(default_factory=list)
    footer: str | None = None
    button_text: str | None = None

    def to_payload(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "body": self.body,
            "click_url": self.click_url,
            "priority": self.priority,
            "tags": list(self.tags),
            "heading": self.heading,
            "fields": [[label, value] for label, value in self.fields],
            "footer": self.footer,
            "button_text": self.button_text,
        }

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> NotificationMessage:
        return cls(
            title=payload.get("title", ""),
            body=payload.get("body", ""),
            click_url=payload.get("click_url"),
            priority=payload.get("priority", "default"),
            tags=list(payload.get("tags") or []),
            heading=payload.get("heading"),
            fields=[(str(p[0]), str(p[1])) for p in payload.get("fields") or []],
            footer=payload.get("footer"),
            button_text=payload.get("button_text"),
        )


# --------------------------------------------------------------------------- #
# Provider interface and implementations
# --------------------------------------------------------------------------- #


class NotificationProvider:
    """Base interface. A provider knows if it is configured and how to send."""

    name = "base"

    @property
    def configured(self) -> bool:  # pragma: no cover - overridden
        return False

    def describe(self) -> str:  # pragma: no cover - overridden
        return self.name

    def send(self, message: NotificationMessage) -> NotificationResult:
        raise NotImplementedError


class NullProvider(NotificationProvider):
    """Used when no notification service is configured."""

    name = "none"

    @property
    def configured(self) -> bool:
        return False

    def describe(self) -> str:
        return "No notification service configured"

    def send(self, message: NotificationMessage) -> NotificationResult:
        return NotificationResult(
            status=RESULT_NOT_CONFIGURED,
            ok=False,
            detail="No notification service configured.",
        )


class MockNotificationProvider(NotificationProvider):
    """In-memory provider for tests: records messages, never hits the network."""

    name = "mock"

    def __init__(self, *, fail: bool = False, configured: bool = True) -> None:
        self._fail = fail
        self._configured = configured
        self.sent: list[NotificationMessage] = []
        self.attempts = 0

    @property
    def configured(self) -> bool:
        return self._configured

    def describe(self) -> str:
        return "Mock provider (testing)"

    def set_failing(self, failing: bool) -> None:
        self._fail = failing

    def send(self, message: NotificationMessage) -> NotificationResult:
        self.attempts += 1
        if not self._configured:
            return NotificationResult(RESULT_NOT_CONFIGURED, ok=False)
        if self._fail:
            return NotificationResult(
                RESULT_FAILED, ok=False, detail="mock failure", status_code=500
            )
        self.sent.append(message)
        return NotificationResult(RESULT_SENT, ok=True, status_code=200)


# Type of the injectable HTTP opener: (request, timeout) -> response-like.
Opener = Callable[[urllib.request.Request, float], Any]


class NtfyProvider(NotificationProvider):
    """Publish notifications to an ntfy topic over its HTTP interface.

    See https://docs.ntfy.sh/publish/ . Publishing is a single POST to
    ``<server>/<topic>`` with the message in the body and extras (title, click
    link, tags, priority) in headers.
    """

    name = "ntfy"

    def __init__(
        self,
        *,
        server: str,
        topic: str,
        token: str | None = None,
        timeout: float = 10.0,
        opener: Opener | None = None,
    ) -> None:
        self.server = (server or DEFAULT_NTFY_SERVER).rstrip("/")
        self.topic = (topic or "").strip()
        self._token = (token or "").strip() or None
        self.timeout = timeout
        self._opener = opener or _default_opener

    @property
    def configured(self) -> bool:
        return bool(self.server and self.topic)

    def describe(self) -> str:
        # The topic name is shown (the user chose it); the token never is.
        return (
            f"ntfy · {self.server}/{self.topic}"
            if self.configured
            else "ntfy (incomplete)"
        )

    @property
    def url(self) -> str:
        return f"{self.server}/{self.topic}"

    def _require_https(self) -> str | None:
        parsed = urlparse(self.server)
        host = (parsed.hostname or "").lower()
        if parsed.scheme == "https":
            return None
        if parsed.scheme == "http" and host in {"localhost", "127.0.0.1", "::1"}:
            return None
        return "Refusing to send over plain HTTP to a remote server (use HTTPS)."

    def send(self, message: NotificationMessage) -> NotificationResult:
        if not self.configured:
            return NotificationResult(RESULT_NOT_CONFIGURED, ok=False)
        https_error = self._require_https()
        if https_error:
            return NotificationResult(RESULT_FAILED, ok=False, detail=https_error)

        headers: dict[str, str] = {"Content-Type": "text/plain; charset=utf-8"}
        title = _ascii_header(message.title)
        if title:
            headers["Title"] = title
        if message.click_url:
            headers["Click"] = message.click_url
        if message.tags:
            headers["Tags"] = ",".join(_ascii_header(t) for t in message.tags if t)
        if message.priority and message.priority != "default":
            headers["Priority"] = message.priority
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"

        request = urllib.request.Request(
            self.url,
            data=message.body.encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            response = self._opener(request, self.timeout)
            code = getattr(response, "status", None) or getattr(response, "code", 200)
            if hasattr(response, "close"):
                response.close()
            return NotificationResult(RESULT_SENT, ok=True, status_code=int(code))
        except urllib.error.HTTPError as exc:
            retry_after = _retry_after(exc)
            detail = self._sanitize(f"HTTP {exc.code} from notification service")
            return NotificationResult(
                RESULT_FAILED,
                ok=False,
                detail=detail,
                status_code=exc.code,
                retry_after=retry_after,
            )
        except urllib.error.URLError as exc:
            return NotificationResult(
                RESULT_FAILED,
                ok=False,
                detail=self._sanitize(f"network error: {exc.reason}"),
            )
        except Exception as exc:  # noqa: BLE001 - never let a send crash the worker
            return NotificationResult(
                RESULT_FAILED,
                ok=False,
                detail=self._sanitize(f"unexpected error: {exc}"),
            )

    def _sanitize(self, text: str) -> str:
        """Remove the token from any string before it is shown or stored."""
        safe = text or ""
        if self._token:
            safe = safe.replace(self._token, "***")
            encoded = urllib.parse.quote(self._token, safe="")
            if encoded:
                safe = safe.replace(encoded, "***")
        safe = re.sub(r"(?i)(Bearer\s+)\S+", r"\1***", safe)
        return safe[:300]


def _default_opener(request: urllib.request.Request, timeout: float) -> Any:
    return urllib.request.urlopen(request, timeout=timeout)


def _retry_after(exc: urllib.error.HTTPError) -> int | None:
    try:
        value = exc.headers.get("Retry-After") if exc.headers else None
    except Exception:  # noqa: BLE001
        return None
    if not value:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _ascii_header(value: str) -> str:
    """Make a header value safe for HTTP (latin-1), keeping it readable.

    HTTP headers cannot carry arbitrary Unicode, so a few common symbols are
    swapped for ASCII and anything else outside latin-1 is dropped. The full
    Unicode text still goes in the notification body.
    """
    swaps = {"—": "-", "–": "-", "·": "-", "₹": "Rs ", "’": "'", "“": '"', "”": '"'}
    for src, dst in swaps.items():
        value = value.replace(src, dst)
    return value.encode("latin-1", "ignore").decode("latin-1").strip()


# Clock/sleeper types for the Telegram rate limiter (injectable for tests).
Clock = Callable[[], float]
Sleeper = Callable[[float], None]


class TelegramProvider(NotificationProvider):
    """Send notifications through the official Telegram Bot API.

    Delivery is a single ``POST`` to
    ``https://api.telegram.org/bot<token>/sendMessage`` with a JSON body
    (see https://core.telegram.org/bots/api#sendmessage). The message text is
    sent as HTML and, when a valid official booking link is present, an inline
    "Book Tickets" button is attached via ``reply_markup``.

    Security:

    * The bot token comes from the environment and only ever goes into the
      request URL that is sent to Telegram. It is never logged, never returned
      in an error string and never shown in the UI. :meth:`_sanitize` strips it
      out of every message before it leaves this class, and :meth:`describe`
      shows only a masked tail of the chat id, never the token.
    * Delivery is HTTPS-only for a remote host (plain HTTP is allowed solely for
      a localhost test server).
    """

    name = PROVIDER_TELEGRAM

    def __init__(
        self,
        *,
        bot_token: str,
        chat_id: str,
        api_base: str = DEFAULT_TELEGRAM_API,
        timeout: float = 10.0,
        opener: Opener | None = None,
        min_interval: float = TELEGRAM_MIN_INTERVAL_SECONDS,
        clock: Clock = time.monotonic,
        sleeper: Sleeper = time.sleep,
    ) -> None:
        self._token = (bot_token or "").strip()
        self.chat_id = (chat_id or "").strip()
        self.api_base = (api_base or DEFAULT_TELEGRAM_API).strip().rstrip("/")
        self.timeout = timeout
        self._opener = opener or _default_opener
        self._min_interval = max(0.0, min_interval)
        self._clock = clock
        self._sleeper = sleeper
        self._last_send: float | None = None

    @property
    def configured(self) -> bool:
        return bool(self._token and self.chat_id)

    def describe(self) -> str:
        # The token is never shown; only a masked tail of the chat id is.
        if not self.configured:
            return "Telegram (incomplete)"
        return f"Telegram · chat {_mask_chat_id(self.chat_id)}"

    def _api_url(self, method: str) -> str:
        """A Bot API endpoint URL. Contains the token — never log this."""
        return f"{self.api_base}/bot{self._token}/{method}"

    @property
    def _send_url(self) -> str:
        return self._api_url("sendMessage")

    def validate(self) -> NotificationResult:
        """Confirm the bot token is accepted by Telegram (a ``getMe`` call).

        Returns a result whose ``detail`` is the bot's username on success. The
        token is never placed in the detail, so this is safe to show the user.
        Used by setup to verify a token before it is saved.
        """
        if not self.configured:
            return NotificationResult(
                RESULT_NOT_CONFIGURED,
                ok=False,
                detail="Telegram bot token and chat ID are not set.",
            )
        https_error = self._require_https()
        if https_error:
            return NotificationResult(RESULT_FAILED, ok=False, detail=https_error)
        request = urllib.request.Request(self._api_url("getMe"), method="GET")
        try:
            response = self._opener(request, self.timeout)
            body = _read_json(response)
            code = getattr(response, "status", None) or getattr(response, "code", 200)
            if hasattr(response, "close"):
                response.close()
            if body.get("ok") is True:
                username = str((body.get("result") or {}).get("username") or "bot")
                return NotificationResult(
                    RESULT_SENT, ok=True, status_code=int(code), detail=username
                )
            return NotificationResult(
                RESULT_FAILED,
                ok=False,
                detail=self._sanitize(self._describe_api_error(int(code), body)),
                status_code=int(code),
            )
        except urllib.error.HTTPError as exc:
            body = _read_json(exc)
            return NotificationResult(
                RESULT_FAILED,
                ok=False,
                detail=self._sanitize(self._describe_api_error(exc.code, body)),
                status_code=exc.code,
            )
        except urllib.error.URLError as exc:
            return NotificationResult(
                RESULT_FAILED,
                ok=False,
                detail=self._sanitize(f"network error: {exc.reason}"),
            )
        except Exception as exc:  # noqa: BLE001 - validation must never crash
            return NotificationResult(
                RESULT_FAILED,
                ok=False,
                detail=self._sanitize(f"unexpected error: {exc}"),
            )

    def _require_https(self) -> str | None:
        parsed = urlparse(self.api_base)
        host = (parsed.hostname or "").lower()
        if parsed.scheme == "https":
            return None
        if parsed.scheme == "http" and host in {"localhost", "127.0.0.1", "::1"}:
            return None
        return "Refusing to send over plain HTTP to a remote server (use HTTPS)."

    def send(self, message: NotificationMessage) -> NotificationResult:
        if not self.configured:
            return NotificationResult(
                RESULT_NOT_CONFIGURED,
                ok=False,
                detail="Telegram bot token and chat ID are not set.",
            )
        https_error = self._require_https()
        if https_error:
            return NotificationResult(RESULT_FAILED, ok=False, detail=https_error)

        self._throttle()
        data = json.dumps(self._build_payload(message)).encode("utf-8")
        request = urllib.request.Request(
            self._send_url,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            response = self._opener(request, self.timeout)
            body = _read_json(response)
            code = getattr(response, "status", None) or getattr(response, "code", 200)
            if hasattr(response, "close"):
                response.close()
            return self._interpret(int(code), body)
        except urllib.error.HTTPError as exc:
            body = _read_json(exc)
            retry_after = _telegram_retry_after(exc, body)
            detail = self._describe_api_error(exc.code, body)
            return NotificationResult(
                RESULT_FAILED,
                ok=False,
                detail=self._sanitize(detail),
                status_code=exc.code,
                retry_after=retry_after,
            )
        except urllib.error.URLError as exc:
            return NotificationResult(
                RESULT_FAILED,
                ok=False,
                detail=self._sanitize(f"network error: {exc.reason}"),
            )
        except Exception as exc:  # noqa: BLE001 - never let a send crash the worker
            return NotificationResult(
                RESULT_FAILED,
                ok=False,
                detail=self._sanitize(f"unexpected error: {exc}"),
            )

    def _interpret(self, code: int, body: dict[str, Any]) -> NotificationResult:
        """Turn a parsed Telegram response into a result.

        Telegram answers 2xx with ``{"ok": true, ...}`` on success and
        ``{"ok": false, "description": ...}`` otherwise, so we trust the ``ok``
        flag rather than the HTTP status alone.
        """
        if body.get("ok") is True:
            return NotificationResult(RESULT_SENT, ok=True, status_code=code)
        retry_after = _telegram_retry_after(None, body)
        detail = body.get("description") or "Telegram rejected the message"
        return NotificationResult(
            RESULT_FAILED,
            ok=False,
            detail=self._sanitize(str(detail)),
            status_code=code,
            retry_after=retry_after,
        )

    def _throttle(self) -> None:
        """Pace sends to respect Telegram's per-chat rate limit."""
        if self._min_interval <= 0:
            return
        now = self._clock()
        if self._last_send is not None:
            wait = self._min_interval - (now - self._last_send)
            if wait > 0:
                self._sleeper(wait)
                now = self._clock()
        self._last_send = now

    def _build_payload(self, message: NotificationMessage) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "chat_id": self.chat_id,
            "text": _render_telegram_text(message),
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        # Re-validate the link here too, so a bad URL can never become a button.
        url = validate_booking_url(message.click_url)
        if url:
            label = message.button_text or "Open"
            payload["reply_markup"] = {
                "inline_keyboard": [[{"text": label, "url": url}]]
            }
        return payload

    def _describe_api_error(self, code: int, body: dict[str, Any]) -> str:
        description = str(body.get("description") or "").strip()
        if description:
            return f"Telegram API error {code}: {description}"
        return f"Telegram API error {code}"

    def _sanitize(self, text: str) -> str:
        """Remove the token (and anything carrying it) before it is shown."""
        safe = text or ""
        if self._token:
            safe = safe.replace(self._token, "***")
            encoded = urllib.parse.quote(self._token, safe="")
            if encoded:
                safe = safe.replace(encoded, "***")
        safe = re.sub(r"/bot[^/\s]+", "/bot***", safe)
        return safe[:300]


def mask_chat_id(chat_id: str) -> str:
    """Show only the last 4 characters of the chat id (e.g. ``******7890``)."""
    text = str(chat_id)
    if len(text) <= 4:
        return "*" * len(text)
    return "*" * (len(text) - 4) + text[-4:]


# Backwards-compatible private alias (kept for existing internal callers).
_mask_chat_id = mask_chat_id


def _render_telegram_text(message: NotificationMessage) -> str:
    """Build the HTML body Telegram displays.

    Every dynamic value is HTML-escaped so a theatre or movie name can never
    break the markup. Rich messages use the structured fields; a plain message
    (the test notification) falls back to heading/title + body.
    """
    if message.fields:
        lines: list[str] = []
        if message.heading:
            lines.append(f"<b>{html.escape(message.heading)}</b>")
            lines.append("")
        for label, value in message.fields:
            lines.append(f"<b>{html.escape(str(label))}:</b> {html.escape(str(value))}")
        if message.footer:
            lines.append("")
            lines.append(html.escape(message.footer))
        return "\n".join(lines)

    parts: list[str] = []
    heading = message.heading or message.title
    if heading:
        parts.append(f"<b>{html.escape(heading)}</b>")
    if message.body:
        parts.append(html.escape(message.body))
    return "\n\n".join(parts)


def _read_json(response: Any) -> dict[str, Any]:
    """Read and JSON-decode a response/error body, tolerating anything odd."""
    try:
        raw = response.read()
    except Exception:  # noqa: BLE001 - a missing/garbled body is not fatal
        return {}
    if not raw:
        return {}
    try:
        decoded = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
    except (ValueError, TypeError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


def _telegram_retry_after(
    exc: urllib.error.HTTPError | None, body: dict[str, Any]
) -> int | None:
    """Seconds to wait before retrying, from the header or the JSON body."""
    if exc is not None:
        try:
            header = exc.headers.get("Retry-After") if exc.headers else None
        except Exception:  # noqa: BLE001
            header = None
        if header:
            try:
                return int(header)
            except (TypeError, ValueError):
                pass
    params = body.get("parameters") if isinstance(body, dict) else None
    if isinstance(params, dict):
        try:
            return int(params.get("retry_after"))
        except (TypeError, ValueError):
            return None
    return None


# --------------------------------------------------------------------------- #
# Factory
# --------------------------------------------------------------------------- #


def _ntfy_from_env(source: dict[str, str]) -> NtfyProvider:
    """Build an ntfy provider from the environment (may be incomplete).

    * ``SEATFINDER_NTFY_TOPIC`` (required for ntfy)
    * ``SEATFINDER_NTFY_SERVER`` (optional, defaults to https://ntfy.sh)
    * ``SEATFINDER_NTFY_TOKEN``  (optional access token)
    """
    server = (source.get("SEATFINDER_NTFY_SERVER") or DEFAULT_NTFY_SERVER).strip()
    topic = (source.get("SEATFINDER_NTFY_TOPIC") or "").strip()
    token = (source.get("SEATFINDER_NTFY_TOKEN") or "").strip() or None
    return NtfyProvider(server=server, topic=topic, token=token)


def _telegram_from_env(source: dict[str, str]) -> TelegramProvider:
    """Build a Telegram provider from the environment (may be incomplete).

    * ``SEATFINDER_TELEGRAM_BOT_TOKEN`` (required)
    * ``SEATFINDER_TELEGRAM_CHAT_ID``   (required)
    * ``SEATFINDER_TELEGRAM_API_BASE``  (optional, defaults to Telegram's API)
    """
    token = (source.get("SEATFINDER_TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = (source.get("SEATFINDER_TELEGRAM_CHAT_ID") or "").strip()
    api_base = (
        source.get("SEATFINDER_TELEGRAM_API_BASE") or DEFAULT_TELEGRAM_API
    ).strip()
    return TelegramProvider(bot_token=token, chat_id=chat_id, api_base=api_base)


def build_provider(
    name: str, env: dict[str, str] | None = None
) -> NotificationProvider:
    """Build one named provider from the environment, whatever its config state.

    Used by the settings UI so it can show each provider's status and run a test
    through it. Unlike :func:`provider_from_env` this does not fall back to
    :class:`NullProvider` for an incomplete provider, so "Telegram (incomplete)"
    can be shown instead of silently looking disabled.
    """
    source = env if env is not None else os.environ
    key = (name or "").strip().lower()
    if key == PROVIDER_TELEGRAM:
        return _telegram_from_env(source)
    if key == PROVIDER_NTFY:
        return _ntfy_from_env(source)
    return NullProvider()


def selected_provider_name(env: dict[str, str] | None = None) -> str:
    """Return which provider is active: ``telegram``, ``ntfy`` or ``disabled``.

    ``SEATFINDER_NOTIFIER`` chooses explicitly. When it is unset we auto-detect:
    a fully configured Telegram wins, then a configured ntfy, else disabled.
    """
    source = env if env is not None else os.environ
    choice = (source.get("SEATFINDER_NOTIFIER") or "").strip().lower()
    if choice in _DISABLED_ALIASES:
        return PROVIDER_DISABLED
    if choice in (PROVIDER_TELEGRAM, PROVIDER_NTFY):
        return choice
    if _telegram_from_env(source).configured:
        return PROVIDER_TELEGRAM
    if _ntfy_from_env(source).configured:
        return PROVIDER_NTFY
    return PROVIDER_DISABLED


def provider_kind(provider: NotificationProvider) -> str:
    """Map a provider instance to a selection name (for the UI radio)."""
    if isinstance(provider, TelegramProvider):
        return PROVIDER_TELEGRAM
    if isinstance(provider, NtfyProvider):
        return PROVIDER_NTFY
    if isinstance(provider, NullProvider):
        return PROVIDER_DISABLED
    return ""


def provider_from_env(env: dict[str, str] | None = None) -> NotificationProvider:
    """Build the active provider from environment variables.

    The worker and the app both call this, so the single ``SEATFINDER_NOTIFIER``
    setting (plus auto-detection) decides which service actually delivers:

    * ``telegram`` / ``ntfy`` select that provider explicitly.
    * ``disabled`` (or ``none`` / ``off``) turns notifications off.
    * unset auto-detects — a configured Telegram, then a configured ntfy.

    Returns a :class:`NullProvider` when nothing is configured, so the app keeps
    working (and still stores results) without any configuration.
    """
    source = env if env is not None else os.environ
    name = selected_provider_name(source)
    if name == PROVIDER_TELEGRAM:
        return _telegram_from_env(source)
    if name == PROVIDER_NTFY:
        return _ntfy_from_env(source)
    return NullProvider()


# --------------------------------------------------------------------------- #
# Booking URL validation
# --------------------------------------------------------------------------- #


def validate_booking_url(url: str | None) -> str | None:
    """Return the URL only if it is an https link to an official booking host.

    Anything else (http, a different host, a malformed value) returns ``None``
    so the notification simply omits the link instead of showing a bad one.
    """
    if not url:
        return None
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if parsed.scheme != "https":
        return None
    host = (parsed.hostname or "").lower()
    for official in _OFFICIAL_BOOKING_HOSTS:
        if host == official or host.endswith("." + official):
            return url
    return None


# --------------------------------------------------------------------------- #
# Notification content
# --------------------------------------------------------------------------- #


@dataclass(slots=True)
class MatchInfo:
    """The facts a match notification needs. Built by the monitor from a check."""

    movie: str
    theatre: str
    priority: int | None
    starts_at: str  # ISO 8601 with IST offset
    language: str | None
    requested_seats: int
    available_seats: int
    price: float | None
    provider: str  # "bms" / "district"
    booking_url: str | None
    checked_at: str  # ISO 8601 with IST offset


def _format_show_datetime(starts_at: str) -> str:
    """'2026-12-17T09:00+05:30' -> '17 December 2026, 9:00 AM' (no %-I needed)."""
    try:
        parsed = datetime.fromisoformat(starts_at)
    except (ValueError, TypeError):
        return starts_at
    hour = parsed.hour % 12 or 12
    meridiem = "AM" if parsed.hour < 12 else "PM"
    return f"{parsed.strftime('%d %B %Y')}, {hour}:{parsed.strftime('%M')} {meridiem}"


def _format_show_date(starts_at: str) -> str:
    """'2026-12-17T09:00+05:30' -> '17 December 2026'."""
    try:
        parsed = datetime.fromisoformat(starts_at)
    except (ValueError, TypeError):
        return starts_at
    return parsed.strftime("%d %B %Y")


def _format_show_time(starts_at: str) -> str:
    """'2026-12-17T09:00+05:30' -> '9:00 AM' (empty if unparseable)."""
    try:
        parsed = datetime.fromisoformat(starts_at)
    except (ValueError, TypeError):
        return ""
    hour = parsed.hour % 12 or 12
    meridiem = "AM" if parsed.hour < 12 else "PM"
    return f"{hour}:{parsed.strftime('%M')} {meridiem}"


def _format_check_time(checked_at: str) -> str:
    try:
        parsed = datetime.fromisoformat(checked_at)
    except (ValueError, TypeError):
        return checked_at
    hour = parsed.hour % 12 or 12
    meridiem = "AM" if parsed.hour < 12 else "PM"
    return (
        f"{parsed.strftime('%d %b %Y')}, {hour}:{parsed.strftime('%M')} {meridiem} IST"
    )


def _match_fields(
    info: MatchInfo, seat_bit: str, *, higher_priority: bool = False
) -> list[tuple[str, str]]:
    """Ordered label/value lines for a rich (Telegram) match notification.

    Fields that are not verified are omitted rather than guessed, so the
    notification only ever states facts the search actually confirmed.
    """
    provider_label = _PROVIDER_LABEL.get(info.provider, info.provider)
    fields: list[tuple[str, str]] = []
    if higher_priority:
        fields.append(("Update", "A higher-priority theatre is now available"))
    fields.extend(
        [
            ("Movie", info.movie),
            ("Theatre", info.theatre),
            ("Date", _format_show_date(info.starts_at)),
        ]
    )
    show_time = _format_show_time(info.starts_at)
    if show_time:
        fields.append(("Time", show_time))
    language = (info.language or "").strip()
    if language:
        fields.append(("Language", language))
    fields.append(("Seats", seat_bit))
    if isinstance(info.price, (int, float)):
        fields.append(("Price", f"₹{info.price:.0f} per seat"))
    fields.append(("Provider", provider_label))
    return fields


def format_match_notification(
    info: MatchInfo, *, higher_priority: bool = False
) -> NotificationMessage:
    """Build the title and body for a confirmed-match notification.

    The booking link is validated first; if it is not an official https link it
    is omitted rather than shown. When ``higher_priority`` is set (priority
    notification mode), a short note calls out that a higher-priority theatre is
    now available.
    """
    provider_label = _PROVIDER_LABEL.get(info.provider, info.provider)
    title = f"{info.movie} - Seats available!"

    lines: list[str] = []
    if higher_priority:
        lines.append("A higher-priority theatre is now available.")
    theatre_line = info.theatre
    if info.priority:
        theatre_line += f"  (Priority #{info.priority})"
    lines.append(theatre_line)
    lines.append(_format_show_datetime(info.starts_at))

    language = (info.language or "").strip() or "Language unverified"
    seat_bit = f"{info.requested_seats} adjacent seats"
    if info.available_seats > info.requested_seats:
        seat_bit += f" ({info.available_seats} free together)"
    lines.append(f"{language} · {seat_bit}")

    if isinstance(info.price, (int, float)):
        lines.append(f"₹{info.price:.0f} per seat")
    lines.append(provider_label)
    lines.append("")

    valid_url = validate_booking_url(info.booking_url)
    if valid_url:
        lines.append("Tap to view the show.")
    lines.append(MATCH_FOOTER)
    lines.append(f"Checked {_format_check_time(info.checked_at)}.")

    return NotificationMessage(
        title=title,
        body="\n".join(lines),
        click_url=valid_url,
        priority="high",
        tags=["movie_camera", "ticket"],
        heading=TELEGRAM_MATCH_HEADING,
        fields=_match_fields(info, seat_bit, higher_priority=higher_priority),
        footer=MATCH_FOOTER,
        button_text=BOOK_BUTTON_TEXT,
    )


def test_message() -> NotificationMessage:
    """A harmless message for the 'Send test notification' action."""
    return NotificationMessage(
        title="SeatFinder test",
        body=(
            "This is a test notification from SeatFinder.\n"
            "If you can read this on your phone, alerts are set up correctly."
        ),
        priority="default",
        tags=["bell"],
    )
