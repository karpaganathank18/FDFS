"""Tests for the TMDB-free local poster manifest resolver.

These tests are self-contained: they build their own temporary manifests and
small, valid, in-memory PNG images under ``tmp_path`` and point the resolver at
that temporary directory. Nothing here depends on the maintainer's locally
downloaded posters, which are intentionally git-ignored (see
``assets/posters/README.md``) and absent from a fresh checkout.

A single opt-in check (``test_real_downloaded_posters_resolve``) verifies the
maintainer's actual downloaded posters. It runs only when
``SEATFINDER_VERIFY_LOCAL_POSTERS=1`` is set, so the default suite passes with
or without those images present.
"""

from __future__ import annotations

import base64
import json
import os
import struct
import zlib

import pytest

from app_ui import posters_local


def _png(rgb: tuple[int, int, int] = (0, 0, 0)) -> bytes:
    """Build a valid, original 1x1 RGB PNG for the given colour.

    Generating the bytes (rather than shipping an image) keeps the tests free
    of any committed binary fixture while still exercising real PNG decoding;
    distinct colours yield distinct files for the caching tests.
    """

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    signature = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)  # 1x1, 8-bit, RGB
    raw_scanline = b"\x00" + bytes(rgb)  # filter byte + one RGB pixel
    idat = zlib.compress(raw_scanline)
    return (
        signature + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")
    )


# A representative valid PNG reused where the exact pixels do not matter.
_PNG = _png((31, 63, 127))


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


# ---------------------------------------------------------------------------
# Valid manifest: structure, mapping, aliases, resolution and decoding
# ---------------------------------------------------------------------------


def test_valid_manifest_resolves_mapped_titles(poster_dir):
    """A well-formed manifest maps each title to its poster file, and two
    aliases that point at the same file resolve to the same image."""
    (poster_dir / "hail.png").write_bytes(_PNG)
    _write_manifest(
        poster_dir,
        {
            "Hail Mary": {
                "file": "hail.png",
                "source_url": "user-provided",
                "license": "test image",
                "year": "2026",
            },
            "Project Hail Mary": {"file": "hail.png"},  # alias -> same file
        },
    )
    primary = posters_local.local_poster("Hail Mary")
    alias = posters_local.local_poster("Project Hail Mary")
    assert primary is not None
    assert primary.startswith("data:image/png;base64,")
    assert alias == primary  # alias resolves to the identical poster


def test_title_match_is_case_and_punctuation_insensitive(poster_dir):
    (poster_dir / "dd.png").write_bytes(_PNG)
    _write_manifest(poster_dir, {"Avengers: Doomsday": {"file": "dd.png"}})
    # Different punctuation/case still resolves (normalised like a card key).
    assert posters_local.local_poster("avengers doomsday") is not None


def test_local_poster_returns_data_uri_when_file_present(poster_dir):
    (poster_dir / "train.png").write_bytes(_PNG)
    _write_manifest(poster_dir, {"Train": {"file": "train.png"}})
    uri = posters_local.local_poster("Train")
    assert uri is not None
    assert uri.startswith("data:image/png;base64,")
    assert posters_local.has_local_poster("Train") is True


def test_resolved_uri_decodes_back_to_original_image(poster_dir):
    """The data URI must base64-decode to exactly the bytes on disk, proving
    the resolver reads and encodes the real image."""
    image = _png((10, 20, 30))
    (poster_dir / "a.png").write_bytes(image)
    _write_manifest(poster_dir, {"A": {"file": "a.png"}})
    uri = posters_local.local_poster("A")
    assert uri is not None
    _, _, encoded = uri.partition("base64,")
    assert base64.b64decode(encoded) == image


# ---------------------------------------------------------------------------
# Missing / unknown / invalid -> graceful None (caller shows the placeholder)
# ---------------------------------------------------------------------------


def test_no_manifest_returns_none(poster_dir):
    """No manifest at all -> None, so the UI falls back to its placeholder."""
    assert posters_local.local_poster("Anything") is None


def test_unknown_title_returns_none(poster_dir):
    """A title with no manifest entry (wrong movie identity) -> None."""
    (poster_dir / "a.png").write_bytes(_PNG)
    _write_manifest(poster_dir, {"Known Title": {"file": "a.png"}})
    assert posters_local.local_poster("Totally Different Movie") is None


