"""Local, TMDB-free movie poster resolution.

The running Streamlit app never performs a web search at runtime. Instead it
consults a small local manifest (``assets/posters/manifest.json``) that maps a
movie identity to a poster file a maintainer has already downloaded *and*
recorded a source URL and licence note for.

This layer never replaces the provider (BookMyShow / District) poster, which
remains the first choice. It only fills the gap that previously required a
TMDB API key, sitting just above the existing SVG placeholder:

    provider poster  ->  (TMDB, only if a key is set)  ->  local manifest  ->  placeholder

Keys are normalised with the same ``normalize`` used for a movie card's key, so
a manifest entry lines up with the discovered movie regardless of punctuation
or case. Files are read once and returned as a base64 data URI, because
Streamlit's HTML ``<img>`` cannot read arbitrary local filesystem paths.
"""

from __future__ import annotations

import base64
import json
import mimetypes
from functools import lru_cache
from pathlib import Path

from seatfinder.catalog import normalize

_POSTER_DIR = Path(__file__).resolve().parent.parent / "assets" / "posters"
_MANIFEST = _POSTER_DIR / "manifest.json"


@lru_cache(maxsize=1)
def _load_manifest() -> dict[str, dict]:
    """Load and index the manifest by normalised movie key (cached once)."""
    try:
        raw = json.loads(_MANIFEST.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    entries = raw.get("posters", {}) if isinstance(raw, dict) else {}
    indexed: dict[str, dict] = {}
    if isinstance(entries, dict):
        for key, entry in entries.items():
            if isinstance(entry, dict) and entry.get("file"):
                indexed[normalize(key)] = entry
    return indexed


@lru_cache(maxsize=512)
def _encode(path_str: str) -> str | None:
    """Return a file as a base64 data URI, or None if it cannot be read."""
    path = Path(path_str)
    try:
        data = path.read_bytes()
    except OSError:
        return None
    mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
    encoded = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def local_poster(title: str) -> str | None:
    """Verified local poster for ``title`` as a data URI, or None if absent.

    Returns None when there is no manifest entry or the referenced file is
    missing, so the caller falls back to the placeholder gracefully.
    """
    entry = _load_manifest().get(normalize(title))
    if not entry:
        return None
    path = _POSTER_DIR / str(entry["file"])
    if not path.is_file():
        return None
    return _encode(str(path))


def has_local_poster(title: str) -> bool:
    return local_poster(title) is not None


def reset_cache() -> None:
    """Drop cached manifest/encodings (used by the sync tool and tests)."""
    _load_manifest.cache_clear()
    _encode.cache_clear()
