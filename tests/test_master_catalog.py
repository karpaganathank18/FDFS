"""Offline tests for the unified BookMyShow + District master catalogue.

These cover the new master-catalogue behaviour on top of the existing learned
store (which ``test_theatre_catalog.py`` still covers): provider-scoped entries,
cross-provider de-duplication, alias mapping for the monitor, honest coverage
metadata, the reviewed local-import path, and failure handling. No network, no
DB; fully offline fixtures.
"""

import json

import pytest

pytest.importorskip("streamlit")  # app_ui imports streamlit at module load

from app_ui import theatre_catalog as tc
from seatfinder.filters import theatre_matches
from seatfinder.preferences import TheatrePreference
from tools import import_theatre_catalog as importer

# --------------------------------------------------------------------------- #
# Fixtures: a controllable bundled seed + an isolated config/import directory
# --------------------------------------------------------------------------- #


@pytest.fixture
def cat(monkeypatch, tmp_path):
    cfg = tmp_path / "cfg"
    assets = tmp_path / "assets"
    cfg.mkdir()
    assets.mkdir()
    monkeypatch.setenv("SEATFINDER_CONFIG_DIR", str(cfg))
    monkeypatch.delenv(tc.IMPORT_ENV, raising=False)
    monkeypatch.setattr(tc, "_ASSETS_DIR", assets)
    tc.reset_cache()
    yield tc, assets, cfg
    tc.reset_cache()


def _write_bundle(assets, theatres, **meta):
    doc = {"city": "Chennai", "last_verified": "2025-06", "theatres": theatres}
    doc.update(meta)
    (assets / "chennai.json").write_text(json.dumps(doc), encoding="utf-8")


def _install_import(cfg, theatres, **meta):
    doc = {"city": "Chennai", "theatres": theatres}
    doc.update(meta)
    dest = cfg / tc.IMPORT_DIRNAME / "chennai.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(doc), encoding="utf-8")


# --------------------------------------------------------------------------- #
# Provider-scoped entries and coverage (BMS-only, District-only, both)
# --------------------------------------------------------------------------- #


def test_bms_only_theatre_coverage(cat):
    tc_, assets, _ = cat
    _write_bundle(
        assets,
        [
            {
                "name": "Only BMS Cinema",
                "bms": {"name": "Only BMS Cinema", "venue_id": "B1"},
            }
        ],
    )
    tc_.reset_cache()
    meta = tc_.catalogue_metadata("Chennai")
    assert meta["bms_count"] == 1
    assert meta["district_count"] == 0
    entry = tc_.catalogue_entries("Chennai")[0]
    assert entry["providers"] == ["bms"]
    assert entry["bms"]["venue_id"] == "B1"
    assert entry["district"] is None


def test_district_only_theatre_coverage(cat):
    tc_, assets, _ = cat
    _write_bundle(
        assets,
        [
            {
                "name": "Only District Cinema",
                "district": {"name": "Only District", "venue_id": "D9"},
            }
        ],
    )
    tc_.reset_cache()
    meta = tc_.catalogue_metadata("Chennai")
    assert meta["district_count"] == 1
    assert meta["bms_count"] == 0
    entry = tc_.catalogue_entries("Chennai")[0]
    assert entry["providers"] == ["district"]


def test_theatre_present_on_both_providers(cat):
    tc_, assets, _ = cat
    _write_bundle(
        assets,
        [
            {
                "name": "Shared Cinema",
                "bms": {"name": "Shared Cinema: BMS", "venue_id": "B2"},
                "district": {"name": "Shared Cinema District", "venue_id": "D2"},
            }
        ],
    )
    tc_.reset_cache()
    meta = tc_.catalogue_metadata("Chennai")
    assert meta["both_count"] == 1
    assert meta["bms_count"] == 1
    assert meta["district_count"] == 1
    assert meta["provider_coverage"] == "partially verified"


