"""The local master theatre catalogue and the learned-theatre store per city.

Two cleanly separated bodies of data live behind this module:

* **Master catalogue** - a manually-reviewed, read-only UNION of known theatre
  *identities* for a city, combining what both monitored platforms (BookMyShow
  and District) list. It ships as a bundled JSON seed
  (``assets/theatres/<city>.json``) and can be extended by a user-supplied,
  manually-reviewed **local import** file (never by live scraping). Each entry
  carries a canonical identity plus any verified provider names/IDs, aliases,
  locality, address and verification date. Provider-specific fields are always
  OPTIONAL and are left empty rather than invented.
* **Learned store** - theatre *names* the app has already seen legitimately for
  a city: venues returned by the existing movie-scoped discovery, the user's
  saved favourites and theatres they have chosen. It lets the "Add theatres"
  dialog offer a theatre for monitoring *before* it lists the current movie.

Design notes:

* **City-scoped.** Entries are keyed by the normalised city name, so one city's
  catalogue never leaks into another.
* **Name-based identity.** FDFS matches a preferred theatre to provider shows by
  normalised word tokens (``seatfinder.filters.theatre_matches``), not by a
  provider theatre id. So the catalogue stores canonical names + verified
  aliases and de-duplicates by canonical token-set, keeping genuinely different
  branches apart ("AGS OMR" vs "AGS T. Nagar").
* **No fabrication.** Provider coverage and provider venue IDs are only ever
  present when a reviewed source supplied them. The shipped seed marks coverage
  "unverified"; it is never claimed to be complete.
* **Cheap and safe.** The learned store persists to a small JSON file in the
  per-user config directory (honouring ``SEATFINDER_CONFIG_DIR`` so tests stay
  isolated), cached in memory. Any read/write failure is swallowed - the
  catalogue is a convenience and must never break the dialog. A failed refresh
  preserves the last valid catalogue (the bundled seed always loads).
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta, timezone
from pathlib import Path

from platformdirs import user_config_dir

from seatfinder.catalog import normalize, slugify
from seatfinder.config import APP_NAME

CATALOG_FILENAME = "theatre_catalog.json"
# On-disk format version of the learned store (see ``_read``). Version 2 keeps
# per-theatre provider attribution and timestamps; version-1 (a bare
# ``{city: [names]}`` map) is migrated transparently on read.
LEARNED_VERSION = 2
_IST = timezone(timedelta(hours=5, minutes=30))


def _now_iso() -> str:
    return datetime.now(_IST).isoformat(timespec="seconds")


# A manually-reviewed local import lives here (optional). One file per city.
IMPORT_DIRNAME = "theatre_catalogue"
# Point this env var at a single reviewed catalogue file to import it without
# copying it into the config dir (handy for the import tool and tests).
IMPORT_ENV = "SEATFINDER_CATALOGUE_FILE"

# Bundled, read-only seed catalogues shipped with the app (one JSON per city).
# Kept entirely separate from the user's learned data (which lives in the config
# directory): the bundle is never written to, the learned store is never shipped.
_ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets" / "theatres"

_lock = threading.RLock()
# Cache keyed by the resolved file path, so changing SEATFINDER_CONFIG_DIR (in
# tests) transparently uses a different, isolated catalogue. Each value maps a
# normalised city key to ``{"theatres": [entry], "last_updated": str|None}``.
_cache: dict[str, dict[str, dict]] = {}
# Caches keyed by normalised city.
_bundled_cache: dict[str, list[str]] = {}
_bundle_entries_cache: dict[str, list[dict]] = {}
_bundle_meta_cache: dict[str, dict] = {}
_import_entries_cache: dict[str, list[dict]] = {}
_catalogue_cache: dict[str, list[dict]] = {}
_entry_index_cache: dict[str, dict[frozenset[str], dict]] = {}
_alias_index_cache: dict[str, dict[frozenset[str], frozenset[str]]] = {}


def _config_dir() -> Path:
    override = os.environ.get("SEATFINDER_CONFIG_DIR")
    return Path(override) if override else Path(user_config_dir(APP_NAME))


def _path() -> Path:
    return _config_dir() / CATALOG_FILENAME


def _city_key(city: str | None) -> str:
    return normalize(city or "")


def _canon(name: str, city: str | None) -> frozenset[str]:
    """Canonical token set for a venue (city words removed).

    Matches ``app_ui.theatres._canon`` so de-duplication here is consistent with
    the dialog's de-duplication.
    """
    return frozenset(set(normalize(name).split()) - set(normalize(city or "").split()))


def _clean_city_store(value: object) -> dict:
    """Normalise one city's learned record into ``{theatres, last_updated}``.

    Tolerates the version-1 shape (a bare list of names) and a per-theatre
    object carrying ``providers`` and ``last_seen``.
    """
    if isinstance(value, dict):
        raw = value.get("theatres")
        last_updated = value.get("last_updated")
    elif isinstance(value, list):
        raw, last_updated = value, None
    else:
        raw, last_updated = None, None
    theatres: list[dict] = []
    for item in raw or []:
        if isinstance(item, str) and item.strip():
            theatres.append({"name": item.strip(), "providers": [], "last_seen": None})
        elif isinstance(item, dict):
            name = str(item.get("name", "")).strip()
            if not name:
                continue
            providers = [
                str(p).strip().lower()
                for p in (item.get("providers") or [])
                if str(p).strip()
            ]
            theatres.append(
                {
                    "name": name,
                    "providers": list(dict.fromkeys(providers)),
                    "last_seen": item.get("last_seen")
                    if isinstance(item.get("last_seen"), str)
                    else None,
                }
            )
    return {
        "theatres": theatres,
        "last_updated": last_updated if isinstance(last_updated, str) else None,
    }


def _read(path: Path) -> dict[str, dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    # Version 2: {"version": 2, "cities": {city: {theatres, last_updated}}}.
    if isinstance(data.get("cities"), dict):
        return {str(k): _clean_city_store(v) for k, v in data["cities"].items()}
    # Version 1 (migrated): a bare {city: [names]} map.
    clean: dict[str, dict] = {}
    for city_key, names in data.items():
        if city_key == "version":
            continue
        if isinstance(names, list):
            clean[str(city_key)] = _clean_city_store(names)
    return clean


def _data() -> dict[str, dict]:
    key = str(_path())
    with _lock:
        if key not in _cache:
            _cache[key] = _read(_path())
        return _cache[key]


def _write(data: dict[str, dict]) -> None:
    path = _path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": LEARNED_VERSION, "cities": data}
        path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    except OSError:
        pass  # best-effort; the in-memory cache still serves this session


def _dedupe_by(
    names: Iterable[str], keyfn: Callable[[str], frozenset[str]]
) -> list[str]:
    """Collapse entries that share an identity key, keeping the longer name."""
    groups: dict[frozenset[str], str] = {}
    order: list[frozenset[str]] = []
    for name in names:
        clean = (name or "").strip()
        if not clean:
            continue
        key = keyfn(clean)
        if not key:
            continue
        if key not in groups:
            groups[key] = clean
            order.append(key)
        elif len(clean) > len(groups[key]):
            groups[key] = clean
    return [groups[key] for key in order]


def _dedupe(names: Iterable[str], city: str | None) -> list[str]:
    """De-duplicate by the plain canonical token set (no alias resolution)."""
    return _dedupe_by(names, lambda n: _canon(n, city))


def record_theatres(
    city: str | None,
    names: Iterable[str],
    *,
    provider: str | None = None,
    when: str | None = None,
) -> None:
    """Remember theatre names seen for ``city`` (merged, de-duplicated).

    This is how the master catalogue grows from permitted discovery. ``names``
    are the actual provider-returned venue names; ``provider`` (``"bms"`` /
    ``"district"``) records which platform listed them, so real per-provider
    coverage can be reported without guessing. De-duplication keeps the longer
    display name and unions providers for the same physical venue. A name-only
    call (the historical signature) still works and simply leaves coverage
    unknown for those names.
    """
    city_key = _city_key(city)
    if not city_key:
        return
    incoming = [n.strip() for n in names if isinstance(n, str) and n.strip()]
    if not incoming:
        return
    prov = (provider or "").strip().lower() or None
    stamp = when or _now_iso()
    with _lock:
        data = _data()
        store = data.get(city_key) or {"theatres": [], "last_updated": None}
        by_key: dict[frozenset[str], dict] = {}
        order: list[frozenset[str]] = []
        for entry in store["theatres"]:
            key = _canon(entry["name"], city)
            if key and key not in by_key:
                by_key[key] = entry
                order.append(key)
        changed = False
        for name in incoming:
            key = _canon(name, city)
            if not key:
                continue
            entry = by_key.get(key)
            if entry is None:
                by_key[key] = {
                    "name": name,
                    "providers": [prov] if prov else [],
                    "last_seen": stamp,
                }
                order.append(key)
                changed = True
            else:
                if len(name) > len(entry["name"]):
                    entry["name"] = name
                    changed = True
                if prov and prov not in entry["providers"]:
                    entry["providers"].append(prov)
                    changed = True
                entry["last_seen"] = stamp
        if changed:
            store["theatres"] = [by_key[key] for key in order]
            store["last_updated"] = stamp
            data[city_key] = store
            _write(data)


def mark_refreshed(city: str | None, when: str | None = None) -> None:
    """Record a successful catalogue refresh time for ``city`` (best effort).

    Used by the controlled refresh so the UI can show a real "last updated"
    even when a refresh confirmed the existing theatres and added nothing new.
    """
    city_key = _city_key(city)
    if not city_key:
        return
    with _lock:
        data = _data()
        store = data.get(city_key) or {"theatres": [], "last_updated": None}
        store["last_updated"] = when or _now_iso()
        data[city_key] = store
        _write(data)


def learned_last_updated(city: str | None) -> str | None:
    """The last time learned theatres were recorded for ``city`` (or None)."""
    store = _data().get(_city_key(city))
    return store.get("last_updated") if store else None


def _learned_entries(city: str | None) -> list[dict]:
    """The learned theatre records for ``city`` (name + providers + last_seen)."""
    store = _data().get(_city_key(city))
    return list(store["theatres"]) if store else []


# --------------------------------------------------------------------------- #
# Master-catalogue entry parsing (bundled seed + optional reviewed import)
# --------------------------------------------------------------------------- #


def _parse_provider(raw: object) -> dict | None:
    """A per-provider record ``{name, venue_id}`` or None. Never invents values."""
    if not isinstance(raw, dict):
        return None
    name = str(raw.get("name") or "").strip() or None
    venue_id = raw.get("venue_id")
    venue_id = str(venue_id).strip() if venue_id not in (None, "") else None
    if name is None and venue_id is None:
        return None
    return {"name": name, "venue_id": venue_id}


def _parse_entry(raw: object, default_verified: str | None) -> dict | None:
    """Normalise one theatre record into the master-catalogue entry shape.

    A bare string is accepted (name only). Missing optional fields stay empty;
    no provider coverage or id is ever synthesised.
    """
    if isinstance(raw, str):
        name, aliases, raw = raw.strip(), [], {}
    elif isinstance(raw, dict):
        name = str(raw.get("name", "")).strip()
        aliases = [str(a).strip() for a in (raw.get("aliases") or []) if str(a).strip()]
    else:
        return None
    if not name:
        return None

    bms = _parse_provider(raw.get("bms"))
    district = _parse_provider(raw.get("district"))
    providers = [
        str(p).strip().lower() for p in (raw.get("providers") or []) if str(p).strip()
    ]
    if not providers:  # derive coverage only from explicit provider records
        if bms:
            providers.append("bms")
        if district:
            providers.append("district")
    source_urls = [
        str(u).strip() for u in (raw.get("source_urls") or []) if str(u).strip()
    ]
    return {
        "id": str(raw.get("id") or "").strip() or slugify(name),
        "name": name,
        "city": str(raw.get("city") or "").strip(),
        "locality": str(raw.get("locality") or raw.get("area") or "").strip(),
        "chain": str(raw.get("chain") or "").strip(),
        "address": str(raw.get("address") or "").strip() or None,
        "aliases": aliases,
        "bms": bms,
        "district": district,
        "providers": list(dict.fromkeys(providers)),
        "source_urls": source_urls,
        "last_verified": str(raw.get("last_verified") or "").strip()
        or default_verified,
        "needs_review": bool(raw.get("needs_review")),
    }


def _read_catalogue_doc(path: Path) -> dict:
    """Parse a catalogue JSON file into ``{meta, entries}``.

    A missing or invalid file yields empty content (never an error), so the app
    works on a city with no bundle and tolerates a corrupt file. A failed read
    therefore preserves whatever other (valid) source is available.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {"meta": {}, "entries": []}
    if not isinstance(data, dict):
        return {"meta": {}, "entries": []}
    theatres = data.get("theatres")
    if not isinstance(theatres, list):
        return {"meta": {}, "entries": []}
    default_verified = str(data.get("last_verified") or "").strip() or None
    entries: list[dict] = []
    for raw in theatres:
        entry = _parse_entry(raw, default_verified)
        if entry is not None:
            entries.append(entry)
    meta = {
        "last_verified": default_verified,
        "sources": data.get("sources") if isinstance(data.get("sources"), list) else [],
        "provider_coverage": str(data.get("provider_coverage") or "").strip() or None,
        "coverage_note": str(data.get("coverage_note") or "").strip() or None,
        "licence": str(data.get("licence") or "").strip() or None,
        "city": str(data.get("city") or "").strip() or None,
    }
    return {"meta": meta, "entries": entries}


