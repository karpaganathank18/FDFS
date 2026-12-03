"""Offline tests for the discovery-derived master catalogue and its refresh.

These cover the dynamic catalogue built from permitted movie-scoped discovery:
multi-movie aggregation, BookMyShow/District combination and de-duplication,
provider attribution and coverage counts, persistence across a restart, the
controlled refresh (including failure handling and ineligible-movie skipping),
and the "total count includes learned" fix. No network: discovery is mocked.
"""

from types import SimpleNamespace

import pytest

pytest.importorskip("streamlit")  # app_ui imports streamlit at module load

from app_ui import catalog_refresh as cr
from app_ui import theatre_catalog as tc
from seatfinder import discovery
from seatfinder.errors import UpstreamError
from seatfinder.preferences import SelectedMovie


@pytest.fixture
def iso(monkeypatch, tmp_path):
    """Isolated config dir + an empty bundled seed, so counts are purely
    discovery-derived unless a test writes its own bundle."""
    cfg = tmp_path / "cfg"
    assets = tmp_path / "assets"
    cfg.mkdir()
    assets.mkdir()
    (assets / "chennai.json").write_text(
        '{"city": "Chennai", "theatres": []}', encoding="utf-8"
    )
    monkeypatch.setenv("SEATFINDER_CONFIG_DIR", str(cfg))
    monkeypatch.delenv(tc.IMPORT_ENV, raising=False)
    monkeypatch.setattr(tc, "_ASSETS_DIR", assets)
    tc.reset_cache()
    yield
    tc.reset_cache()


def _card(title, status=discovery.NOW_SHOWING, **ids):
    if not ids:
        ids = {"district_content_id": "1"}
    return discovery.MovieCard(title=title, booking_status=status, **ids)


# --------------------------------------------------------------------------- #
# discover_by_provider: group a bundle's shows by platform
# --------------------------------------------------------------------------- #


class _FakeService:
    def __init__(self, shows):
        self._shows = shows
        self.catalog = SimpleNamespace(
            resolve_city=lambda name: SimpleNamespace(name=name)
        )

    def fetch_shows(self, city, movie, date):
        return SimpleNamespace(shows=self._shows)


def test_discover_by_provider_groups_and_dedupes():
    shows = [
        SimpleNamespace(platform="bms", venue_name="AGS: T. Nagar"),
        SimpleNamespace(platform="district", venue_name="Kamala Cinemas"),
        SimpleNamespace(platform="bms", venue_name="AGS: T. Nagar"),
        SimpleNamespace(platform="district", venue_name="  "),  # blank ignored
    ]
    out = cr.discover_by_provider(
        _FakeService(shows),
        "Chennai",
        SelectedMovie(title="X", district_content_id="1"),
    )
    assert out == {"bms": ["AGS: T. Nagar"], "district": ["Kamala Cinemas"]}


# --------------------------------------------------------------------------- #
# Provider attribution + coverage in the learned store
# --------------------------------------------------------------------------- #


def test_record_with_provider_attribution_merges_to_both(iso):
    tc.record_theatres("Chennai", ["Kamala Cinemas"], provider="district")
    tc.record_theatres("Chennai", ["Kamala Cinemas"], provider="bms")
    meta = tc.catalogue_metadata("Chennai")
    assert meta["both_count"] == 1
    assert meta["bms_count"] == 1
    assert meta["district_count"] == 1
    assert meta["total_count"] == 1


def test_learned_provider_attribution_persists_across_restart(iso):
    tc.record_theatres("Chennai", ["Kamala Cinemas"], provider="district")
    tc.reset_cache()  # simulate a fresh process reading the same file
    meta = tc.catalogue_metadata("Chennai")
    assert meta["district_count"] == 1
    assert meta["bms_count"] == 0
    assert "Kamala Cinemas" in tc.known_theatres("Chennai")


def test_total_count_includes_learned_discovery(iso, monkeypatch):
    # total_count must reflect only discovery-derived theatres, not the seed.
    # This is what the second dropdown shows.
    (tc._ASSETS_DIR / "chennai.json").write_text(
        '{"city": "Chennai", "theatres": [{"name": "Seed Hall"}]}', encoding="utf-8"
    )
    tc.reset_cache()
    tc.record_theatres("Chennai", ["Disc One", "Disc Two"], provider="district")
    meta = tc.catalogue_metadata("Chennai")
    assert meta["seed_count"] == 1  # bundled fallback seed (alias resolver)
    assert meta["count"] == 1  # structured seed + import
    # total_count = known_theatres = only learned (seed excluded)
    assert meta["total_count"] == 2
    assert meta["learned_count"] == 2


# --------------------------------------------------------------------------- #
# refresh_catalogue: multi-movie aggregation across both providers
# --------------------------------------------------------------------------- #


def _fake_discover(data):
    def discover(service, city, movie):
        return data.get(movie.title, {})

    return discover


def test_refresh_builds_catalogue_from_multiple_movies(iso):
    cards = [
        _card("Train", district_content_id="10"),
        _card("Makkal Kaavalan", bms_event_code="ET1", district_content_id="11"),
        _card("Avengers: Doomsday", bms_event_code="ET2"),
    ]
    data = {
        "Train": {
            "district": ["Kamala Cinemas", "Rohini Silver Screens", "AGS T. Nagar"]
        },
        "Makkal Kaavalan": {
            "bms": ["AGS T. Nagar", "PVR Grand Mall"],
            "district": ["PVR Grand Mall"],
        },
        "Avengers: Doomsday": {"bms": ["Luxe Phoenix"]},
    }
    result = cr.refresh_catalogue(None, "Chennai", cards, discover=_fake_discover(data))
    assert result.movies_total == 3
    assert result.movies_ok == 3
    assert result.movies_failed == 0
    assert result.theatres_before == 0
    assert result.theatres_after == 5  # Kamala, Rohini, AGS, PVR, Luxe
    assert result.theatres_added == 5
    # AGS T. Nagar and PVR Grand Mall each seen on both providers -> both.
    assert result.both_count == 2
    assert result.bms_count == 3  # AGS, PVR, Luxe
    assert result.district_count == 4  # Kamala, Rohini, AGS, PVR
    known = set(tc.known_theatres("Chennai"))
    assert {"Kamala Cinemas", "Rohini Silver Screens", "PVR Grand Mall"} <= known


