import json
from pathlib import Path

from seatfinder.cache import JsonCache
from seatfinder.config import Config
from seatfinder.http import HttpResponse
from seatfinder.models import City, MovieRef, Show
from seatfinder.providers.district import (
    DistrictProvider,
    _movie_languages,
    _release_date,
    _seat_status,
    _show_datetime_ist,
)

FIXTURES = Path(__file__).parent / "fixtures"


def _provider(tmp_path):
    config = Config(cache_dir=tmp_path)
    return DistrictProvider(config, JsonCache(config, enabled=False))


def _city():
    return City(
        name="Delhi",
        bms_slug="delhi",
        district_city_key="new-delhi",
        lat=28.6,
        lng=77.2,
    )


def _movie():
    return MovieRef(
        title="Avengers: Doomsday",
        district_content_id="176735",
        district_slug="avengers-doomsday",
    )


def test_release_date_accepts_epoch_and_iso():
    assert _release_date("1797465600") == "2026-12-17"
    assert _release_date("2026-12-17") == "2026-12-17"


def test_seat_status_mapping():
    assert _seat_status("0") == "available"
    assert _seat_status("1") == "booked"
    assert _seat_status("1000") == "accessible"
    assert _seat_status("9999") == "unknown"


def test_parses_movie_response(monkeypatch, tmp_path):
    payload = (FIXTURES / "district_movie.json").read_text()
    provider = _provider(tmp_path)

    def fake_get(*args, **kwargs):
        return HttpResponse(
            status_code=200, text=payload, headers={}, url="https://example.test"
        )

    monkeypatch.setattr(provider.client, "get", fake_get)
    result = provider.fetch_shows(_city(), _movie(), "2026-12-17")
    assert result.show_dates == ["2026-12-17", "2026-12-18"]
    assert len(result.shows) == 1
    show = result.shows[0]
    assert show.show_id == "district|1|123|2026-12-17"
    assert show.starts_at == "2026-12-17T21:00+05:30"
    assert show.language == "English"
    assert show.available == 10
    assert show.area_counts[0]["label"] == "PREMIUM"
    assert show.booking_url.endswith("MV176735?fromdate=2026-12-17")


def test_204_is_reported_as_not_open(monkeypatch, tmp_path):
    provider = _provider(tmp_path)

    def fake_get(*args, **kwargs):
        return HttpResponse(
            status_code=204, text="", headers={}, url="https://example.test"
        )

    monkeypatch.setattr(provider.client, "get", fake_get)
    result = provider.fetch_shows(_city(), _movie(), "2026-12-17")
    assert result.shows == []
    assert result.warnings[0].code == "DATE_NOT_OPEN"


def test_parses_seat_layout_and_accessible_status(monkeypatch, tmp_path):
    payload = (FIXTURES / "district_seat.json").read_text()
    provider = _provider(tmp_path)

    def fake_get(*args, **kwargs):
        return HttpResponse(
            status_code=200,
            text="<html></html>",
            headers={},
            url="https://example.test",
        )

    def fake_post(*args, **kwargs):
        return HttpResponse(
            status_code=200, text=payload, headers={}, url="https://example.test"
        )

    monkeypatch.setattr(provider.client, "get", fake_get)
    monkeypatch.setattr(provider.client, "post_json", fake_post)
    show = Show(
        platform="district",
        show_id="district|1|123|2026-12-17",
        movie_title="Test",
        city="Delhi",
        venue_id="1",
        venue_name="Test Cinema",
        screen="AUDI 1",
        starts_at="2026-12-17T21:00+05:30",
        format="2D",
        area_counts=[{"code": "A", "label": "PREMIUM", "price": 500}],
        refs={
            "cinema_id": "1",
            "session_id": "123",
            "provider_id": "335",
            "screen_format": "2D",
            "movie_code": "MOV123",
            "content_id": "176735",
            "date": "2026-12-17",
        },
    )
    seat_map = provider.fetch_seat_map(_city(), _movie(), show)
    assert [seat.number for seat in seat_map.rows[0].seats] == ["1", "2", "3", "4", "6"]
    statuses = [seat.status for seat in seat_map.rows[0].seats]
    assert statuses == ["available", "booked", "available", "accessible", "available"]
    assert seat_map.summary()["available"] == 4