def _bundle_doc(city: str | None) -> dict:
    city_key = _city_key(city)
    with _lock:
        if city_key not in _bundle_entries_cache:
            doc = (
                _read_catalogue_doc(_ASSETS_DIR / f"{city_key}.json")
                if city_key
                else {"meta": {}, "entries": []}
            )
            _bundle_entries_cache[city_key] = doc["entries"]
            _bundle_meta_cache[city_key] = doc["meta"]
        return {
            "meta": _bundle_meta_cache[city_key],
            "entries": _bundle_entries_cache[city_key],
        }


def _bundle_entries(city: str | None) -> list[dict]:
    return _bundle_doc(city)["entries"]


def _import_paths(city_key: str) -> list[Path]:
    paths: list[Path] = []
    env = os.environ.get(IMPORT_ENV)
    if env:
        paths.append(Path(env))
    paths.append(_config_dir() / IMPORT_DIRNAME / f"{city_key}.json")
    return paths


def _import_entries(city: str | None) -> list[dict]:
    """Entries from a manually-reviewed local import for ``city`` (may be empty).

    The import is additive and only applies to the matching city; a corrupt or
    wrong-city file is ignored, preserving the bundled seed.
    """
    city_key = _city_key(city)
    if not city_key:
        return []
    with _lock:
        if city_key not in _import_entries_cache:
            collected: list[dict] = []
            for path in _import_paths(city_key):
                doc = _read_catalogue_doc(path)
                doc_city = doc["meta"].get("city")
                if doc_city and _city_key(doc_city) != city_key:
                    continue  # a file that names a different city is skipped
                collected.extend(doc["entries"])
            _import_entries_cache[city_key] = collected
        return _import_entries_cache[city_key]


