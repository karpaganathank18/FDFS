"""Optional, manually-run updater for the bundled city theatre catalogue.

This is NOT used by the app or the tests and makes no automatic network calls.
Run it by hand to refresh ``assets/theatres/<city>.json`` from OpenStreetMap
(amenity=cinema), which is open data under the ODbL. It merges newly found
venue names into the existing file, keeping existing entries and metadata, and
de-duplicates by the same normalised-name tokens the app uses.

Usage (from the project root):

    .\\.venv\\Scripts\\python.exe -m tools.update_theatre_catalog chennai

Attribution: cinema data (c) OpenStreetMap contributors, ODbL
(https://www.openstreetmap.org/copyright). Review OSM's licence before
redistributing. Do not point this at a provider (BookMyShow/District) directory:
those are proprietary and must not be scraped or redistributed.
"""

from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request
from pathlib import Path

# Rough bounding boxes (south, west, north, east) for supported cities.
_CITY_BBOX: dict[str, tuple[float, float, float, float]] = {
    "chennai": (12.80, 80.00, 13.30, 80.35),
}
_ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets" / "theatres"
_OVERPASS = "https://overpass-api.de/api/interpreter"


def _normalize(text: str) -> str:
    # Local, dependency-free normalisation that mirrors seatfinder.catalog.
    import re

    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _canon(name: str, city: str) -> frozenset[str]:
    return frozenset(set(_normalize(name).split()) - set(_normalize(city).split()))


def _fetch_osm_names(city: str, bbox: tuple[float, float, float, float]) -> list[str]:
    s, w, n, e = bbox
    query = (
        f"[out:json][timeout:25];("
        f'node["amenity"="cinema"]({s},{w},{n},{e});'
        f'way["amenity"="cinema"]({s},{w},{n},{e});'
        f'relation["amenity"="cinema"]({s},{w},{n},{e}););out center tags;'
    )
    url = _OVERPASS + "?data=" + urllib.parse.quote(query)
    request = urllib.request.Request(url, headers={"User-Agent": "FDFS-catalogue/1.0"})
    with urllib.request.urlopen(request, timeout=60) as response:
        data = json.load(response)
    names = {
        (el.get("tags") or {}).get("name", "").strip()
        for el in data.get("elements", [])
    }
    return sorted(n for n in names if n)


def update(city: str) -> int:
    city_key = _normalize(city)
    bbox = _CITY_BBOX.get(city_key)
    if bbox is None:
        print(f"No bounding box configured for '{city}'. Add one to _CITY_BBOX.")
        return 2

    try:
        found = _fetch_osm_names(city, bbox)
    except Exception as exc:  # noqa: BLE001 - this is a manual, best-effort tool
        print(f"OpenStreetMap fetch failed: {exc}")
        return 1
    print(f"OpenStreetMap returned {len(found)} named cinema(s) for {city}.")

    path = _ASSETS_DIR / f"{city_key}.json"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = {"city": city.title(), "theatres": []}
    existing = doc.get("theatres") or []
    have = {_canon(t.get("name", ""), city) for t in existing if isinstance(t, dict)}

    added = 0
    for name in found:
        key = _canon(name, city)
        if key and key not in have:
            existing.append({"name": name, "source": "OpenStreetMap (ODbL)"})
            have.add(key)
            added += 1
    doc["theatres"] = existing
    doc.setdefault(
        "licence",
        "Includes data (c) OpenStreetMap contributors, ODbL; venue names factual.",
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Added {added} new theatre(s); {len(existing)} total in {path}.")
    print("Review the file and licence/attribution before committing.")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if not args:
        print("Usage: python -m tools.update_theatre_catalog <city>  (e.g. chennai)")
        return 2
    return update(args[0])


if __name__ == "__main__":  # pragma: no cover - manual tool
    raise SystemExit(main())
