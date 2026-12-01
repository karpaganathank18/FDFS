"""Offline tests for SeatService movie discovery and signature compatibility.

These stub the providers (no network) and assert the merge, de-duplication,
limit forwarding, partial-failure handling and provider-ID preservation, plus
the backwards-compatible ``search_movies`` signature that the Refresh bug was
about.
"""

import inspect

from seatfinder.config import Config
from seatfinder.errors import BlockedError
from seatfinder.models import City
from seatfinder.service import SeatService


def _service():
    return SeatService(Config(), platform="both")


def _city():
    return City(
        name="Chennai",
        bms_slug="chennai",
        district_city_key="chennai",
        lat=13.0827,
        lng=80.2707,
    )


def _stub(
    service, bms_results=None, district_results=None, *, bms_exc=None, district_exc=None
):
    calls = {}

    def make(name, results, exc):
        def fn(city, query, *, limit=10):
            calls[name] = {"query": query, "limit": limit}
            if exc:
                raise exc
            return results or []

        return fn

    service.providers["bms"].search_movies = make("bms", bms_results, bms_exc)
    service.providers["district"].search_movies = make(
        "district", district_results, district_exc
    )
    return calls


def test_search_movies_signature_accepts_limit():
    sig = inspect.signature(SeatService.search_movies)
    assert "limit" in sig.parameters
    assert sig.parameters["limit"].kind == inspect.Parameter.KEYWORD_ONLY


def test_discover_forwards_limit_to_both_providers():
    service = _service()
    calls = _stub(
        service,
        bms_results=[{"title": "A", "event_code": "ET1", "slug": "a"}],
        district_results=[{"title": "B", "content_id": "9", "slug": "b"}],
    )
    entries, warnings = service.discover_movies(_city(), query="", limit=33)
    assert calls["bms"]["limit"] == 33
    assert calls["district"]["limit"] == 33
    assert warnings == []
    assert {e["title"] for e in entries} == {"A", "B"}


def test_duplicate_titles_merge_and_keep_both_ids():
    service = _service()
    _stub(
        service,
        bms_results=[
            {
                "title": "Avengers: Doomsday",
                "event_code": "ET00439706",
                "slug": "ad",
                "image": "https://b/p.jpg",
            }
        ],
        district_results=[
            {
                "title": "Avengers: Doomsday",
                "content_id": "176735",
                "slug": "ad",
                "release_date": "2026-12-17",
                "has_no_shows": False,
            }
        ],
    )
    entries, _ = service.discover_movies(_city())
    assert len(entries) == 1
    entry = entries[0]
    assert entry["bms"]["event_code"] == "ET00439706"
    assert entry["district"]["content_id"] == "176735"
    assert entry["poster"] == "https://b/p.jpg"  # provider image preserved
    assert "_year" not in entry  # internal key stripped


def test_same_title_different_year_not_merged():
    service = _service()
    _stub(
        service,
        district_results=[
            {
                "title": "Avatar",
                "content_id": "1",
                "slug": "a",
                "release_date": "2009-12-18",
            },
            {
                "title": "Avatar",
                "content_id": "2",
                "slug": "a2",
                "release_date": "2022-12-16",
            },
        ],
    )
    entries, _ = service.discover_movies(_city())
    assert len(entries) == 2  # distinct years kept apart


def test_partial_failure_returns_other_provider_and_warning():
    service = _service()
    _stub(
        service,
        bms_results=[{"title": "Only BMS", "event_code": "ET5", "slug": "x"}],
        district_exc=BlockedError("District blocked"),
    )
    entries, warnings = service.discover_movies(_city())
    assert {e["title"] for e in entries} == {"Only BMS"}
    assert len(warnings) == 1
    assert warnings[0].platform == "district"
    assert warnings[0].code == "E_BLOCKED"


def test_search_movies_still_falls_back_to_default_for_cli():
    service = _service()
    _stub(service, bms_results=[], district_results=[])
    # Nothing found, but the query matches the bundled default -> default entry.
    results = service.search_movies(_city(), "doomsday", limit=5)
    assert len(results) == 1
    assert results[0]["title"] == "Avengers: Doomsday"
    assert results[0]["bms"]["event_code"] == "ET00439706"


def test_selected_platforms():
    assert _service().selected_platforms() == ["bms", "district"]
    assert SeatService(Config(), platform="district").selected_platforms() == [
        "district"
    ]