def _catalogue_entries(city: str | None) -> list[dict]:
    """The merged master catalogue (bundled seed + reviewed import), deduped.

    Deduplication is by :func:`canonical_key`, so an imported record that is the
    same physical venue as a seed entry merges into one; the record with more
    filled fields wins (so verified provider data from an import is kept),
    while distinct branches stay separate.
    """
    city_key = _city_key(city)
    with _lock:
        if city_key in _catalogue_cache:
            return _catalogue_cache[city_key]
    merged = _merge_entries([*_bundle_entries(city), *_import_entries(city)], city)
    with _lock:
        _catalogue_cache[city_key] = merged
    return merged


def _entry_fill_score(entry: dict) -> int:
    """How much verified information an entry carries (richer record wins)."""
    score = len(entry.get("aliases") or [])
    for key in ("locality", "chain", "address"):
        if entry.get(key):
            score += 1
    for key in ("bms", "district"):
        prov = entry.get(key)
        if isinstance(prov, dict):
            score += 2 + (1 if prov.get("venue_id") else 0)
    return score


def _merge_entries(entries: list[dict], city: str | None) -> list[dict]:
    """Collapse entries that share a canonical identity into one master record."""
    # Build an alias index from the raw entries first so spelling variants of
    # the same venue resolve to one identity during the merge.
    index = _build_alias_index(entries, city)

    def primary_key(entry: dict) -> frozenset[str]:
        key = _canon(entry["name"], city)
        return index.get(key, key)

    groups: dict[frozenset[str], dict] = {}
    order: list[frozenset[str]] = []
    for entry in entries:
        key = primary_key(entry)
        if not key:
            continue
        if key not in groups:
            groups[key] = entry
            order.append(key)
        else:
            groups[key] = _combine_entries(groups[key], entry)
    return [groups[key] for key in order]


