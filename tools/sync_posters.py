#!/usr/bin/env python3
"""Offline poster-sync workflow for SeatFinder (TMDB-free).

The running app never searches the web. This maintainer tool lets you add a
poster you are permitted to use to ``assets/posters/`` and record its source
and licence in ``manifest.json``. It only downloads a URL you pass explicitly:
it performs no web search, bypasses no access restriction, and adds no paid API
or API key (standard library only).

Usage (from the project root):

    python tools/sync_posters.py add --title "Movie" --url URL \
        --source PAGE --license "note" [--year 2026] [--force]
    python tools/sync_posters.py verify
    python tools/sync_posters.py list
"""

from __future__ import annotations

import argparse
import json
import mimetypes
import re
import sys
import urllib.request
from pathlib import Path

POSTER_DIR = Path(__file__).resolve().parent.parent / "assets" / "posters"
MANIFEST = POSTER_DIR / "manifest.json"

_EXT_BY_MIME = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
}


def _load() -> dict:
    try:
        data = json.loads(MANIFEST.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("posters", {})
    return data


def _save(data: dict) -> None:
    MANIFEST.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _slug(title: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")
    return slug or "poster"


def _download(url: str) -> tuple[bytes, str]:
    if not url.startswith(("http://", "https://")):
        raise ValueError("URL must start with http:// or https://")
    request = urllib.request.Request(
        url, headers={"User-Agent": "SeatFinder-poster-sync"}
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        content_type = (
            (response.headers.get("Content-Type") or "").split(";")[0].strip()
        )
        return response.read(), content_type


def cmd_add(args: argparse.Namespace) -> int:
    POSTER_DIR.mkdir(parents=True, exist_ok=True)
    data = _load()
    if args.title in data["posters"] and not args.force:
        print(f"'{args.title}' already in manifest; pass --force to replace.")
        return 1
    try:
        blob, content_type = _download(args.url)
    except Exception as exc:  # noqa: BLE001
        print(f"Download failed: {exc}")
        return 1
    if content_type and not content_type.startswith("image/"):
        print(f"Refusing: URL returned '{content_type}', not an image.")
        return 1
    ext = (
        _EXT_BY_MIME.get(content_type)
        or mimetypes.guess_extension(content_type or "")
        or ".jpg"
    )
    filename = f"{_slug(args.title)}{ext}"
    (POSTER_DIR / filename).write_bytes(blob)
    data["posters"][args.title] = {
        "file": filename,
        "source_url": args.source or args.url,
        "license": args.license,
        "year": args.year or "",
    }
    _save(data)
    print(f"Saved {filename} ({len(blob)} bytes) and recorded '{args.title}'.")
    return 0


def cmd_verify(_args: argparse.Namespace) -> int:
    data = _load()
    missing = []
    for title, entry in data["posters"].items():
        path = POSTER_DIR / str(entry.get("file", ""))
        if not path.is_file():
            missing.append(title)
    if missing:
        print("Missing poster files for:")
        for title in missing:
            print(f"  - {title}")
        return 1
    print(f"All {len(data['posters'])} manifest poster(s) present.")
    return 0


def cmd_list(_args: argparse.Namespace) -> int:
    data = _load()
    if not data["posters"]:
        print("No local posters recorded. Provider posters / placeholders are used.")
        return 0
    for title, entry in data["posters"].items():
        print(f"{title}")
        print(f"  file:    {entry.get('file')}")
        print(f"  source:  {entry.get('source_url')}")
        print(f"  license: {entry.get('license')}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Sync local movie posters (TMDB-free)."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    add = sub.add_parser("add", help="download a permitted poster and record it")
    add.add_argument("--title", required=True)
    add.add_argument("--url", required=True, help="direct image URL you may use")
    add.add_argument("--source", default="", help="page the asset came from")
    add.add_argument("--license", required=True, help="usage permission / licence note")
    add.add_argument("--year", default="")
    add.add_argument("--force", action="store_true")
    add.set_defaults(func=cmd_add)

    verify = sub.add_parser("verify", help="check manifest files exist")
    verify.set_defaults(func=cmd_verify)

    listing = sub.add_parser("list", help="list recorded posters")
    listing.set_defaults(func=cmd_list)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
