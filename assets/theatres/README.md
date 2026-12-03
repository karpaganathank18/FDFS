# Bundled city theatre catalogues (master catalogue seed)

Each `<city>.json` here is a **read-only master-catalogue seed**: a manually
reviewed UNION of known cinema *identities* for a city, intended to combine the
theatres listed by the two platforms FDFS monitors (BookMyShow and District).
It is **not** live ticket availability. At runtime the app merges this seed with
an optional reviewed local import and with what it learns from real,
movie-scoped discovery (the learned data lives in the per-user config
directory, never here).

## Entry schema (schema_version 2)

Every provider-specific field is **optional** and is left empty when it has not
been verified — it is never invented.

```jsonc
{
  "id": "kamala-cinemas",            // stable FDFS canonical identity (slug)
  "name": "Kamala Cinemas",          // canonical display name
  "city": "Chennai",
  "locality": "Vadapalani",
  "address": "…",                    // optional
  "chain": "…",                      // optional
  "aliases": ["Kamala", "Kamala Theatre"],   // verified alternate spellings
  "bms":      {"name": "…", "venue_id": "…"},  // optional, only if verified
  "district": {"name": "…", "venue_id": "…"},  // optional, only if verified
  "providers": ["bms", "district"],  // optional verified coverage
  "source_urls": ["https://…"],      // optional
  "last_verified": "2025-06",
  "needs_review": false              // optional: flagged as an unresolved identity
}
```

## Provider coverage and authorised retrieval

- **No authorised automated retrieval is available.** BookMyShow and District do
  not publish a documented public API or data export for their city cinema
  directories. Their `robots.txt` files do not block the city cinema pages, but
  `robots.txt` governs *crawling*, not *reuse*: both providers' Terms of Use
  prohibit automated extraction and redistribution of their venue directories,
  and there is no documented directory API. These directories are therefore
  **not scraped and not used as a data source**; the provider URLs in each
  file's `sources` block are references only, marked `"retrieval":
  "not-authorised"`.
- Because of that, the shipped seed's `provider_coverage` is **`"unverified"`**:
  it is a union of factual venue *names*, but which platform currently lists a
  given venue (and each platform's venue id) is **not** filled in. The app and
  the "Add theatres" dialog present it as "known theatres", never as a complete
  provider directory, and never claim it is complete.

## Permitted ways to add provider-verified data

1. **Reviewed local import (the supported path).** A human reviews a city's
   theatre list from any permitted source, saves it in the schema above, and
   installs it with the import tool. The app then merges it into the master
   catalogue (de-duplicated by the alias-aware canonical identity).

   ```powershell
   .\.venv\Scripts\python.exe -m tools.import_theatre_catalog reviewed_chennai.json
   .\.venv\Scripts\python.exe -m tools.import_theatre_catalog reviewed.json --city chennai --dry-run
   ```

   The tool validates the file, reports duplicates/ambiguous entries and the
   overlap with the bundled seed, and writes to the per-user config directory.
   If validation fails it writes nothing, so a previously installed, valid
   catalogue is **preserved**. Point `SEATFINDER_CATALOGUE_FILE` at a file to
   load it without installing (handy for review).

2. **OpenStreetMap open data (names only, ODbL).** A manual refresh of venue
   *names* from `amenity=cinema`:

   ```powershell
   .\.venv\Scripts\python.exe -m tools.update_theatre_catalog chennai
   ```

3. **Learning from permitted discovery.** When a seeded theatre actually starts
   listing a movie, the existing movie-scoped discovery takes over and the
   venue moves into the discovered dropdown; the app also learns venue names it
   sees that are not in the seed.

## Licence

Plain venue names are factual and not copyrightable. Where the data overlaps
OpenStreetMap it is © OpenStreetMap contributors, licensed under the **ODbL**
(https://www.openstreetmap.org/copyright); keep that attribution if you expand
these files from OSM. The seed is **not** derived from, and is not a
redistribution of, any proprietary provider (BookMyShow / District) directory.

## Coverage limitations

- **Non-exhaustive.** Only well-known, long-standing venues are seeded. New,
  renamed or closed cinemas may be missing or stale.
- **Name matching is token-based.** Downstream matching
  (`seatfinder.filters.theatre_matches`) compares normalised name words, not
  provider IDs. The catalogue's verified `aliases` bridge known provider
  spelling differences (e.g. `Navlur` vs `Navalur`); the UI attaches them to a
  `TheatrePreference` so a venue chosen under its canonical name is still matched
  when a provider lists it under a verified alternate spelling. Genuinely
  different branches of a chain (e.g. AGS T. Nagar vs AGS OMR) are kept distinct.
- **Verification date.** `chennai.json` was compiled **2025-06** from public
  knowledge; branch/locality labels are best-effort and were not individually
  re-verified against live provider listings.
