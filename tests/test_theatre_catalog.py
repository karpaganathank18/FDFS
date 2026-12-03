"""Offline tests for the isolated local theatre catalogue (no network, no DB)."""

import json

import pytest

pytest.importorskip("streamlit")  # app_ui imports streamlit at module load

from app_ui import theatre_catalog


@pytest.fixture
def cat(monkeypatch, tmp_path):
    monkeypatch.setenv("SEATFINDER_CONFIG_DIR", str(tmp_path))
    theatre_catalog.reset_cache()
    yield theatre_catalog
    theatre_catalog.reset_cache()


def test_record_and_known_roundtrip(cat):
    cat.record_theatres("Chennai", ["Zephyr Screens", "Qwerty Talkies"])
    learned = cat.learned_theatres("Chennai")
    assert "Zephyr Screens" in learned
    assert "Qwerty Talkies" in learned
    # Learned entries are also surfaced by the merged known view.
    assert set(learned) <= set(cat.known_theatres("Chennai"))


def test_catalogue_is_isolated_by_city(cat):
    # The learned store is city-scoped (bundled seeds are tested separately).
    cat.record_theatres("Chennai", ["Kamala Cinemas"])
    cat.record_theatres("Mumbai", ["PVR Phoenix"])
    assert cat.learned_theatres("Chennai") == ["Kamala Cinemas"]
    assert cat.learned_theatres("Mumbai") == ["PVR Phoenix"]
    # The city key is normalised (case / surrounding spaces do not matter).
    assert cat.learned_theatres("  chennai ") == ["Kamala Cinemas"]


def test_dedupes_spelling_variants_keeping_the_longer_name(cat):
    cat.record_theatres("Chennai", ["AGS Cinemas OMR: Navlur"])
    cat.record_theatres("Chennai", ["AGS Cinemas OMR, Navlur, Chennai"])
    ags = [n for n in cat.learned_theatres("Chennai") if "AGS" in n]
    assert len(ags) == 1
    assert ags[0] == "AGS Cinemas OMR, Navlur, Chennai"  # longer spelling kept


def test_keeps_different_branches_distinct(cat):
    cat.record_theatres("Chennai", ["AGS Cinemas: OMR", "AGS Cinemas: T. Nagar"])
    assert len(cat.learned_theatres("Chennai")) == 2


def test_ignores_blanks(cat):
    cat.record_theatres("Chennai", ["", "   ", "Devi Cinemas"])
    assert cat.learned_theatres("Chennai") == ["Devi Cinemas"]


def test_persists_to_disk_across_cache_reset(cat):
    cat.record_theatres("Chennai", ["Devi Cinemas"])
    cat.reset_cache()  # simulate a fresh process reading the same file
    assert cat.learned_theatres("Chennai") == ["Devi Cinemas"]


def test_unknown_city_is_empty_not_error(cat):
    assert cat.known_theatres("Pune") == []
    assert cat.known_theatres(None) == []


# --------------------------------------------------------------------------- #
# Bundled (pre-populated) catalogue + merge with learned data
# --------------------------------------------------------------------------- #


@pytest.fixture
def temp_catalogue(monkeypatch, tmp_path):
    """Isolated learned store AND a controllable bundled-assets directory."""
    cfg = tmp_path / "cfg"
    assets = tmp_path / "assets"
    cfg.mkdir()
    assets.mkdir()
    monkeypatch.setenv("SEATFINDER_CONFIG_DIR", str(cfg))
    monkeypatch.setattr(theatre_catalog, "_ASSETS_DIR", assets)
    theatre_catalog.reset_cache()
    yield theatre_catalog, assets
    theatre_catalog.reset_cache()


def _write_bundle(assets, city_key, names):
    (assets / f"{city_key}.json").write_text(
        json.dumps({"city": city_key, "theatres": [{"name": n} for n in names]}),
        encoding="utf-8",
    )


def test_bundled_loads_on_fresh_install(temp_catalogue):
    cat, assets = temp_catalogue
    _write_bundle(assets, "chennai", ["Kamala Cinemas", "Rohini Silver Screens"])
    cat.reset_cache()
    assert cat.learned_theatres("Chennai") == []  # nothing learned yet
    # Seed entries are NOT returned by known_theatres: only discovery-derived
    # theatres appear in the second dropdown.  bundled_theatres() still works.
    assert cat.known_theatres("Chennai") == []
    assert set(cat.bundled_theatres("Chennai")) >= {
        "Kamala Cinemas",
        "Rohini Silver Screens",
    }


def test_missing_bundle_is_empty_not_error(temp_catalogue):
    cat, _assets = temp_catalogue
    assert cat.bundled_theatres("Pune") == []  # no pune.json
    assert cat.known_theatres("Pune") == []