def test_catalogue_includes_single_and_dual_platform_theatres(cat):
    tc_, assets, _ = cat
    _write_bundle(
        assets,
        [
            {"name": "BMS Only", "bms": {"name": "BMS Only"}},
            {"name": "District Only", "district": {"name": "District Only"}},
            {
                "name": "Both Here",
                "bms": {"name": "Both Here"},
                "district": {"name": "Both Here"},
            },
        ],
    )
    tc_.reset_cache()
    names = set(tc_.catalogue_theatres("Chennai"))
    assert {"BMS Only", "District Only", "Both Here"} <= names


# --------------------------------------------------------------------------- #
# Cross-provider de-duplication (one physical venue, both records kept)
# --------------------------------------------------------------------------- #


def test_same_venue_different_provider_names_merge_into_one(cat):
    tc_, assets, cfg = cat
    # Seed knows the venue from BookMyShow; a reviewed import adds the District
    # record under a different-but-same-venue spelling bridged by an alias.
    _write_bundle(
        assets,
        [
            {
                "name": "Kamala Cinemas",
                "aliases": ["Kamala Talkies"],
                "bms": {"name": "Kamala Cinemas: Vadapalani", "venue_id": "B7"},
            }
        ],
    )
    _install_import(
        cfg,
        [
            {
                "name": "Kamala Talkies",
                "district": {"name": "Kamala Talkies", "venue_id": "D7"},
            }
        ],
    )
    tc_.reset_cache()
    entries = tc_.catalogue_entries("Chennai")
    assert len(entries) == 1  # one physical venue, not two
    entry = entries[0]
    # Both provider records are preserved after de-duplication.
    assert entry["bms"]["venue_id"] == "B7"
    assert entry["district"]["venue_id"] == "D7"
    assert set(entry["providers"]) == {"bms", "district"}
    meta = tc_.catalogue_metadata("Chennai")
    assert meta["count"] == 1
    assert meta["both_count"] == 1


def test_distinct_branches_of_a_chain_stay_separate(cat):
    tc_, assets, _ = cat
    _write_bundle(
        assets,
        [
            {"name": "AGS Cinemas: T. Nagar", "chain": "AGS"},
            {"name": "AGS Cinemas: Villivakkam", "chain": "AGS"},
            {
                "name": "AGS Cinemas: OMR Navalur",
                "chain": "AGS",
                "aliases": ["AGS OMR Navlur"],
            },
        ],
    )
    tc_.reset_cache()
    assert len(tc_.catalogue_entries("Chennai")) == 3
    keys = {tc_.canonical_key(n, "Chennai") for n in tc_.catalogue_theatres("Chennai")}
    assert len(keys) == 3  # never merged


def test_navlur_navalur_naming_difference_resolved(cat):
    tc_, assets, _ = cat
    _write_bundle(
        assets,
        [{"name": "AGS Cinemas: OMR Navalur", "aliases": ["AGS Cinemas OMR: Navlur"]}],
    )
    tc_.reset_cache()
    assert tc_.canonical_key("AGS Cinemas OMR: Navlur", "Chennai") == tc_.canonical_key(
        "AGS Cinemas: OMR Navalur", "Chennai"
    )


def test_ambiguous_entry_flagged_not_merged(cat):
    tc_, assets, _ = cat
    _write_bundle(
        assets,
        [
            {"name": "Star Cinema: North", "needs_review": True},
            {"name": "Star Cinema: South", "needs_review": True},
        ],
    )
    tc_.reset_cache()
    entries = tc_.catalogue_entries("Chennai")
    assert len(entries) == 2  # distinct localities kept apart, not force-merged
    meta = tc_.catalogue_metadata("Chennai")
    assert set(meta["needs_review"]) == {"Star Cinema: North", "Star Cinema: South"}


# --------------------------------------------------------------------------- #
# Alias mapping for the monitor (section 5) - search engine unchanged
# --------------------------------------------------------------------------- #


