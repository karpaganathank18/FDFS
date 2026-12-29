"""Offline tests for the Telegram notification provider and provider selection.

No real notification is ever sent and no network call is ever made: the
Telegram Bot API is driven entirely through a fake HTTP opener that returns
canned JSON, so the suite needs no bot token and never reaches Telegram.
"""

import io
import json
import urllib.error

import pytest

from seatfinder import notifications as notif

TOKEN = "123456:TEST-TOKEN-do-not-use"
CHAT_ID = "987654321"


# --------------------------------------------------------------------------- #
# Fakes
# --------------------------------------------------------------------------- #


class _Resp:
    """A minimal stand-in for an HTTP response object."""

    def __init__(self, body: dict, status: int = 200) -> None:
        self._body = json.dumps(body).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._body

    def close(self) -> None:
        pass


def _ok_opener(capture: dict | None = None):
    """An opener that records the request and returns a Telegram success body."""

    def opener(request, timeout):
        if capture is not None:
            capture["url"] = request.full_url
            capture["headers"] = dict(request.headers)
            capture["payload"] = json.loads(request.data.decode("utf-8"))
            capture["timeout"] = timeout
        return _Resp({"ok": True, "result": {"message_id": 42}})

    return opener


def _http_error(code: int, body: dict, headers: dict | None = None):
    return urllib.error.HTTPError(
        url="https://api.telegram.org/bot<redacted>/sendMessage",
        code=code,
        msg=body.get("description", "error"),
        hdrs=headers or {},
        fp=io.BytesIO(json.dumps(body).encode("utf-8")),
    )


def _info(**overrides):
    base = {
        "movie": "Avengers: Doomsday",
        "theatre": "Rakki Cinemas",
        "priority": 1,
        "starts_at": "2026-12-17T09:00:00+05:30",
        "language": "Tamil",
        "requested_seats": 2,
        "available_seats": 2,
        "price": 150.0,
        "provider": "district",
        "booking_url": "https://www.district.in/movies/doomsday",
        "checked_at": "2026-12-17T08:30:00+05:30",
    }
    base.update(overrides)
    return notif.MatchInfo(**base)


def _provider(**kwargs):
    kwargs.setdefault("bot_token", TOKEN)
    kwargs.setdefault("chat_id", CHAT_ID)
    kwargs.setdefault("min_interval", 0)  # no real sleeping in tests
    return notif.TelegramProvider(**kwargs)


# --------------------------------------------------------------------------- #
# Configuration validation
# --------------------------------------------------------------------------- #


def test_configured_requires_both_token_and_chat():
    assert _provider().configured is True
    assert notif.TelegramProvider(bot_token=TOKEN, chat_id="").configured is False
    assert notif.TelegramProvider(bot_token="", chat_id=CHAT_ID).configured is False
    assert notif.TelegramProvider(bot_token="", chat_id="").configured is False


def test_describe_masks_chat_id_and_never_shows_token():
    text = _provider().describe()
    assert TOKEN not in text
    assert CHAT_ID not in text  # the full chat id is masked
    assert text.endswith("4321")  # only the tail is shown


# --------------------------------------------------------------------------- #
# Successful notification
# --------------------------------------------------------------------------- #


def test_successful_send_builds_sendmessage_request():
    capture: dict = {}
    provider = _provider(opener=_ok_opener(capture))
    message = notif.format_match_notification(_info())

    result = provider.send(message)

    assert result.ok is True
    assert result.status == notif.RESULT_SENT
    assert result.status_code == 200
    # Correct endpoint and method.
    assert capture["url"].startswith("https://api.telegram.org/bot")
    assert capture["url"].endswith("/sendMessage")
    payload = capture["payload"]
    assert payload["chat_id"] == CHAT_ID
    assert payload["parse_mode"] == "HTML"
    # The verified facts appear as labelled lines (not hardcoded examples).
    text = payload["text"]
    assert "Tickets Available" in text
    assert "Movie:</b> Avengers: Doomsday" in text
    assert "Theatre:</b> Rakki Cinemas" in text
    assert "Date:</b> 17 December 2026" in text
    assert "Time:</b> 9:00 AM" in text
    assert "Language:</b> Tamil" in text
    assert "2 adjacent seats" in text
    assert "₹150 per seat" in text
    assert "Provider:</b> District" in text
    assert "Seats are not reserved" in text