def _combine_entries(base: dict, extra: dict) -> dict:
    """Merge two records for the same venue, never losing provider data.

    The entry with the richer field set is the primary; the other contributes
    any fields the primary lacks (aliases, locality, provider records, sources).
    """
    primary, other = (
        (base, extra)
        if _entry_fill_score(base) >= _entry_fill_score(extra)
        else (extra, base)
    )
    merged = dict(primary)
    # Keep the longer display name so a fuller label is preferred.
    if len(other["name"]) > len(merged["name"]):
        other_name = other["name"]
    else:
        other_name = None
    alias_pool = [*merged.get("aliases", []), *other.get("aliases", [])]
    # Remember both display names as aliases so matching works either way.
    alias_pool.append(other["name"])
    if other_name:
        alias_pool.append(merged["name"])
        merged["name"] = other_name
    seen: set[str] = {merged["name"].casefold()}
    merged["aliases"] = []
    for alias in alias_pool:
        low = alias.casefold()
        if alias and low not in seen:
            seen.add(low)
            merged["aliases"].append(alias)
    for key in ("locality", "chain", "address", "last_verified"):
        if not merged.get(key) and other.get(key):
            merged[key] = other[key]
    for key in ("bms", "district"):
        if not merged.get(key) and other.get(key):
            merged[key] = other[key]
    providers = [*merged.get("providers", [])]
    for prov in other.get("providers", []):
        if prov not in providers:
            providers.append(prov)
    merged["providers"] = providers
    sources = [*merged.get("source_urls", [])]
    for src in other.get("source_urls", []):
        if src not in sources:
            sources.append(src)
    merged["source_urls"] = sources
    merged["needs_review"] = bool(
        merged.get("needs_review") or other.get("needs_review")
    )
    return merged


