# SeatFinder assets

Organised asset directory for the browser UI.

```
assets/
  cities/        outlined landmark icons shown in the city picker
  placeholders/  fallback poster artwork
  icons/         reserved for future UI icons
```

## Licence and sources

All SVGs in this directory were **drawn originally for this project** and are
released under the project's MIT licence. They are simplified, outlined
monochrome icons (they use `stroke="currentColor"` so the UI can tint them).

They are *stylised impressions* of well-known landmarks used purely as visual
hints in the city picker:

| File | City | Landmark impression |
| --- | --- | --- |
| `cities/mumbai.svg` | Mumbai | Gateway of India |
| `cities/delhi.svg` | Delhi-NCR | India Gate |
| `cities/bengaluru.svg` | Bengaluru | Vidhana Soudha |
| `cities/hyderabad.svg` | Hyderabad | Charminar |
| `cities/chandigarh.svg` | Chandigarh | Open Hand Monument |
| `cities/ahmedabad.svg` | Ahmedabad | Sidi Saiyyed lattice |
| `cities/pune.svg` | Pune | Shaniwar Wada |
| `cities/chennai.svg` | Chennai | Temple gopuram |
| `cities/kolkata.svg` | Kolkata | Victoria Memorial |
| `cities/kochi.svg` | Kochi | Chinese fishing nets |
| `cities/generic.svg` | (fallback) | Generic skyline |

No third-party or proprietary artwork (including BookMyShow's own
illustrations) is copied or redistributed here. Because the icons are original,
there are no external attribution obligations.

## Movie posters

Poster images are **not** stored in this repository. They are resolved at
runtime by `seatfinder.posters` in this order:

1. a poster URL already supplied by a ticketing provider, if any;
2. TMDB (The Movie Database), *only* when a `TMDB_API_KEY` is configured;
3. an inline SVG placeholder generated from the movie title.

`placeholders/poster.svg` is a static fallback for documentation/reference; the
live app usually shows the title-aware generated placeholder instead.

TMDB attribution (when used): *This product uses the TMDB API but is not
endorsed or certified by TMDB.* TMDB poster images remain the property of their
respective owners and are loaded directly from TMDB's image CDN, never
redistributed from this repository.
