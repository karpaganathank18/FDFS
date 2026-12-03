"""Validate and install a manually-reviewed local theatre catalogue import.

This is the permitted, controlled way to extend the master catalogue when no
authorised provider API is available: a human reviews a city's theatre list
(from any permitted source), saves it as JSON in the same schema as the bundled
seed, and installs it with this tool. The app then merges it with the bundled
seed and anything learned from permitted movie-scoped discovery.

It makes **no network calls** and never scrapes a provider. It only reads a
local file you point it at, validates its shape, de-duplicates it, flags
anything ambiguous for your review, and - only if validation passes - copies it
into the per-user config directory. If validation fails it writes nothing, so a
previously installed, valid catalogue is preserved.

Usage (from the project root):

    .\\.venv\\Scripts\\python.exe -m tools.import_theatre_catalog reviewed_chennai.json
    .\\.venv\\Scripts\\python.exe -m tools.import_theatre_catalog reviewed.json --city chennai --dry-run

Input JSON shape (all provider fields optional; never invent them):

    {
      "city": "Chennai",
      "last_verified": "2025-06",
      "theatres": [
        {
          "name": "Kamala Cinemas",
          "locality": "Vadapalani",
          "aliases": ["Kamala", "Kamala Theatre"],
          "address": "...",                       // optional
          "bms": {"name": "Kamala Cinemas: Vadapalani", "venue_id": "..."},   // optional
          "district": {"name": "Kamala Cinemas", "venue_id": "..."},          // optional
          "providers": ["bms", "district"],        // optional verified coverage
          "source_urls": ["https://..."],          // optional
          "needs_review": false                     // optional
        }
      ]
    }
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from pathlib import Path

from platformdirs import user_config_dir

from app_ui import theatre_catalog as tc
from seatfinder.catalog import normalize
from seatfinder.config import APP_NAME


def _config_dir() -> Path:
    override = os.environ.get("SEATFINDER_CONFIG_DIR")
    return Path(override) if override else Path(user_config_dir(APP_NAME))


def _canon(name: str, city: str) -> frozenset[str]:
    return frozenset(set(normalize(name).split()) - set(normalize(city).split()))


def _validate(doc: object, city_arg: str | None) -> tuple[str, list[dict], list[str]]:
    """Return ``(city, entries, errors)``. Errors non-empty means do not install."""
    errors: list[str] = []
    if not isinstance(doc, dict):
        return "", [], ["Top-level JSON must be an object with a 'theatres' list."]
    city = (city_arg or str(doc.get("city") or "")).strip()
    if not city:
        errors.append("City is required (pass --city or add a 'city' field).")
    theatres = doc.get("theatres")
    if not isinstance(theatres, list) or not theatres:
        errors.append("'theatres' must be a non-empty list.")
        return city, [], errors

    entries: list[dict] = []
    for i, raw in enumerate(theatres):
        label = f"theatre #{i + 1}"
        if isinstance(raw, str):
            raw = {"name": raw}
        if not isinstance(raw, dict):
            errors.append(f"{label}: must be an object or a name string.")
            continue
        name = str(raw.get("name") or "").strip()
        if not name:
            errors.append(f"{label}: missing 'name'.")
            continue
        for field in ("aliases", "providers", "source_urls"):
            if field in raw and not isinstance(raw[field], list):
                errors.append(f"{label} ({name}): '{field}' must be a list.")
        for field in ("bms", "district"):
            if (
                field in raw
                and raw[field] is not None
                and not isinstance(raw[field], dict)
            ):
                errors.append(
                    f"{label} ({name}): '{field}' must be an object with "
                    "name/venue_id, or null."
                )
        entries.append(raw)
    return city, entries, errors


def _report_duplicates(entries: list[dict], city: str) -> list[list[str]]:
    """Group entries that share a canonical identity (they will merge into one)."""
    groups: dict[frozenset[str], list[str]] = {}
    order: list[frozenset[str]] = []
    for entry in entries:
        key = _canon(str(entry.get("name")), city)
        if not key:
            continue
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(str(entry.get("name")))
    return [groups[k] for k in order if len(groups[k]) > 1]


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def install(source: str, city_arg: str | None, dry_run: bool) -> int:
    path = Path(source)
    try:
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        print(f"Could not read '{source}': {exc}")
        return 1

    city, entries, errors = _validate(doc, city_arg)
    if errors:
        print("Validation failed; nothing was installed:")
        for err in errors:
            print(f"  - {err}")
        print("A previously installed catalogue (if any) is preserved.")
        return 2

    city_key = normalize(city)
    print(f"City: {city} ({len(entries)} reviewed entries).")

    duplicates = _report_duplicates(entries, city)
    for group in duplicates:
        print(f"  note: these will merge into one venue: {', '.join(group)}")

    flagged = [str(e.get("name")) for e in entries if e.get("needs_review")]
    for name in flagged:
        print(f"  review: '{name}' is flagged needs_review (kept, not merged).")

    # Count overlap with the bundled seed using the SAME alias-aware identity
    # resolver the app uses, so a reviewed record for a seeded venue is counted
    # as an update, not a new theatre.
    tc.reset_cache()
    seed_keys = {tc.canonical_key(n, city) for n in tc.bundled_theatres(city)}
    new = sum(
        1 for e in entries if tc.canonical_key(str(e["name"]), city) not in seed_keys
    )
    print(f"  overlap with bundled seed: {len(entries) - new}; new venues: {new}.")

    if dry_run:
        print("Dry run: validation passed; no file written.")
        return 0

    dest = _config_dir() / tc.IMPORT_DIRNAME / f"{city_key}.json"
    payload = {
        "city": city,
        "last_verified": str(doc.get("last_verified") or "").strip() or None,
        "sources": doc.get("sources") if isinstance(doc.get("sources"), list) else [],
        "provider_coverage": doc.get("provider_coverage"),
        "theatres": entries,
    }
    try:
        _atomic_write(dest, json.dumps(payload, indent=2, ensure_ascii=False))
    except OSError as exc:
        print(f"Install failed ({exc}); the previous catalogue is preserved.")
        return 1
    print(f"Installed to {dest}.")

    # Re-load through the app's own loader and report the resulting catalogue.
    meta = tc.refresh_catalogue(city)
    print(
        f"Master catalogue now: {meta['count']} theatres "
        f"(imported {meta['imported_count']}, learned {meta['learned_count']}); "
        f"provider coverage {meta['provider_coverage']}; "
        f"BookMyShow-verified {meta['bms_count']}, District-verified "
        f"{meta['district_count']}, both {meta['both_count']}."
    )
    if meta["needs_review"]:
        print(f"Flagged for review: {', '.join(meta['needs_review'])}.")
    print("Review the installed file before relying on it.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate and install a manually-reviewed theatre catalogue."
    )
    parser.add_argument("source", help="Path to the reviewed catalogue JSON file.")
    parser.add_argument("--city", default=None, help="City name (overrides the file).")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and report only; write nothing.",
    )
    args = parser.parse_args(argv)
    return install(args.source, args.city, args.dry_run)


if __name__ == "__main__":  # pragma: no cover - manual tool
    raise SystemExit(main())