def _build_alias_index(
    entries: list[dict], city: str | None
) -> dict[frozenset[str], frozenset[str]]:
    """Map each verified alias's canonical token set to its venue's PRIMARY key.

    Built ONLY from explicit ``aliases`` (never fuzzy similarity), so distinct
    branches are never merged. The first venue to claim an alias key wins, so an
    accidental overlap can never silently steal another venue's identity.
    """
    index: dict[frozenset[str], frozenset[str]] = {}
    for entry in entries:
        primary = _canon(entry["name"], city)
        if not primary:
            continue
        for alias in entry["aliases"]:
            variant = _canon(alias, city)
            if variant and variant != primary and variant not in index:
                index[variant] = primary
    return index


def _alias_index(city: str | None) -> dict[frozenset[str], frozenset[str]]:
    """Alias index over the whole master catalogue (seed + reviewed import)."""
    city_key = _city_key(city)
    with _lock:
        if city_key not in _alias_index_cache:
            _alias_index_cache[city_key] = _build_alias_index(
                [*_bundle_entries(city), *_import_entries(city)], city
            )
        return _alias_index_cache[city_key]


def _entry_index(city: str | None) -> dict[frozenset[str], dict]:
    """Map each master entry's primary canonical key to the entry itself."""
    city_key = _city_key(city)
    with _lock:
        if city_key not in _entry_index_cache:
            index: dict[frozenset[str], dict] = {}
            for entry in _catalogue_entries(city):
                key = _canon(entry["name"], city)
                if key and key not in index:
                    index[key] = entry
            _entry_index_cache[city_key] = index
        return _entry_index_cache[city_key]


