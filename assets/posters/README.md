# Local movie posters

SeatFinder shows posters in this priority order, with **no TMDB key required**:

1. **Provider poster** — the image URL BookMyShow / District return with a
   movie at runtime (subject to their applicable usage terms). This is
   automatic and needs nothing here.
2. **TMDB** — used *only* if `TMDB_API_KEY` happens to be set. Optional.
3. **Verified local poster** — an entry in `manifest.json` pointing at a file
   in this folder (empty in the public repository).
4. **Placeholder** — the built-in initials SVG, when nothing above is found.

## Why this folder is empty

Movie posters are copyrighted. A publicly reachable image — or fetching an
image at runtime for local display — is **not** a licence to download, commit,
or redistribute it inside this repository. Where redistribution permission is
unclear, we deliberately ship no image and fall back to runtime sources or the
built-in placeholder.

So out of the box the app relies on provider posters (which cover most
now-showing titles), optional TMDB when configured, and placeholders for the
rest. Local image files and poster caches are git-ignored. If you have explicit
permission to use a specific poster locally, add it with the sync tool below.

## Adding a poster

```powershell
# From the project root, with the app extra installed:
.\.venv\Scripts\python.exe tools\sync_posters.py add `
  --title "Avengers: Doomsday" `
  --url "https://official-source.example/poster.jpg" `
  --source "https://official-source.example/press" `
  --license "Promotional still, used with permission" `
  --year 2026
```

This downloads the image into `assets/posters/`, keeps the original quality,
and records the entry (file, source URL, licence, year) in `manifest.json`.

Other commands:

```powershell
tools\sync_posters.py verify     # check every manifest file exists and is readable
tools\sync_posters.py list       # list current manifest entries
```

The tool only fetches a URL you explicitly provide. It performs no web search,
does not bypass any access restriction, and adds no paid API or API key.

## How future movies get posters

- **Automatically:** newly discovered movies that carry a provider poster show
  it with no action needed.
- **Manually:** for a title with no provider poster, run `sync_posters.py add`
  once with a URL you are permitted to use. The entry is cached locally and
  reused on every rerun (no repeat downloads).
- Everything else keeps the placeholder.

## Manifest format

```json
{
  "posters": {
    "Movie Title": {
      "file": "movie-title.jpg",
      "source_url": "https://.../page",
      "license": "note about permission",
      "year": "2026"
    }
  }
}
```