def test_successful_send_attaches_book_tickets_button():
    capture: dict = {}
    provider = _provider(opener=_ok_opener(capture))
    provider.send(notif.format_match_notification(_info()))
    button = capture["payload"]["reply_markup"]["inline_keyboard"][0][0]
    assert button["text"] == "Book Tickets"
    assert button["url"] == "https://www.district.in/movies/doomsday"


def test_omits_unavailable_fields():
    capture: dict = {}
    provider = _provider(opener=_ok_opener(capture))
    # No price and unknown language -> those lines are dropped, not guessed.
    provider.send(notif.format_match_notification(_info(price=None, language=None)))
    text = capture["payload"]["text"]
    assert "Price:" not in text
    assert "Language:" not in text
    assert "Movie:</b> Avengers: Doomsday" in text  # the known facts remain


# --------------------------------------------------------------------------- #
# Missing / invalid credentials
# --------------------------------------------------------------------------- #


def test_missing_credentials_never_calls_the_network():
    calls = {"n": 0}

    def opener(request, timeout):
        calls["n"] += 1
        return _Resp({"ok": True})

    provider = notif.TelegramProvider(bot_token="", chat_id="", opener=opener)
    result = provider.send(notif.test_message())
    assert result.status == notif.RESULT_NOT_CONFIGURED
    assert result.ok is False
    assert calls["n"] == 0  # no request attempted without credentials


def test_invalid_credentials_report_failure_without_leaking_token():
    def opener(request, timeout):
        raise _http_error(
            401, {"ok": False, "error_code": 401, "description": "Unauthorized"}
        )

    provider = _provider(opener=opener)
    result = provider.send(notif.test_message())
    assert result.ok is False
    assert result.status_code == 401
    assert "Unauthorized" in result.detail
    assert TOKEN not in result.detail


# --------------------------------------------------------------------------- #
# Network failures
# --------------------------------------------------------------------------- #


def test_network_failure_is_reported_as_failed():
    def opener(request, timeout):
        raise urllib.error.URLError("name resolution failed")

    result = _provider(opener=opener).send(notif.test_message())
    assert result.ok is False
    assert "network error" in result.detail
    assert TOKEN not in result.detail


def test_refuses_plain_http_to_remote():
    provider = _provider(api_base="http://api.telegram.example")
    result = provider.send(notif.test_message())
    assert result.ok is False
    assert "HTTPS" in result.detail


# --------------------------------------------------------------------------- #
# Rate limiting and retries
# --------------------------------------------------------------------------- #


def test_rate_limit_429_captures_retry_after_from_header():
    def opener(request, timeout):
        raise _http_error(
            429,
            {"ok": False, "error_code": 429, "description": "Too Many Requests"},
            headers={"Retry-After": "30"},
        )

    result = _provider(opener=opener).send(notif.test_message())
    assert result.ok is False
    assert result.status_code == 429
    assert result.retry_after == 30
    assert TOKEN not in result.detail


def test_rate_limit_429_reads_retry_after_from_body():
    def opener(request, timeout):
        raise _http_error(
            429,
            {
                "ok": False,
                "error_code": 429,
                "description": "Too Many Requests",
                "parameters": {"retry_after": 12},
            },
        )

    result = _provider(opener=opener).send(notif.test_message())
    assert result.retry_after == 12


def test_throttle_waits_between_sends_to_respect_rate_limit():
    clock = {"t": 0.0}
    slept: list[float] = []
    provider = _provider(
        opener=_ok_opener(),
        min_interval=5.0,
        clock=lambda: clock["t"],
        sleeper=slept.append,
    )

    provider.send(notif.test_message())  # first send: nothing to wait for
    assert slept == []
    clock["t"] = 1.0  # only 1s later, but the limit is 5s
    provider.send(notif.test_message())
    assert slept == [4.0]  # paced to keep 5s between sends


# --------------------------------------------------------------------------- #
# Booking-link validation
# --------------------------------------------------------------------------- #


def test_unofficial_link_produces_no_button():
    capture: dict = {}
    provider = _provider(opener=_ok_opener(capture))
    provider.send(
        notif.format_match_notification(_info(booking_url="https://evil.example/x"))
    )
    assert "reply_markup" not in capture["payload"]


def test_non_https_official_link_produces_no_button():
    capture: dict = {}
    provider = _provider(opener=_ok_opener(capture))
    provider.send(
        notif.format_match_notification(_info(booking_url="http://in.bookmyshow.com/x"))
    )
    assert "reply_markup" not in capture["payload"]


# --------------------------------------------------------------------------- #
# Secret redaction
# --------------------------------------------------------------------------- #