def canonical_key(name: str, city: str | None) -> frozenset[str]:
    """A theatre's canonical identity, resolving verified catalogue aliases.

    Two names share an identity only when their canonical token sets are equal,
    or one is a *verified alias* of the other in the catalogue (e.g. the 'Navlur'
    and 'Navalur' spellings of AGS OMR). No fuzzy or substring matching is used,
    so different branches of a chain stay distinct.
    """
    key = _canon(name, city)
    return _alias_index(city).get(key, key)


def aliases_for(city: str | None, name: str) -> list[str]:
    """Verified alternate spellings for ``name`` from the master catalogue.

    Returns the canonical display name and every verified alias (including any
    known provider spelling) for the venue ``name`` resolves to, excluding
    ``name`` itself and collapsing spelling duplicates. Returns ``[]`` for a
    name the catalogue does not know (e.g. a hand-typed or freshly discovered
    venue), so nothing is ever invented.

    The UI attaches these to a :class:`~seatfinder.preferences.TheatrePreference`
    so the existing name-token matcher still recognises a venue listed under a
    different-but-verified spelling - without changing the search engine.
    """
    entry = _entry_index(city).get(canonical_key(name, city))
    if entry is None:
        return []
    variants = [entry["name"], *entry.get("aliases", [])]
    for key in ("bms", "district"):
        prov = entry.get(key)
        if isinstance(prov, dict) and prov.get("name"):
            variants.append(prov["name"])
    out: list[str] = []
    seen = {_canon(name, city)}
    for variant in variants:
        key = _canon(variant, city)
        if key and key not in seen:
            seen.add(key)
            out.append(variant)
    return out


def bundled_theatres(city: str | None) -> list[str]:
    """Read-only, pre-populated seed theatre names for ``city`` (may be empty).

    This is the bundled seed only (not the reviewed import); use
    :func:`known_theatres` for the full list offered in the dialog.
    """
    city_key = _city_key(city)
    if not city_key:
        return []
    with _lock:
        if city_key not in _bundled_cache:
            names = [entry["name"] for entry in _bundle_entries(city)]
            _bundled_cache[city_key] = _dedupe_by(
                names, lambda n: canonical_key(n, city)
            )
        return list(_bundled_cache[city_key])


def catalogue_theatres(city: str | None) -> list[str]:
    """All master-catalogue theatre names (bundled seed + reviewed import)."""
    names = [entry["name"] for entry in _catalogue_entries(city)]
    return _dedupe_by(names, lambda n: canonical_key(n, city))


def catalogue_entries(city: str | None) -> list[dict]:
    """The full structured master catalogue for ``city`` (a copy per call)."""
    return [dict(entry) for entry in _catalogue_entries(city)]


def learned_theatres(city: str | None) -> list[str]:
    """Only the user-learned theatre names for ``city`` (discovery / favourites)."""
    return [entry["name"] for entry in _learned_entries(city)]


def _provider_coverage(city: str | None) -> dict[frozenset[str], set[str]]:
    """Resolved identity -> set of providers that are known to list the venue.

    Combines verified provider records from the structured catalogue (seed +
    reviewed import) with provider attribution learned from permitted
    discovery, keyed by the alias-aware canonical identity so the same physical
    venue is counted once.
    """
    coverage: dict[frozenset[str], set[str]] = {}
    for entry in _catalogue_entries(city):
        key = canonical_key(entry["name"], city)
        coverage.setdefault(key, set()).update(entry.get("providers", []))
    for entry in _learned_entries(city):
        key = canonical_key(entry["name"], city)
        coverage.setdefault(key, set()).update(entry.get("providers", []))
    return coverage


