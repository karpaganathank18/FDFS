"""Tests for the TMDB-free local poster manifest resolver."""

from __future__ import annotations

import json

import pytest

from app_ui import posters_local

# A 1x1 PNG, enough to prove the file is read and base64-encoded.
_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
    "890000000a49444154789c6360000002000154a24f5f0000000049454e44ae426082"
)


@pytest.fixture
def poster_dir(tmp_path, monkeypatch):
    """Point the resolver at a temporary posters dir with a clean cache."""
    monkeypatch.setattr(posters_local, "_POSTER_DIR", tmp_path)
    monkeypatch.setattr(posters_local, "_MANIFEST", tmp_path / "manifest.json")
    posters_local.reset_cache()
    yield tmp_path
    posters_local.reset_cache()


def _write_manifest(poster_dir, mapping):
    (poster_dir / "manifest.json").write_text(
        json.dumps({"posters": mapping}), encoding="utf-8"
    )
    posters_local.reset_cache()


@pytest.mark.parametrize(
    "title",
    [
        "AOT - Aakasamlo Oka Tara",
        "Aakasamlo Oka Tara",
        "Godzilla Minus Zero",
        "Hail Mary",
        "Project Hail Mary",
        "Jailer 2",
        "Ramayana",
        "Scene",
        "You Can See Everything",
    ],
)
def test_real_manifest_supplied_posters_resolve(title):
    """The shipped manifest maps each user-supplied title to a real image."""
    posters_local.reset_cache()
    try:
        uri = posters_local.local_poster(title)
        assert uri is not None, f"no local poster resolved for {title!r}"
        assert uri.startswith("data:image/")
    finally:
        posters_local.reset_cache()


def test_real_manifest_leaves_provider_poster_movies_unmapped():
    """Provider-poster movies must have no local override (keep provider art)."""
    posters_local.reset_cache()
    try:
        for title in ("Avengers: Doomsday", "Dune: Part Three", "Train"):
            assert posters_local.local_poster(title) is None
    finally:
        posters_local.reset_cache()


def test_no_manifest_returns_none(poster_dir):
    assert posters_local.local_poster("Anything") is None


def test_local_poster_returns_data_uri_when_file_present(poster_dir):
    (poster_dir / "train.png").write_bytes(_PNG)
    _write_manifest(poster_dir, {"Train": {"file": "train.png"}})
    uri = posters_local.local_poster("Train")
    assert uri is not None
    assert uri.startswith("data:image/png;base64,")
    assert posters_local.has_local_poster("Train") is True


def test_title_match_is_case_and_punctuation_insensitive(poster_dir):
    (poster_dir / "dd.png").write_bytes(_PNG)
    _write_manifest(poster_dir, {"Avengers: Doomsday": {"file": "dd.png"}})
    # Different punctuation/case still resolves (normalised like a card key).
    assert posters_local.local_poster("avengers doomsday") is not None


def test_missing_file_falls_back_to_none(poster_dir):
    _write_manifest(poster_dir, {"Ghost": {"file": "does-not-exist.jpg"}})
    assert posters_local.local_poster("Ghost") is None


def test_entry_without_file_is_ignored(poster_dir):
    _write_manifest(poster_dir, {"NoFile": {"source_url": "x"}})
    assert posters_local.local_poster("NoFile") is None