def test_aliases_for_known_venue_includes_verified_spellings(cat):
    tc_, assets, _ = cat
    _write_bundle(
        assets,
        [
            {
                "name": "AGS Cinemas: OMR Navalur",
                "aliases": ["AGS Cinemas OMR: Navlur", "AGS OMR"],
            }
        ],
    )
    tc_.reset_cache()
    aliases = tc_.aliases_for("Chennai", "AGS Cinemas: OMR Navalur")
    assert "AGS Cinemas OMR: Navlur" in aliases
    assert "AGS OMR" in aliases
    assert "AGS Cinemas: OMR Navalur" not in aliases  # the name itself is excluded


def test_aliases_for_unknown_name_is_empty_no_fabrication(cat):
    tc_, assets, _ = cat
    _write_bundle(assets, [{"name": "Kamala Cinemas"}])
    tc_.reset_cache()
    assert tc_.aliases_for("Chennai", "A Hand Typed Hall") == []


def test_catalogue_alias_lets_monitor_match_provider_spelling(cat):
    """The core section-5 guarantee: a venue chosen under its canonical name is
    still matched when the provider lists it under a verified alias - using the
    unchanged ``theatre_matches`` engine."""
    tc_, assets, _ = cat
    _write_bundle(
        assets,
        [{"name": "AGS Cinemas: OMR Navalur", "aliases": ["AGS Cinemas OMR: Navlur"]}],
    )
    tc_.reset_cache()
    # Build the TheatrePreference exactly as the UI now does.
    name = "AGS Cinemas: OMR Navalur"
    pref = TheatrePreference(name=name, aliases=tc_.aliases_for("Chennai", name))
    # Without aliases the canonical 'Navalur' would NOT match 'Navlur'.
    assert (
        theatre_matches("AGS Cinemas OMR: Navlur", TheatrePreference(name=name))
        is False
    )
    # With the catalogue aliases attached, the monitor matches it.
    assert theatre_matches("AGS Cinemas OMR: Navlur", pref) is True
    # A genuinely different AGS branch still does not match.
    assert theatre_matches("AGS Cinemas: T. Nagar", pref) is False


def test_alias_maps_provider_name_for_both_platforms(cat):
    tc_, assets, _ = cat
    _write_bundle(
        assets,
        [
            {
                "name": "Rohini Silver Screens",
                "bms": {"name": "Rohini Silver Screens: Koyambedu"},
                "district": {"name": "Rohini Cinemas"},
            }
        ],
    )
    tc_.reset_cache()
    name = "Rohini Silver Screens"
    pref = TheatrePreference(name=name, aliases=tc_.aliases_for("Chennai", name))
    assert theatre_matches("Rohini Silver Screens: Koyambedu", pref) is True
    assert theatre_matches("Rohini Cinemas, Chennai", pref) is True


# --------------------------------------------------------------------------- #
# Coverage metadata honesty (section 6/10)
# --------------------------------------------------------------------------- #


def test_metadata_never_claims_complete(cat):
    tc_, assets, _ = cat
    _write_bundle(assets, [{"name": "Kamala Cinemas"}, {"name": "Rakki Cinemas"}])
    tc_.reset_cache()
    meta = tc_.catalogue_metadata("Chennai")
    assert meta["complete"] is False
    assert meta["count"] == 2
    assert meta["provider_coverage"] == "unverified"  # no verified provider data
    assert meta["last_verified"] == "2025-06"


def test_metadata_reports_import_and_learned_sources(cat):
    tc_, assets, cfg = cat
    _write_bundle(assets, [{"name": "Kamala Cinemas"}])
    _install_import(
        cfg, [{"name": "Imported Hall", "district": {"name": "Imported Hall"}}]
    )
    tc_.reset_cache()
    tc_.record_theatres("Chennai", ["A Learned Venue"])
    meta = tc_.catalogue_metadata("Chennai")
    assert "Reviewed local import" in meta["sources"]
    assert "Learned from permitted discovery" in meta["sources"]
    assert meta["imported_count"] == 1
    assert meta["learned_count"] == 1


# --------------------------------------------------------------------------- #
# Fresh install, refresh and failure handling (section 6)
# --------------------------------------------------------------------------- #