def test_missing_file_falls_back_to_none(poster_dir):
    """Entry present but the referenced image is absent -> None."""
    _write_manifest(poster_dir, {"Ghost": {"file": "does-not-exist.jpg"}})
    assert posters_local.local_poster("Ghost") is None
    assert posters_local.has_local_poster("Ghost") is False


def test_entry_without_file_is_ignored(poster_dir):
    _write_manifest(poster_dir, {"NoFile": {"source_url": "x"}})
    assert posters_local.local_poster("NoFile") is None


def test_invalid_manifest_json_returns_none(poster_dir):
    """Corrupt JSON must not raise; the resolver degrades to None."""
    (poster_dir / "manifest.json").write_text("{ not valid json", encoding="utf-8")
    posters_local.reset_cache()
    assert posters_local.local_poster("Anything") is None


def test_manifest_with_wrong_shape_is_ignored(poster_dir):
    """A structurally wrong manifest (``posters`` is not a mapping) -> None."""
    (poster_dir / "manifest.json").write_text(
        json.dumps({"posters": ["not", "a", "mapping"]}), encoding="utf-8"
    )
    posters_local.reset_cache()
    assert posters_local.local_poster("Anything") is None


# ---------------------------------------------------------------------------
# Caching: the manifest and encoded images are cached until reset_cache()
# ---------------------------------------------------------------------------


def test_manifest_is_cached_until_reset(poster_dir):
    (poster_dir / "a.png").write_bytes(_PNG)
    (poster_dir / "manifest.json").write_text(
        json.dumps({"posters": {"A": {"file": "a.png"}}}), encoding="utf-8"
    )
    posters_local.reset_cache()
    assert posters_local.local_poster("A") is not None

    # Drop the entry on disk but keep the cached manifest in memory.
    (poster_dir / "manifest.json").write_text(
        json.dumps({"posters": {}}), encoding="utf-8"
    )
    assert posters_local.local_poster("A") is not None  # served from cache

    posters_local.reset_cache()
    assert posters_local.local_poster("A") is None  # cache cleared -> disk wins


def test_encoding_is_cached_until_reset(poster_dir):
    image = poster_dir / "a.png"
    image.write_bytes(_png((255, 0, 0)))
    _write_manifest(poster_dir, {"A": {"file": "a.png"}})  # resets cache
    first = posters_local.local_poster("A")
    assert first is not None

    # Replace the bytes at the same path without clearing the cache.
    image.write_bytes(_png((0, 0, 255)))
    assert posters_local.local_poster("A") == first  # cached encoding reused

    posters_local.reset_cache()
    assert posters_local.local_poster("A") != first  # now reflects new bytes


# ---------------------------------------------------------------------------
# Real, shipped manifest (tracked in git; references no untracked images here)
# ---------------------------------------------------------------------------


def test_real_manifest_leaves_provider_poster_movies_unmapped():
    """Provider-poster movies must have no local override (keep provider art).

    These titles have no manifest entry, so resolution stops before any file
    access; the assertion holds with or without downloaded posters present.
    """
    posters_local.reset_cache()
    try:
        for title in ("Avengers: Doomsday", "Dune: Part Three", "Train"):
            assert posters_local.local_poster(title) is None
    finally:
        posters_local.reset_cache()


# ---------------------------------------------------------------------------
# Opt-in: verify the maintainer's actual downloaded posters.
#
# Skipped by default so the automated suite passes on a clean checkout that
# ships no poster images. Run it explicitly against your local assets with:
#   SEATFINDER_VERIFY_LOCAL_POSTERS=1  python -m pytest tests/test_posters_local.py
# ---------------------------------------------------------------------------


@pytest.mark.skipif(
    os.environ.get("SEATFINDER_VERIFY_LOCAL_POSTERS") != "1",
    reason="set SEATFINDER_VERIFY_LOCAL_POSTERS=1 to verify local downloaded posters",
)
def test_real_downloaded_posters_resolve():
    """Every title in the shipped manifest resolves to a real, decodable image
    in the local posters directory."""
    raw = json.loads(posters_local._MANIFEST.read_text(encoding="utf-8"))
    entries = raw.get("posters", {})
    if not entries:
        pytest.skip(
            "local poster manifest is empty (no local poster images configured)"
        )
    posters_local.reset_cache()
    try:
        for title in entries:
            uri = posters_local.local_poster(title)
            assert uri is not None, f"no local poster resolved for {title!r}"
            assert uri.startswith("data:image/")
    finally:
        posters_local.reset_cache()