def test_secret_redaction_strips_token_from_any_error():
    def opener(request, timeout):
        raise RuntimeError(f"boom while calling {TOKEN} endpoint")

    result = _provider(opener=opener).send(notif.test_message())
    assert result.ok is False
    assert TOKEN not in result.detail
    assert "***" in result.detail


def test_secret_redaction_strips_encoded_and_bot_url_tokens():
    import urllib.parse

    encoded = urllib.parse.quote(TOKEN, safe="")

    def opener(request, timeout):
        raise RuntimeError(
            f"failed https://api.telegram.org/bot{TOKEN}/sendMessage ({encoded})"
        )

    result = _provider(opener=opener).send(notif.test_message())
    assert result.ok is False
    assert TOKEN not in result.detail
    assert encoded not in result.detail
    assert "/bot***" in result.detail


def test_ntfy_redacts_bearer_header_on_error():
    secret = "tk_super_secret_token"

    def opener(request, timeout):
        raise RuntimeError(f"Authorization: Bearer {secret} failed")

    provider = notif.NtfyProvider(
        server="https://ntfy.sh", topic="topic1", token=secret, opener=opener
    )
    result = provider.send(notif.test_message())
    assert result.ok is False
    assert secret not in result.detail
    assert "Bearer ***" in result.detail


# --------------------------------------------------------------------------- #
# Provider selection (SEATFINDER_NOTIFIER) and ntfy compatibility
# --------------------------------------------------------------------------- #


def _tg_env():
    return {
        "SEATFINDER_TELEGRAM_BOT_TOKEN": TOKEN,
        "SEATFINDER_TELEGRAM_CHAT_ID": CHAT_ID,
    }


def _ntfy_env():
    return {"SEATFINDER_NTFY_TOPIC": "secret-topic"}


def test_selection_explicit_telegram():
    env = {**_tg_env(), "SEATFINDER_NOTIFIER": "telegram"}
    provider = notif.provider_from_env(env)
    assert isinstance(provider, notif.TelegramProvider)
    assert provider.configured is True
    assert notif.selected_provider_name(env) == notif.PROVIDER_TELEGRAM


def test_selection_explicit_ntfy():
    env = {**_ntfy_env(), "SEATFINDER_NOTIFIER": "ntfy"}
    provider = notif.provider_from_env(env)
    assert isinstance(provider, notif.NtfyProvider)
    assert provider.configured is True


def test_selection_disabled_returns_null_even_when_configured():
    env = {**_tg_env(), **_ntfy_env(), "SEATFINDER_NOTIFIER": "disabled"}
    assert isinstance(notif.provider_from_env(env), notif.NullProvider)
    assert notif.selected_provider_name(env) == notif.PROVIDER_DISABLED


def test_autodetect_prefers_configured_telegram():
    env = {**_tg_env(), **_ntfy_env()}  # both set, nothing selected
    assert isinstance(notif.provider_from_env(env), notif.TelegramProvider)


def test_autodetect_falls_back_to_ntfy_then_null():
    assert isinstance(notif.provider_from_env(_ntfy_env()), notif.NtfyProvider)
    assert isinstance(notif.provider_from_env({}), notif.NullProvider)


def test_build_provider_shows_incomplete_telegram_rather_than_null():
    provider = notif.build_provider("telegram", {})
    assert isinstance(provider, notif.TelegramProvider)
    assert provider.configured is False
    assert "incomplete" in provider.describe().lower()


def test_validate_confirms_token_and_returns_username():
    def opener(request, timeout):
        assert request.full_url.endswith("/getMe")
        return _Resp({"ok": True, "result": {"username": "fdfs_bot"}})

    result = _provider(opener=opener).validate()
    assert result.ok is True
    assert result.detail == "fdfs_bot"


def test_validate_rejects_bad_token_without_leaking_it():
    def opener(request, timeout):
        raise _http_error(401, {"ok": False, "description": "Unauthorized"})

    result = _provider(opener=opener).validate()
    assert result.ok is False
    assert result.status_code == 401
    assert TOKEN not in result.detail


def test_ntfy_still_delivers_after_telegram_added():
    """Existing ntfy integration keeps working unchanged."""
    seen = {}

    def fake_opener(request, timeout):
        seen["url"] = request.full_url

        class _R:
            status = 200

            def close(self):
                pass

        return _R()

    provider = notif.NtfyProvider(
        server="https://ntfy.sh", topic="topic1", opener=fake_opener
    )
    result = provider.send(notif.format_match_notification(_info()))
    assert result.ok is True
    assert seen["url"] == "https://ntfy.sh/topic1"


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