def test_fresh_install_loads_bundle_only(cat):
    tc_, assets, _ = cat
    _write_bundle(
        assets, [{"name": "Kamala Cinemas"}, {"name": "Rohini Silver Screens"}]
    )
    tc_.reset_cache()
    assert tc_.learned_theatres("Chennai") == []
    # Seed is excluded from known_theatres; it only feeds the alias resolver.
    assert tc_.known_theatres("Chennai") == []
    assert set(tc_.bundled_theatres("Chennai")) == {
        "Kamala Cinemas",
        "Rohini Silver Screens",
    }


def test_refresh_returns_metadata(cat):
    tc_, assets, _ = cat
    _write_bundle(assets, [{"name": "Kamala Cinemas"}])
    meta = tc_.refresh_catalogue("Chennai")
    assert meta["count"] == 1


def test_failed_refresh_preserves_last_valid_catalogue(cat):
    tc_, assets, cfg = cat
    _write_bundle(assets, [{"name": "Kamala Cinemas"}, {"name": "Rakki Cinemas"}])
    _install_import(cfg, [{"name": "Imported Hall"}])
    tc_.reset_cache()
    assert tc_.catalogue_metadata("Chennai")["count"] == 3
    # The reviewed import becomes corrupt; a refresh must NOT wipe the catalogue.
    (cfg / tc.IMPORT_DIRNAME / "chennai.json").write_text(
        "{ broken json", encoding="utf-8"
    )
    meta = tc_.refresh_catalogue("Chennai")
    # The bundled seed (the last valid data) still loads; nothing crashes.
    assert meta["count"] == 2
    # The seed is still accessible via bundled_theatres (alias resolver intact).
    assert set(tc_.bundled_theatres("Chennai")) == {"Kamala Cinemas", "Rakki Cinemas"}
    # known_theatres is empty (nothing was ever discovered for this city).
    assert tc_.known_theatres("Chennai") == []


def test_import_for_wrong_city_is_ignored(cat):
    tc_, assets, cfg = cat
    _write_bundle(assets, [{"name": "Kamala Cinemas"}])
    # An import file that declares a different city must not leak in.
    dest = cfg / tc.IMPORT_DIRNAME / "chennai.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(
        json.dumps({"city": "Mumbai", "theatres": [{"name": "PVR Phoenix"}]}),
        encoding="utf-8",
    )
    tc_.reset_cache()
    assert "PVR Phoenix" not in tc_.known_theatres("Chennai")


# --------------------------------------------------------------------------- #
# Import tool: validation, dry-run and preserve-last-valid
# --------------------------------------------------------------------------- #


def test_import_tool_rejects_invalid_and_preserves_previous(cat, tmp_path):
    tc_, assets, _cfg = cat
    _write_bundle(assets, [{"name": "Kamala Cinemas"}])
    # Install a valid import first.
    good = tmp_path / "good.json"
    good.write_text(
        json.dumps({"city": "Chennai", "theatres": [{"name": "Good Hall"}]}),
        encoding="utf-8",
    )
    assert importer.install(str(good), None, dry_run=False) == 0
    tc_.reset_cache()
    assert "Good Hall" in tc_.known_theatres("Chennai")

    # A later invalid import (no theatres) is rejected; nothing is overwritten.
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"city": "Chennai", "theatres": []}), encoding="utf-8")
    assert importer.install(str(bad), None, dry_run=False) == 2
    tc_.reset_cache()
    assert "Good Hall" in tc_.known_theatres("Chennai")  # previous import intact


def test_import_tool_dry_run_writes_nothing(cat, tmp_path):
    tc_, assets, cfg = cat
    _write_bundle(assets, [{"name": "Kamala Cinemas"}])
    candidate = tmp_path / "c.json"
    candidate.write_text(
        json.dumps({"city": "Chennai", "theatres": [{"name": "Dry Run Hall"}]}),
        encoding="utf-8",
    )
    assert importer.install(str(candidate), None, dry_run=True) == 0
    tc_.reset_cache()
    assert "Dry Run Hall" not in tc_.known_theatres("Chennai")
    assert not (cfg / tc.IMPORT_DIRNAME / "chennai.json").exists()


