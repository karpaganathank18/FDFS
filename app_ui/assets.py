"""Loading of local UI assets (city landmark SVGs)."""

from __future__ import annotations

import base64
from functools import lru_cache
from pathlib import Path

_ASSETS = Path(__file__).resolve().parent.parent / "assets"
_CITIES = _ASSETS / "cities"

# Popular cities for the picker: (display label, catalog city name, svg stem).
# The display label can differ from the catalog name (e.g. "Delhi-NCR"/"Delhi").
POPULAR_CITIES: list[tuple[str, str, str]] = [
    ("Mumbai", "Mumbai", "mumbai"),
    ("Delhi-NCR", "Delhi", "delhi"),
    ("Bengaluru", "Bengaluru", "bengaluru"),
    ("Hyderabad", "Hyderabad", "hyderabad"),
    ("Chandigarh", "Chandigarh", "chandigarh"),
    ("Ahmedabad", "Ahmedabad", "ahmedabad"),
    ("Pune", "Pune", "pune"),
    ("Chennai", "Chennai", "chennai"),
    ("Kolkata", "Kolkata", "kolkata"),
    ("Kochi", "Kochi", "kochi"),
]

_STEM_BY_CITY = {catalog: stem for _label, catalog, stem in POPULAR_CITIES}


@lru_cache(maxsize=64)
def _read_svg(stem: str) -> str:
    path = _CITIES / f"{stem}.svg"
    if not path.exists():
        path = _CITIES / "generic.svg"
    return path.read_text(encoding="utf-8")


def landmark_svg(city_name: str) -> str:
    """Return the inline SVG markup for a city (generic fallback if unknown)."""
    stem = _STEM_BY_CITY.get(city_name, "generic")
    return _read_svg(stem)


def landmark_data_uri(city_name: str, color: str = "#9aa0aa") -> str:
    """Return the landmark SVG as a colour-baked data URI for an ``<img src>``.

    We substitute the SVG's ``currentColor`` with an explicit colour because an
    ``<img>`` cannot inherit CSS colour the way inline SVG can. Rendering via
    ``<img>`` is more reliable: Streamlit's HTML sanitiser may drop inline
    ``<svg>`` but keeps ``<img>``.
    """
    svg = landmark_svg(city_name).replace("currentColor", color)
    encoded = base64.b64encode(svg.encode("utf-8")).decode("ascii")
    return f"data:image/svg+xml;base64,{encoded}"