def test_invalid_bundle_is_tolerated(temp_catalogue):
    cat, assets = temp_catalogue
    (assets / "chennai.json").write_text("{ not valid json", encoding="utf-8")
    cat.reset_cache()
    assert cat.bundled_theatres("Chennai") == []  # graceful, no crash


def test_combines_bundled_and_learned_keeping_sources_separate(temp_catalogue):
    cat, assets = temp_catalogue
    _write_bundle(assets, "chennai", ["Kamala Cinemas", "AGS Cinemas: OMR"])
    cat.reset_cache()
    cat.record_theatres("Chennai", ["Devi Cineplex"])  # learned only
    known = cat.known_theatres("Chennai")
    # known_theatres now returns ONLY discovery-derived theatres (not seed).
    # Kamala and AGS are seed-only, so they are absent; Devi is learned.
    assert set(known) == {"Devi Cineplex"}
    # The learned store still only holds what was explicitly recorded.
    assert cat.learned_theatres("Chennai") == ["Devi Cineplex"]


def test_bundle_and_learned_variant_merge_not_duplicate(temp_catalogue):
    cat, assets = temp_catalogue
    _write_bundle(assets, "chennai", ["Kamala Cinemas"])
    cat.reset_cache()
    cat.record_theatres("Chennai", ["kamala cinemas"])  # same venue, different case
    known = cat.known_theatres("Chennai")
    assert sum(1 for n in known if "amala" in n.lower()) == 1


def test_real_chennai_bundle_ships_distinct_branches():
    theatre_catalog.reset_cache()
    bundled = theatre_catalog.bundled_theatres("Chennai")
    assert len(bundled) >= 20  # the shipped seed is populated
    ags = [n for n in bundled if n.lower().startswith("ags")]
    assert len(ags) >= 4  # multiple AGS branches present
    assert len(set(ags)) == len(ags)  # and never merged together


# --------------------------------------------------------------------------- #
# Alias-aware canonical identity (duplicate resolution)
# --------------------------------------------------------------------------- #


def _ck(name):
    return theatre_catalog.canonical_key(name, "Chennai")


def test_canonical_key_resolves_navlur_navalur():
    theatre_catalog.reset_cache()
    # The reported duplicate: provider 'Navlur' vs bundle 'Navalur'.
    assert _ck("AGS Cinemas OMR: Navlur") == _ck("AGS Cinemas: OMR Navalur")


def test_canonical_key_ignores_punctuation_case_and_word_order():
    theatre_catalog.reset_cache()
    assert _ck("AGS Cinemas: OMR Navalur") == _ck("navalur omr cinemas ags")
    assert _ck("AGS Cinemas OMR: Navlur") == _ck("AGS   CINEMAS,  OMR   NAVLUR")


def test_canonical_key_keeps_branches_distinct():
    theatre_catalog.reset_cache()
    keys = {
        _ck(n)
        for n in (
            "AGS Cinemas: T. Nagar",
            "AGS Cinemas: Villivakkam",
            "AGS Cinemas: Maduravoyal",
            "AGS Cinemas: OMR Navalur",
        )
    }
    assert len(keys) == 4  # four separate theatres, never merged


def test_verified_alias_resolves_short_form():
    theatre_catalog.reset_cache()
    assert _ck("Rohini") == _ck("Rohini Silver Screens")


def _write_full_bundle(assets, city_key, theatres):
    (assets / f"{city_key}.json").write_text(
        json.dumps({"city": city_key, "theatres": theatres}), encoding="utf-8"
    )


def test_known_theatres_merges_alias_bridged_variant(temp_catalogue):
    cat, assets = temp_catalogue
    _write_full_bundle(
        assets,
        "chennai",
        [{"name": "AGS Cinemas: OMR Navalur", "aliases": ["AGS Cinemas OMR Navlur"]}],
    )
    cat.reset_cache()
    cat.record_theatres("Chennai", ["AGS Cinemas OMR: Navlur"])  # learned spelling
    # Bundle + learned provider spelling collapse to one identity.
    assert len(cat.known_theatres("Chennai")) == 1


def test_known_theatres_keeps_distinct_branches_when_merging(temp_catalogue):
    cat, assets = temp_catalogue
    _write_full_bundle(
        assets,
        "chennai",
        [
            {"name": "AGS Cinemas: OMR Navalur", "aliases": ["AGS Cinemas OMR Navlur"]},
            {"name": "AGS Cinemas: T. Nagar"},
        ],
    )
    cat.reset_cache()
    cat.record_theatres("Chennai", ["AGS Cinemas OMR: Navlur"])
    known = cat.known_theatres("Chennai")
    # known_theatres returns only learned. The learned store has one entry
    # (the OMR variant). T. Nagar is seed-only and correctly absent.
    assert len(known) == 1
    assert "OMR" in known[0] or "omr" in known[0].lower()