def test_import_tool_missing_name_is_rejected(cat, tmp_path):
    _tc, assets, _ = cat
    _write_bundle(assets, [{"name": "Kamala Cinemas"}])
    candidate = tmp_path / "c.json"
    candidate.write_text(
        json.dumps({"city": "Chennai", "theatres": [{"locality": "no name here"}]}),
        encoding="utf-8",
    )
    assert importer.install(str(candidate), None, dry_run=False) == 2


# --------------------------------------------------------------------------- #
# The real shipped Chennai bundle (section 1/2/3/10)
# --------------------------------------------------------------------------- #


def test_real_chennai_bundle_is_union_with_unverified_coverage(monkeypatch, tmp_path):
    # Isolated config so other tests' learned data doesn't affect seed coverage.
    monkeypatch.setenv("SEATFINDER_CONFIG_DIR", str(tmp_path))
    tc.reset_cache()
    meta = tc.catalogue_metadata("Chennai")
    assert meta["count"] >= 25
    assert meta["complete"] is False
    # No provider directory could be authorised, so coverage is unverified and
    # no per-provider venue data is fabricated in the shipped seed.
    assert meta["provider_coverage"] == "unverified"
    assert meta["bms_count"] == 0
    assert meta["district_count"] == 0
    tc.reset_cache()


def test_real_bundle_resolves_default_name_mismatches():
    """The backend defaults use 'Devi Cinemas'/'Ega Cinemas'; the catalogue uses
    'Devi Cineplex'/'Ega Theatre'. Verified aliases bridge the mismatch so the
    same venue never appears twice across the dropdowns."""
    tc.reset_cache()
    assert tc.canonical_key("Devi Cinemas", "Chennai") == tc.canonical_key(
        "Devi Cineplex", "Chennai"
    )
    assert tc.canonical_key("Ega Cinemas", "Chennai") == tc.canonical_key(
        "Ega Theatre", "Chennai"
    )


def test_real_bundle_keeps_four_distinct_ags_branches():
    tc.reset_cache()
    ags = [n for n in tc.catalogue_theatres("Chennai") if n.lower().startswith("ags")]
    assert len(ags) >= 4
    assert len({tc.canonical_key(n, "Chennai") for n in ags}) == len(ags)


# --------------------------------------------------------------------------- #
# Monitoring compatibility: catalogue aliases survive the alert snapshot
# --------------------------------------------------------------------------- #


def test_alert_snapshot_round_trips_catalogue_aliases(cat):
    """The worker rebuilds Preferences from a stored snapshot. Aliases attached
    from the catalogue must survive that round-trip so monitoring matches the
    provider's spelling - using the unchanged backend snapshot format."""
    from seatfinder import alerts as alerts_mod
    from seatfinder.preferences import Preferences, SelectedMovie, TimeWindow

    tc_, assets, _ = cat
    _write_bundle(
        assets,
        [{"name": "AGS Cinemas: OMR Navalur", "aliases": ["AGS Cinemas OMR: Navlur"]}],
    )
    tc_.reset_cache()
    name = "AGS Cinemas: OMR Navalur"
    prefs = Preferences(
        city="Chennai",
        movie=SelectedMovie(title="X", district_content_id="1"),
        date="2026-12-17",
        theatres=[
            TheatrePreference(name=name, aliases=tc_.aliases_for("Chennai", name))
        ],
        languages=["Tamil"],
        time_windows=[TimeWindow(0, 1440, "all")],
    )
    rebuilt = alerts_mod.preferences_from_snapshot(
        alerts_mod.snapshot_from_preferences(prefs)
    )
    pref = rebuilt.theatres[0]
    assert "AGS Cinemas OMR: Navlur" in pref.aliases
    assert theatre_matches("AGS Cinemas OMR: Navlur", pref) is True