# --------------------------------------------------------------------------- #
# Phase 1.5: UTC showtime parsing + language resolution
# --------------------------------------------------------------------------- #


def test_show_datetime_parsed_as_utc_not_ist():
    # 03:30 with no offset is UTC -> 09:00 IST (matches District's am/pm tags).
    dt = _show_datetime_ist("2026-12-04T03:30")
    assert dt.strftime("%Y-%m-%d %H:%M") == "2026-12-04 09:00"
    # An explicit offset is respected as-is.
    assert _show_datetime_ist("2026-12-04T09:00+05:30").strftime("%H:%M") == "09:00"
    assert _show_datetime_ist("") is None


def test_movie_languages_parsing():
    assert _movie_languages("Tamil") == ["Tamil"]
    assert _movie_languages("Tamil, Telugu") == ["Tamil", "Telugu"]
    assert _movie_languages("Hindi/English") == ["Hindi", "English"]
    assert _movie_languages("") == []


def _payload(sessions):
    return {
        "meta": {"showDates": ["2026-12-04"]},
        "pageData": {
            "nearbyCinemas": [
                {
                    "id": 1,
                    "cinemaInfo": {"name": "Idream Cinemas", "providerId": 335},
                    "sessions": sessions,
                    "extraSessions": [],
                }
            ],
            "farCinemas": [],
        },
    }


def _session(show_time, tags=None, sid="1"):
    return {
        "sid": sid,
        "showTime": show_time,
        "audi": "A1",
        "scrnFmt": "2D",
        "avail": 10,
        "total": 20,
        "tags": tags or [],
        "mid": "M1",
        "areas": [
            {"code": "A", "label": "PREMIUM", "price": 150, "sAvail": 10, "sTotal": 20}
        ],
    }


def _run(provider, monkeypatch, sessions, movie=None, date="2026-12-04"):
    def fake_get(*args, **kwargs):
        return HttpResponse(
            status_code=200,
            text=json.dumps(_payload(sessions)),
            headers={},
            url="https://example.test",
        )

    monkeypatch.setattr(provider.client, "get", fake_get)
    return provider.fetch_shows(_city(), movie or _movie(), date)


def _train():
    return MovieRef(
        title="Train",
        district_content_id="168832",
        district_slug="train",
        language="Tamil",
    )


def test_morning_show_kept_after_utc_fix(monkeypatch, tmp_path):
    # Raw 03:30 (UTC) is a 09:00 IST morning show; it must not read as 03:30.
    result = _run(
        _provider(tmp_path), monkeypatch, [_session("2026-12-04T03:30", ["2d"])]
    )
    assert result.shows[0].starts_at == "2026-12-04T09:00+05:30"


def test_single_language_movie_fills_missing_show_language(monkeypatch, tmp_path):
    result = _run(
        _provider(tmp_path),
        monkeypatch,
        [_session("2026-12-04T03:30", ["2d"])],  # no language tag
        movie=_train(),
    )
    assert result.shows[0].language == "Tamil"  # from single-language movie metadata


def test_multilingual_movie_keeps_language_unknown(monkeypatch, tmp_path):
    movie = MovieRef(
        title="Multi",
        district_content_id="9",
        district_slug="m",
        language="Tamil, Telugu",
    )
    result = _run(
        _provider(tmp_path),
        monkeypatch,
        [_session("2026-12-04T03:30", ["2d"])],
        movie=movie,
    )
    assert result.shows[0].language == ""  # cannot determine per show -> Unknown


def test_session_language_tag_takes_precedence_over_movie(monkeypatch, tmp_path):
    result = _run(
        _provider(tmp_path),
        monkeypatch,
        [_session("2026-12-04T03:30", ["telugu", "2d"])],
        movie=_train(),  # movie is Tamil, but this session is tagged Telugu
    )
    assert result.shows[0].language == "Telugu"


def test_utc_day_boundary_maps_to_requested_ist_date(monkeypatch, tmp_path):
    # 2026-12-03T19:30 UTC == 2026-12-04T01:00 IST -> belongs to the asked date.
    result = _run(
        _provider(tmp_path),
        monkeypatch,
        [_session("2026-12-03T19:30", ["2d"], sid="2")],
    )
    assert len(result.shows) == 1
    assert result.shows[0].starts_at == "2026-12-04T01:00+05:30"