def known_theatres(city: str | None) -> list[str]:
    """Known theatre names for ``city`` from permitted discovery and reviewed imports only.

    The bundled seed is intentionally excluded from this output. It is used only
    for alias resolution — so the same physical venue is correctly de-duplicated
    when two movies return slightly different spellings — but it is never
    automatically offered in the second dropdown. This prevents seed entries
    whose names differ from actual provider spellings from creating duplicate
    entries alongside the same venue in the first dropdown.

    Theatres accumulate here through three permitted sources:
    * Permitted movie-scoped discovery (``record_theatres``).
    * User-saved preferred theatres.
    * A manually-reviewed local import (``import_theatre_catalog.py``).
    """
    import_names = [e["name"] for e in _import_entries(city)]
    learned = learned_theatres(city)
    merged = [*import_names, *learned]
    return _dedupe_by(merged, lambda n: canonical_key(n, city))


def catalogue_metadata(city: str | None) -> dict:
    """Honest, display-ready facts about the master catalogue for ``city``.

    The catalogue is primarily discovery-derived: ``total_count`` is the unique
    known venues across permitted discovery (learned), the reviewed import and
    the bundled fallback seed. Per-provider counts reflect *real* coverage -
    verified provider records plus providers learned from discovery - and are
    left at zero ("unknown") rather than guessed. ``complete`` is always
    ``False``: a curated, non-exhaustive union never claims completeness.
    """
    entries = _catalogue_entries(city)
    meta = _bundle_doc(city)["meta"]
    coverage = _provider_coverage(city)
    bms = sum(1 for provs in coverage.values() if "bms" in provs)
    district = sum(1 for provs in coverage.values() if "district" in provs)
    both = sum(1 for provs in coverage.values() if {"bms", "district"} <= provs)
    verified = sum(1 for provs in coverage.values() if provs)
    learned = learned_theatres(city)

    # The discovery-derived catalogue is the primary source; the bundled seed is
    # an optional, clearly-identified fallback of unverified factual names.
    sources: list[str] = []
    if learned:
        sources.append("Learned from permitted discovery")
    if _import_entries(city):
        sources.append("Reviewed local import")
    if _bundle_entries(city):
        sources.append("Bundled fallback seed (unverified factual names)")

    coverage_label = meta.get("provider_coverage") or "unverified"
    if verified:
        coverage_label = "partially verified"
    return {
        "city": (meta.get("city") or (city or "")),
        # total_count is the real master-catalogue size (seed + import + learned).
        "total_count": len(known_theatres(city)),
        # count is the structured seed+import catalogue only (fallback + reviewed).
        "count": len(entries),
        "learned_count": len(learned),
        "imported_count": len(_import_entries(city)),
        "seed_count": len(_bundle_entries(city)),
        "bms_count": bms,
        "district_count": district,
        "both_count": both,
        "provider_verified_count": verified,
        "provider_coverage": coverage_label,
        "last_verified": meta.get("last_verified"),
        "last_updated": learned_last_updated(city),
        "sources": sources or ["Bundled fallback seed (unverified factual names)"],
        "needs_review": [e["name"] for e in entries if e.get("needs_review")],
        "complete": False,
    }


def refresh_catalogue(city: str | None = None) -> dict:
    """Re-read the catalogue from disk (bundle + reviewed import) and report it.

    This is the optional, controlled refresh: it loads from local files only and
    never touches a provider directory. If a reviewed import file has become
    invalid it is simply ignored, so the previous valid catalogue (the bundled
    seed at minimum) is preserved. Returns :func:`catalogue_metadata`.
    """
    reset_cache()
    return catalogue_metadata(city)


def reset_cache() -> None:
    """Drop the in-memory caches (used by tests after changing paths)."""
    with _lock:
        _cache.clear()
        _bundled_cache.clear()
        _bundle_entries_cache.clear()
        _bundle_meta_cache.clear()
        _import_entries_cache.clear()
        _catalogue_cache.clear()
        _entry_index_cache.clear()
        _alias_index_cache.clear()