def test_refresh_calls_discover_once_per_eligible_movie(iso):
    cards = [
        _card("Train", district_content_id="10"),
        _card("Makkal Kaavalan", bms_event_code="ET1"),
    ]
    calls: list[str] = []

    def discover(service, city, movie):
        calls.append(movie.title)
        return {"district": ["X Hall"]}

    cr.refresh_catalogue(None, "Chennai", cards, discover=discover)
    assert sorted(calls) == ["Makkal Kaavalan", "Train"]
    assert len(calls) == len(set(calls))  # no movie fetched twice


def test_refresh_accepts_all_resolvable_movies(iso):
    # Previously the refresh filtered by booking_status and skipped UNKNOWN /
    # UPCOMING movies.  BookMyShow always returns UNKNOWN for every movie, so
    # that filter blocked all BMS movies from contributing to the catalogue.
    # The fix: any movie with a resolvable provider ID is eligible, regardless
    # of booking_status.
    cards = [
        _card("Listed Now", status=discovery.NOW_SHOWING, district_content_id="1"),
        _card("Advance Film", status=discovery.ADVANCE, bms_event_code="ET1"),
        _card("Upcoming Film", status=discovery.UPCOMING, district_content_id="2"),
        _card("Unverified Film", status=discovery.UNKNOWN, district_content_id="3"),
        # No provider ID → still not resolvable → still skipped.
        discovery.MovieCard(title="No IDs", booking_status=discovery.NOW_SHOWING),
    ]
    seen: list[str] = []

    def discover(service, city, movie):
        seen.append(movie.title)
        return {"district": [f"{movie.title} Hall"]}

    result = cr.refresh_catalogue(None, "Chennai", cards, discover=discover)
    # All four resolvable movies are now eligible.
    assert result.movies_total == 4
    assert sorted(seen) == [
        "Advance Film",
        "Listed Now",
        "Unverified Film",
        "Upcoming Film",
    ]
    # Non-resolvable card is still skipped.
    assert "No IDs" not in seen


def test_refresh_failure_preserves_learned_theatres(iso):
    # Seed the learned store, then run a refresh whose discovery fails entirely.
    tc.record_theatres("Chennai", ["Already Known"], provider="district")
    before = set(tc.known_theatres("Chennai"))
    cards = [_card("Train", district_content_id="10")]

    def boom(service, city, movie):
        raise UpstreamError("provider down")

    result = cr.refresh_catalogue(None, "Chennai", cards, discover=boom)
    assert result.movies_failed == 1
    assert result.movies_ok == 0
    assert result.errors and "provider down" in result.errors[0]
    # Previously learned theatres are preserved on a failed refresh.
    assert set(tc.known_theatres("Chennai")) == before
    assert result.theatres_after == result.theatres_before


def test_refresh_partial_provider_coverage(iso):
    # One provider returns nothing for a movie (e.g. blocked); the other still
    # records, so coverage reflects only what was actually seen.
    cards = [_card("Train", district_content_id="10")]
    data = {"Train": {"district": ["Only District Hall"]}}
    result = cr.refresh_catalogue(None, "Chennai", cards, discover=_fake_discover(data))
    assert result.district_count == 1
    assert result.bms_count == 0
    assert result.both_count == 0


def test_refresh_with_empty_discovery_still_records_update(iso):
    # A resolvable movie that returns no shows (empty discovery result) is still
    # counted as processed and triggers mark_refreshed, so the catalogue records
    # an up-to-date timestamp even when nothing new was found.
    cards = [_card("No Shows Movie", district_content_id="1")]
    result = cr.refresh_catalogue(None, "Chennai", cards, discover=_fake_discover({}))
    assert result.movies_total == 1
    assert result.movies_ok == 1
    assert result.theatres_after == 0
    # mark_refreshed still records a successful (if empty) refresh time.
    assert tc.learned_last_updated("Chennai") is not None


def test_refresh_city_isolation(iso):
    cards = [_card("Train", district_content_id="10")]
    data = {"Train": {"district": ["Chennai Only Hall"]}}
    cr.refresh_catalogue(None, "Chennai", cards, discover=_fake_discover(data))
    assert "Chennai Only Hall" in tc.known_theatres("Chennai")
    assert "Chennai Only Hall" not in tc.known_theatres("Mumbai")


def test_refresh_progress_callback_reports_real_steps(iso):
    cards = [
        _card("A", district_content_id="1"),
        _card("B", district_content_id="2"),
    ]
    steps: list[tuple[int, int, str | None]] = []
    cr.refresh_catalogue(
        None,
        "Chennai",
        cards,
        discover=_fake_discover({"A": {"district": ["AH"]}, "B": {"district": ["BH"]}}),
        progress=lambda done, total, title: steps.append((done, total, title)),
    )
    # One callback per movie plus a final "finished" callback.
    assert steps[0] == (0, 2, "A")
    assert steps[-1] == (2, 2, None)
    assert all(total == 2 for _done, total, _title in steps)
