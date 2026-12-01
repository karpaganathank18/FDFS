"""Movie poster resolution with a safe fallback chain.

Order of preference:

1. A poster URL the provider already gave us (free, no extra request).
2. TMDB (The Movie Database), *only* if an API key is configured. TMDB is
   optional: without a key, SeatFinder still works and simply shows a
   placeholder.
3. An elegant inline-SVG placeholder built from the movie title.

This module deliberately does **not** import Streamlit, so it stays easy to
test. The Streamlit layer wraps :func:`resolve_poster` with ``st.cache_data``
so posters are fetched once and reused across reruns.

TMDB attribution: this product uses the TMDB API but is not endorsed or
certified by TMDB. See https://www.themoviedb.org/ . Poster images are served
from TMDB's image CDN; we never redistribute them.
"""

from __future__ import annotations

import base64
import json
import os
import urllib.parse
import urllib.request
from collections.abc import Callable
from functools import lru_cache

TMDB_SEARCH_URL = "https://api.themoviedb.org/3/search/movie"
TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p/w500"

# A source label travels with each poster so the UI can caption it if needed.
SOURCE_PROVIDER = "provider"
SOURCE_TMDB = "tmdb"
SOURCE_PLACEHOLDER = "placeholder"


def tmdb_api_key(explicit: str | None = None) -> str | None:
    """Return a TMDB key from an explicit value or the TMDB_API_KEY env var."""
    return explicit or os.environ.get("TMDB_API_KEY") or None


def _http_get_json(url: str, timeout: float = 8.0) -> dict:
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _norm(value: str) -> str:
    return "".join(ch for ch in (value or "").casefold() if ch.isalnum())


def _tmdb_search(title: str, year: str | None, api_key: str) -> list[dict]:
    """Call TMDB's movie search and return the raw results list.

    Uses ``primary_release_year`` (and ``year``) to bias the match towards the
    correct film when several share a title. Any network/parse error returns an
    empty list so the caller falls back to a placeholder rather than crashing.
    """
    if not title or not api_key:
        return []
    params = {
        "api_key": api_key,
        "query": title,
        "include_adult": "false",
        "language": "en-US",
    }
    if year:
        params["primary_release_year"] = year
        params["year"] = year
    url = f"{TMDB_SEARCH_URL}?{urllib.parse.urlencode(params)}"
    try:
        payload = _http_get_json(url)
    except Exception:  # noqa: BLE001 - any network/parse issue -> no poster
        return []
    results = payload.get("results") if isinstance(payload, dict) else None
    return results or []


def _best_match(results: list[dict], title: str, year: str | None) -> dict | None:
    """Pick the best TMDB result for a title/year, requiring a poster image.

    Preference: exact title *and* year, then exact title, then matching year,
    then the first result that actually has a poster.
    """
    posters = [r for r in results if r.get("poster_path")]
    if not posters:
        return None
    wanted = _norm(title)

    def result_year(result: dict) -> str | None:
        date = result.get("release_date") or ""
        return date[:4] if len(date) >= 4 else None

    exact = [
        r for r in posters if _norm(r.get("title") or r.get("name") or "") == wanted
    ]
    if year:
        for r in exact:
            if result_year(r) == year:
                return r
    if exact:
        return exact[0]
    if year:
        for r in posters:
            if result_year(r) == year:
                return r
    return posters[0]


@lru_cache(maxsize=2048)
def tmdb_poster_url(title: str, year: str | None, api_key: str) -> str | None:
    """Look up and cache a poster URL on TMDB by title (and optional year).

    Results are cached in-process (keyed by title/year/key) so the same movie
    is not requested twice across reruns.
    """
    best = _best_match(_tmdb_search(title, year, api_key), title, year)
    if not best:
        return None
    poster_path = best.get("poster_path")
    return f"{TMDB_IMAGE_BASE}{poster_path}" if poster_path else None


def _initials(title: str) -> str:
    words = [w for w in title.replace(":", " ").split() if w]
    if not words:
        return "?"
    if len(words) == 1:
        return words[0][:2].upper()
    return (words[0][0] + words[1][0]).upper()


def placeholder_svg(title: str) -> str:
    """Build a dark, cinematic SVG placeholder showing the title's initials."""
    initials = _initials(title)
    safe = title.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return (
        "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 300 450'>"
        "<defs><linearGradient id='g' x1='0' y1='0' x2='1' y2='1'>"
        "<stop offset='0' stop-color='#1d1d26'/>"
        "<stop offset='1' stop-color='#121218'/></linearGradient></defs>"
        "<rect width='300' height='450' fill='url(#g)'/>"
        "<rect x='0.5' y='0.5' width='299' height='449' fill='none' "
        "stroke='#2a2a36'/>"
        "<circle cx='150' cy='186' r='54' fill='none' stroke='#E9B45C' "
        "stroke-width='2'/>"
        f"<text x='150' y='200' text-anchor='middle' font-family='Inter,"
        f"Arial,sans-serif' font-size='44' fill='#E9B45C'>{initials}</text>"
        "<text x='150' y='300' text-anchor='middle' font-family='Inter,"
        "Arial,sans-serif' font-size='16' fill='#8a8a96'>SeatFinder</text>"
        f"<title>{safe}</title></svg>"
    )


def placeholder_data_uri(title: str) -> str:
    """Return the placeholder SVG as a data URI usable in an <img src>."""
    svg = placeholder_svg(title)
    encoded = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{encoded}"


def resolve_poster(
    title: str,
    *,
    provider_url: str | None = None,
    year: str | None = None,
    api_key: str | None = None,
    tmdb_lookup: Callable[..., str | None] = tmdb_poster_url,
) -> tuple[str, str]:
    """Resolve the best available poster. Returns ``(url_or_data_uri, source)``.

    The returned value is always safe to drop into an HTML ``<img src=...>``:
    a real URL for provider/TMDB posters, or a self-contained data URI for the
    placeholder.
    """
    if provider_url and provider_url.startswith(("http://", "https://")):
        return provider_url, SOURCE_PROVIDER
    key = tmdb_api_key(api_key)
    if key:
        url = tmdb_lookup(title, year, key)
        if url:
            return url, SOURCE_TMDB
    return placeholder_data_uri(title), SOURCE_PLACEHOLDER
