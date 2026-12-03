"""Offline tests for notification formatting, URL validation and providers.

No real notification is ever sent: the ntfy provider is driven through a fake
HTTP opener, and everything else uses the mock provider.
"""

import urllib.error

import pytest

from seatfinder import notifications as notif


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
        "provider": "bms",
        "booking_url": "https://in.bookmyshow.com/movies/doomsday",
        "checked_at": "2026-12-17T08:30:00+05:30",
    }
    base.update(overrides)
    return notif.MatchInfo(**base)


def test_format_match_notification_contains_required_fields():
    msg = notif.format_match_notification(_info())
    assert msg.title == "Avengers: Doomsday - Seats available!"
    assert "Rakki Cinemas" in msg.body
    assert "Priority #1" in msg.body
    assert "17 December 2026, 9:00 AM" in msg.body
    assert "Tamil" in msg.body
    assert "2 adjacent seats" in msg.body
    assert "₹150 per seat" in msg.body
    assert "BookMyShow" in msg.body
    assert "Seats are not reserved" in msg.body
    assert msg.click_url == "https://in.bookmyshow.com/movies/doomsday"


def test_format_notes_extra_contiguous_seats():
    msg = notif.format_match_notification(_info(available_seats=4))
    assert "4 free together" in msg.body


def test_format_drops_unofficial_booking_link():
    msg = notif.format_match_notification(_info(booking_url="https://evil.example/x"))
    assert msg.click_url is None
    assert "Tap to view the show." not in msg.body


def test_validate_booking_url_accepts_official_https_only():
    assert notif.validate_booking_url("https://in.bookmyshow.com/x")
    assert notif.validate_booking_url("https://www.district.in/movies/x")
    assert notif.validate_booking_url("http://in.bookmyshow.com/x") is None  # not https
    assert notif.validate_booking_url("https://evil.com/x") is None
    assert notif.validate_booking_url("https://bookmyshow.com.evil.com/x") is None
    assert notif.validate_booking_url(None) is None


def test_provider_from_env_returns_null_without_topic():
    provider = notif.provider_from_env({})
    assert provider.configured is False
    assert provider.send(notif.test_message()).status == notif.RESULT_NOT_CONFIGURED


def test_provider_from_env_builds_ntfy():
    provider = notif.provider_from_env(
        {
            "SEATFINDER_NTFY_TOPIC": "my-secret-topic",
            "SEATFINDER_NTFY_SERVER": "https://ntfy.sh",
            "SEATFINDER_NTFY_TOKEN": "tk_secret",
        }
    )
    assert isinstance(provider, notif.NtfyProvider)
    assert provider.configured is True


def test_ntfy_builds_request_with_headers_and_body():
    captured = {}

    def fake_opener(request, timeout):
        captured["url"] = request.full_url
        captured["headers"] = request.headers
        captured["body"] = request.data

        class _Resp:
            status = 200

            def close(self):
                pass

        return _Resp()

    provider = notif.NtfyProvider(
        server="https://ntfy.sh",
        topic="topic1",
        token="tk_secret",
        opener=fake_opener,
    )
    msg = notif.format_match_notification(_info())
    result = provider.send(msg)

    assert result.ok is True
    assert result.status_code == 200
    assert captured["url"] == "https://ntfy.sh/topic1"
    # Authorization carries the token; it must be a Bearer header.
    assert captured["headers"]["Authorization"] == "Bearer tk_secret"
    # The em dash in the title is made header-safe (latin-1).
    captured["headers"]["Title"].encode("latin-1")
    assert captured["headers"]["Click"] == msg.click_url
    # The full UTF-8 content (₹) travels in the body, not the headers.
    assert "₹".encode() in captured["body"]


def test_ntfy_refuses_plain_http_to_remote():
    provider = notif.NtfyProvider(server="http://ntfy.example", topic="t")
    result = provider.send(notif.test_message())
    assert result.ok is False
    assert "HTTPS" in result.detail


def test_ntfy_allows_http_localhost():
    seen = {}

    def fake_opener(request, timeout):
        seen["ok"] = True

        class _Resp:
            status = 200

            def close(self):
                pass

        return _Resp()

    provider = notif.NtfyProvider(
        server="http://localhost:8080", topic="t", opener=fake_opener
    )
    assert provider.send(notif.test_message()).ok is True
    assert seen["ok"] is True


def test_ntfy_reads_retry_after_and_hides_token_on_error():
    def fake_opener(request, timeout):
        raise urllib.error.HTTPError(
            url="https://ntfy.sh/t",
            code=429,
            msg="Too Many Requests",
            hdrs={"Retry-After": "30"},
            fp=None,
        )

    provider = notif.NtfyProvider(
        server="https://ntfy.sh", topic="t", token="tk_secret", opener=fake_opener
    )
    result = provider.send(notif.test_message())
    assert result.ok is False
    assert result.status_code == 429
    assert result.retry_after == 30
    assert "tk_secret" not in result.detail


def test_mock_provider_records_and_can_fail():
    provider = notif.MockNotificationProvider()
    assert provider.send(notif.test_message()).ok is True
    assert len(provider.sent) == 1
    provider.set_failing(True)
    result = provider.send(notif.test_message())
    assert result.ok is False
    assert len(provider.sent) == 1  # a failed send is not recorded as sent


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(pytest.main([__file__, "-q"]))
