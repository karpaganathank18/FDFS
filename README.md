# seatfinder

**Find live empty seats on BookMyShow and District from the terminal.**

`seatfinder` is a read-only CLI for checking real seat maps, finding contiguous
empty seats, and watching for availability changes. It defaults to
**Avengers: Doomsday**, works in both TTY and agent/non-interactive mode, and
never books, holds seats, logs in, or stores account data.

[![Python](https://img.shields.io/badge/python-3.11--3.13-blue)](pyproject.toml)
[![License](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Read-only](https://img.shields.io/badge/status-read--only-success)](#safety)

## Features

- Live seat maps from **BookMyShow** and **District**.
- **District** uses the public seat layout JSON.
- **BookMyShow** decrypts the same AES seat-layout blob the web client uses.
  No Playwright, Selenium, or browser required.
- Interactive city → movie → date wizard with **Avengers: Doomsday** as the
  movie default.
- Non-interactive `--json` mode with a stable schema, stable show IDs, typed
  warnings, and documented exit codes.
- Contiguous block finder: `--min-seats 4`, seat-class filtering, accessible
  seats, and seat-area preference.
- Default preference is **centre, slightly behind the middle**; choose
  `center`, `back`, `front`, or `any`.
- Live progress while seat maps are fetched (stderr; suppressed with `--json`
  or `--quiet`).
- `watch` mode streams NDJSON snapshots and matches until seats appear.
- City fallback: unknown cities are resolved from BookMyShow's live region
  directory.
- Retries, TLS-profile rotation, proxy support, and human-paced requests.

## Install

From this repository:

```bash
uv tool install --python 3.12 "git+https://github.com/karpaganathank18/FDFS.git"
# or
pipx install --python 3.12 "git+https://github.com/karpaganathank18/FDFS.git"
```

From a local clone:

```bash
git clone https://github.com/karpaganathank18/FDFS.git
cd FDFS
uv tool install --python 3.12 .
```

Python 3.11–3.13 is supported. BookMyShow sits behind Cloudflare; `seatfinder`
uses `curl_cffi` with a Safari/Firefox TLS fingerprint instead of a browser.

## Quick start

Interactive:

```bash
seatfinder
```

You are asked for a city first, then a movie with **Avengers: Doomsday**
pre-filled. Press Enter to accept each default.

Agent-friendly:

```bash
seatfinder seats \
  --city bengaluru \
  --movie doomsday \
  --date earliest \
  --min-seats 2 \
  --json
```

More examples:

```bash
# What is selling, with coarse availability
seatfinder shows --city delhi --movie doomsday --date earliest

# Live seat maps for both platforms, best contiguous blocks
seatfinder seats --city delhi --movie doomsday --date 2026-12-17 \
  --platform both --min-seats 2 --limit 4 --json

# Human-readable seat grid
seatfinder seats --city delhi --movie doomsday --date 2026-12-17 \
  --platform district --limit 1 --min-seats 2 --map

# Watch until two adjacent seats appear
seatfinder watch --city bengaluru --movie doomsday \
  --min-seats 2 --interval 120s --timeout 30m --ndjson
```

### Sample output

```text
Avengers: Doomsday · Delhi · 2026-12-17 · district
1. district · 00:35 · Cinepolis Unity City Centre, Dwarka
   MS INFINITY VISION 3D · SCREEN 03
   seats: 48 available / 129 total · 62.79% booked
   best blocks: row E [1, 2, 3] PREMIUM | row B [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11] EXECUTIVE
  J oo
  J ## ## #####
  I ## ## ## ##    #.
  H ######ooooo  ###.
  G ###########  ####
  F ###########  ###.
  E ###########  #...
  D ###########  ....
  C ......#.#..
  B ...........
  A ...........
Legend: . available  o accessible  # taken  ? unknown  * best seat
```

## Commands

| Command | What it does |
| --- | --- |
| `seatfinder` | Interactive wizard |
| `seatfinder cities` | List bundled cities |
| `seatfinder movies --city <city>` | Search movies across platforms |
| `seatfinder shows --city <city> --movie <title>` | Showtimes and coarse availability |
| `seatfinder seats --city <city> --movie <title>` | Live seat maps and best blocks |
| `seatfinder watch --city <city> --movie <title>` | Poll until matching seats appear |
| `seatfinder doctor --live` | Check config and live connectivity |
| `seatfinder schema` | Print the machine-readable output contract |

Common flags:

| Flag | Meaning |
| --- | --- |
| `--date earliest\|YYYY-MM-DD` | Earliest bookable date or an explicit date |
| `--platform both\|bms\|district` | Provider selection |
| `--min-seats N` | Require N contiguous seats |
| `--area "PREMIUM"` | Filter by seat class |
| `--include-accessible` | Count wheelchair/companion seats in blocks |
| `--prefer center\|back\|front\|any` | Seat-area preference (default `center`, slightly behind the middle) |
| `--detail summary\|full\|none` | Seat-map payload size |
| `--map` | Render a compact terminal seat map |
| `--limit N` / `--all` | Control how many shows get a seat-map request |
| `--strict` | Fail when one provider fails |
| `--proxy` | Use an HTTP/SOCKS proxy |

## JSON contract

`--json` emits exactly one envelope on `stdout`; progress and warnings go to
`stderr`.

```json
{
  "schema_version": "1",
  "command": "seats",
  "ok": true,
  "generated_at": "2026-11-25T19:30:00+05:30",
  "query": {
    "city": "Delhi",
    "movie": "Avengers: Doomsday",
    "min_seats": 2
  },
  "data": {
    "shows": [
      {
        "platform": "district",
        "show_id": "district|1102253|7753|2026-12-17",
        "starts_at": "2026-12-17T00:35+05:30",
        "best_blocks": [
          {
            "row": "E",
            "seats": ["1", "2", "3"],
            "area_name": "PREMIUM",
            "price": 850.0
          }
        ],
        "block_found": true,
        "seat_map": {
          "summary": {
            "total": 129,
            "available": 48,
            "booked": 81,
            "occupancy_pct": 62.79
          }
        }
      }
    ]
  },
  "warnings": [],
  "error": null,
  "meta": {}
}
```

- `show_id` is stable across runs.
- Seat statuses: `available`, `accessible`, `booked`, `held`, `unknown`.
- `best_blocks[]` lists contiguous free seats; `block_found` says whether
  `--min-seats` was satisfied.
- `--detail full` adds `seat_map.rows`; omit it to keep output small.
- `seatfinder schema` describes the full contract for agents.

### Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Success, including “no seats found” |
| `2` | Usage or configuration error |
| `4` | Upstream/network/blocked/timeout |
| `5` | Schema drift or parse failure |
| `6` | Cookies/auth required |
| `7` | Partial result with `--strict` |

## Watch mode

```bash
seatfinder watch \
  --city bengaluru \
  --movie doomsday \
  --min-seats 2 \
  --interval 120s \
  --timeout 30m \
  --ndjson
```

Events are newline-delimited JSON: `snapshot`, `match`, `error`, and `done`.
`watch` exits `0` on a match and `4` on timeout.

## Configuration

`~/.config/seatfinder/config.toml`:

```toml
default_city = "Bengaluru"
default_movie = "Avengers: Doomsday"
default_platform = "both"
timeout = 30
cache_ttl = 300
# proxy = "socks5h://127.0.0.1:1080"
# bms_tls_profiles = ["safari180", "safari170", "firefox144"]
# bms_seat_key = "..."
# district_cookie = "..."
```

Environment overrides:

`SEATFINDER_CITY`, `SEATFINDER_MOVIE`, `SEATFINDER_PLATFORM`,
`SEATFINDER_TIMEOUT`, `SEATFINDER_PROXY`, `SEATFINDER_BMS_SEAT_KEY`,
`SEATFINDER_DISTRICT_COOKIE`.

## Seat scoring

Seats are scored with simple geometry, not hardcoded rows:

- Row depth is normalised from front (`0`) to back (`1`).
- `center` targets depth `0.62`, i.e. centre and a little higher than the
  middle; `back` targets `0.95`; `front` targets `0.12`; `any` skips row bias.
- Distance from the row's horizontal centre breaks ties.
- Only contiguous seats count, and aisle gaps are respected.

The winning blocks look like “row E, seats 1–3” instead of a single arbitrary
empty seat.

## How it works

- **District** exposes a movie-session API and a `select-seat` endpoint. The
  seat response is plain JSON; `GridSeatNum` gaps represent aisles.
- **BookMyShow** server-renders showtimes into `window.__INITIAL_STATE__`.
  Seat maps come from its web-client endpoint as an AES-CBC blob, which
  `seatfinder` decrypts and parses into rows, areas, prices, and statuses.
- Availability is a snapshot. The tool spaces seat-map requests and never
  books, holds, or touches checkout.
- Unknown cities are resolved from BookMyShow's live region directory, so you
  are not limited to the bundled city list.

## Safety

`seatfinder` is observe-only:

- It never logs into an account.
- It never books or holds seats.
- It never touches payment or checkout.
- It reads public availability only, at a human-like pace.
- It is not affiliated with BookMyShow or District.

Use it responsibly and respect the sites' terms and rate limits. A home
connection in India is the most reliable network for BookMyShow.

## Browser app (SeatFinder UI)

`streamlit_app.py` is a premium, cinema-themed browser front end over the same
backend. It is **read-only**: it never books or holds seats, and it only makes
network requests when you press a button.

### What it does

- **Header + city picker.** The city sits top-right; clicking it opens a
  searchable modal with outlined landmark icons for popular cities (default
  Chennai). Changing city clears the now-stale movie catalogue, theatre
  defaults and any previous results.
- **Explore movies.** A horizontally scrollable **poster carousel** with
  All movies / Now showing / Advance booking / Upcoming tabs and a search box.
  Press **Refresh movies** to pull the live city catalogue; booking status is
  labelled honestly ("status unverified" when it cannot be confirmed — see
  below). One movie is selected at a time (gold border + badge); Avengers:
  Doomsday is the default.
- **Preferred theatres.** A compact priority list with ↑ / ↓ / ✕ icon controls
  (priority 1 is checked first). "Add theatre" opens a popover that can
  discover real venues for the chosen movie or accept a typed name.
- **Show preferences** in one four-column row: Date, Languages, Time slots and
  Adjacent seats, with unknown-language and custom-time options tucked into
  **Advanced preferences**. The **date follows the selected movie**: picking a
  different movie (or city) sets the date to the earliest *verified* show date
  for that movie — today for a now-showing film, the first show/release date for
  an upcoming one — with a short note explaining the choice. You can always
  override the date manually, and a manual choice survives ordinary reruns.
- **Validate & Find Seats** fetches real listings, filters them, then checks
  seat maps for **every eligible theatre** (full evaluation), not just up to the
  first match. The **recommendation** is still the highest-priority theatre with
  a confirmed adjacent-seat block; any other theatres that also matched are
  shown as **alternatives**, and the search summary gives a real status for
  every preferred theatre (no "Not checked" for theatres that could be checked).
  Theatres filtered out by date/language/time make no seat requests. A failed
  seat-map request is shown as "availability unknown", never as confirmed
  unavailability. If a contiguous block is larger than requested, the extra
  seats are shown outlined.

### Windows setup and launch

From the project root (the folder with `pyproject.toml`), using PowerShell:

```powershell
# 1. Create the virtual environment (skip if .venv already exists)
uv venv --python 3.12 .venv

# 2. Install the package plus the browser-app dependency (Streamlit)
uv pip install --python .\.venv\Scripts\python.exe -e ".[app]"

# 3. Launch the app (opens in your browser at http://localhost:8501)
.\.venv\Scripts\streamlit run streamlit_app.py
```

To stop the app, press `Ctrl+C` in the terminal.

> BookMyShow and District are most reliable from an Indian residential
> connection. If a provider is blocked, the app shows a clear note and still
> returns whatever the other provider found.

### How the UI, filters and backend communicate

```
Browser widgets  ->  Preferences (preferences.py, validated)
                 ->  run_search (search.py)
                       -> SeatService.fetch_shows        # live listings
                       -> filters.eligible_shows         # city/date/theatre/language/time
                       -> SeatService.fetch_seats + find_blocks   # adjacent seats, one show at a time
                 ->  SearchResult  ->  recommended card + search summary
```

Presentation lives in the `app_ui/` package (one module per section: `styles`,
`city_modal`, `movies`, `theatres`, `preferences_ui`, `results`, `state`,
`assets`). Discovery and poster logic live in the backend package
(`seatfinder/discovery.py`, `seatfinder/posters.py`) so they stay testable
without Streamlit.

### Movie posters (runtime sources & optional TMDB)

This repository does **not** bundle manually downloaded or copyrighted movie
poster images. At runtime, posters resolve in this order:

1. **Provider poster** — image URL returned by **BookMyShow** or **District**
   for a movie (subject to each provider's applicable usage terms).
2. **TMDB** — optional, used *only* if `TMDB_API_KEY` is configured.
3. **Local manifest** (`assets/posters/manifest.json`) — empty in the public
   repository; only add local entries for images you have explicit permission to
   use.
4. **Placeholder** — built-in title-aware SVG initials placeholder.

To enable optional TMDB posters, set an API key as an environment variable
before launching (never hard-code or commit it):

```powershell
$env:TMDB_API_KEY = "your_tmdb_v3_key"; .\.venv\Scripts\streamlit run streamlit_app.py
```

or add it to `.streamlit/secrets.toml` as `TMDB_API_KEY = "..."`. TMDB is used
for images only; booking status always comes from the ticketing providers, never
from TMDB. Attribution: *this product uses the TMDB API but is not endorsed or
certified by TMDB.*

> **Rights notice:** Fetching or displaying a remote poster image at runtime is
> for local viewing only and does **not** grant permission to download, store,
> commit, or redistribute copyrighted artwork.

See [`assets/posters/README.md`](assets/posters/README.md) for details on the
empty manifest and cache handling.

### Movie discovery and honest booking status

On first view of a city the catalogue **auto-loads once**; **Refresh movies**
forces a re-discovery and shows a summary (count, sources, last-refreshed time,
and whether the catalogue is live, partial or stale). A failed refresh keeps the
previous catalogue and labels it stale rather than wiping it. The search box
filters the loaded list instantly (no network per keystroke); a separate
**Search all providers** button does an explicit, on-demand provider lookup for
titles that are not in the loaded list.

Movies are sorted into four honest tabs — **Now showing**, **Advance booking**,
**Upcoming**, and (under *All movies*) **Status unverified** — because these are
genuinely different states: a movie being *listed*, having *published
showtimes*, having *open bookings*, and having *confirmed adjacent seats* are
not the same thing. The only reliable booking signal without a seat-search per
movie is District's own metadata, so a title we cannot verify stays
"status unverified" and is never silently treated as "bookings closed".

Provider reality (observed live from this project):

- **BookMyShow** supplies the city-wide list via its explore page (an empty
  query returns the current movie grid), but that listing exposes **no booking
  flags and no poster images**. BMS-only titles are therefore "status
  unverified" and use a placeholder/TMDB poster.
- **District's** search is **keyword-based**: an empty query returns nothing, so
  it cannot provide a bulk city list. A keyword search, however, returns the
  **poster image, release date and booking flags** for a title. That is why the
  **Search all providers** button enriches a selected title with District's
  poster, booking status and content ID (so seat search can use both platforms).

When a provider is unreachable the app shows the other provider's results and an
honest "partial catalogue" note; it never fabricates a catalogue.

### Restarting after a code change (important)

Streamlit re-runs the page script on every interaction but does **not**
re-import already-loaded library modules such as `seatfinder.service`. If you
edit backend code while the server is running you must fully restart it,
otherwise you can hit stale-import errors (this was the cause of the
`search_movies() got an unexpected keyword argument 'limit'` error). To restart:

```powershell
# stop the running server with Ctrl+C in its terminal, then:
.\.venv\Scripts\streamlit run streamlit_app.py
```

### City landmark assets

The city picker uses original, outlined SVG landmark icons in `assets/cities/`
(MIT-licensed, authored for this project — no third-party or BookMyShow artwork
is copied). See `assets/README.md` for the full list and licensing.

### Design system (Phase 1.6)

The interface was re-implemented from a Figma design (file
`MbBX3p5UfmppCcQkU8JHdC`, node `1:2`) inspected live through the Figma MCP
tools. It is a minimal monochromatic dark theme (Tailwind "zinc" scale) in
**Inter**, with white primary actions and restrained emerald status colour —
the previous gold theme is gone. Design tokens live in `app_ui/styles.py`;
Lucide-style icons (matching the Figma icon set) are inline SVG in
`app_ui/icons.py`; the full-frame Figma export is kept for reference in
`assets/reference/`. Movie posters still come from the live provider/TMDB
integration, not from the Figma mockup images.

Restart the Streamlit server after any code change (it caches imported
modules): stop with `Ctrl+C`, then
`.\.venv\Scripts\streamlit run streamlit_app.py`.

## Alerts and mobile notifications (Phase 2)

Phase 2 turns SeatFinder from a one-off search into a watcher. You save your
preferences as an **alert**; a small **background worker** re-checks them on a
schedule and sends a **mobile notification** the moment matching adjacent seats
are confirmed. Booking and payment stay entirely with you: the worker is still
read-only and never books, holds or pays for anything.

### What it adds

- **Create alert** on the Explore page. It saves a snapshot of your current
  choices (movie, city, date, preferred theatres including ones you typed in by
  hand, languages, time windows, adjacent-seat count). The alert is independent
  afterwards, so switching movies on Explore never changes a saved alert. You
  can create an alert even when nothing is listed yet, so you can watch an
  upcoming film or a theatre whose bookings have not opened.
- **My Alerts** page: counts (active / with confirmed matches / paused /
  expired), one card per alert with its full preferences, last/next check and
  live status, plus Edit, Pause, Resume, Check now, Delete and "Latest results".
- **Activity** page: the real, stored history (checks, matches, notifications,
  errors) with filters and IST timestamps. Nothing here is fabricated.
- **Notifications** via **Telegram** (recommended) or [ntfy](https://ntfy.sh),
  with a "Send test notification" button and honest delivery wording. No AWS
  account or cloud credentials are required — everything runs locally.

### Architecture

```
Streamlit UI (streamlit_app.py)                 Background worker (seatfinder.worker)
  create / edit / pause / delete alerts            loop: find due alerts, run the
  show My Alerts, Activity, worker status           existing search, store results,
        │                                            send notifications, heartbeat
        │                                                     │
        └──────────────►  SQLite database  ◄──────────────────┘
                     (alerts, check_runs, notifications,
                      worker_state, events)  — WAL mode
```

The UI and the worker are two separate programs that share one SQLite file.
The UI never runs checks itself; "Check now" just brings an alert's next check
forward so the already-running worker picks it up. This is why a worker is
never started automatically on a Streamlit rerun.

New backend modules (all under `src/seatfinder/`):

- `alerts.py` — the alert model, preference snapshots, validation, expiry and
  the match fingerprint used for de-duplication.
- `storage.py` — the SQLite layer (schema, migrations, parameterised queries,
  claiming, the notification outbox and the activity log).
- `monitor.py` — the scheduler and per-alert check. It reuses the Phase 1
  `search.run_search`; it adds no new seat logic.
- `notifications.py` — the provider interface, Telegram and ntfy integrations,
  a mock provider for tests, booking-URL validation, secret redaction and the
  notification text.
- `worker.py` — the background process: a single-instance lock, the loop, the
  heartbeat and graceful shutdown.

New UI modules under `app_ui/`: `alerts.py` (My Alerts), `activity.py`
(Activity), `notification_settings.py` (worker status + notification config +
test button).

### Database

The database lives in your per-user **data** directory (via `platformdirs`),
for example `%LOCALAPPDATA%\seatfinder\alerts.db` on Windows. It is **outside**
the project, so it is never committed to Git. Override the location with
`SEATFINDER_DB_PATH` if you like (tests always point it at a temp file).

- **Tables.** `alerts` (your saved preferences and schedule), `check_runs` (each
  check's outcome and a result snapshot), `notifications` (a durable outbox so a
  push is not lost on a temporary failure), `worker_state` (the heartbeat), and
  `events` (the Activity log).
- **Concurrency.** WAL journal mode plus a busy timeout let the UI and the
  worker read/write the same file safely. Foreign keys are on, so deleting an
  alert removes its checks, notifications and activity.
- **Migrations.** The schema version is recorded in `PRAGMA user_version`, so
  the schema can change later without losing your alerts.
- **Privacy.** Only your preferences and activity are stored. Notification
  tokens and provider cookies are **never** written to the database — they live
  only in environment variables.

### Running the app and the worker (two PowerShell terminals)

Install the app + worker dependencies once (the worker needs no extra packages
beyond the base install; Streamlit comes from the `app` extra):

```powershell
uv pip install --python .\.venv\Scripts\python.exe -e ".[app]"
```

**Terminal 1 — the browser app:**

```powershell
.\.venv\Scripts\streamlit run streamlit_app.py
```

**Terminal 2 — the background worker:**

```powershell
.\.venv\Scripts\python.exe -m seatfinder.worker
```

The worker prints a line each time it does something and writes a heartbeat the
UI reads. Stop it with **Ctrl+C**; it shuts down cleanly and records that it
stopped. Only one worker can run at a time — a second one exits immediately with
a message instead of double-checking every alert.

Useful worker flags: `--once` (run a single pass and exit, handy for a test or a
scheduled task), `--tick <seconds>` (how often the scheduler wakes up; this is
not the per-alert interval), `--db <path>` (override the database location).

If the worker is not running, the My Alerts page shows a clear **"Monitoring
worker is offline"** warning and never claims monitoring is active.

### Telegram setup for new users

Each user connects their own Telegram bot — no shared or pre-configured bot
credentials are bundled in this repository, and no AWS account is required.

1. **Open Telegram** on your phone or desktop.
2. **Contact `@BotFather`** (verified official Telegram bot).
3. **Create your own bot** by sending `/newbot` and following the prompts to
   pick a display name and a username ending in `bot`.
4. **Copy your bot token** that `@BotFather` gives you. Treat it like a
   password — never commit it to Git or share it.
5. **Start a conversation with your bot**: open the link `@BotFather` shows
   (or search for your bot's username) and press **Start** (or send `/start`).
   Telegram does not allow a bot to message you until you initiate the chat.
6. **Obtain your numeric chat ID** using either method:
   - Message `@userinfobot` in Telegram to see your numeric user ID, **or**
   - After sending a message to your bot, visit
     `https://api.telegram.org/bot<YOUR_TELEGRAM_BOT_TOKEN>/getUpdates` in your
     browser (or with `curl` locally) and copy `result[0].message.chat.id`.
     Do not share that URL or paste it into public logs/issues because it
     contains your bot token.
7. **Configure your credentials locally**:
   - **Recommended (Windows — OS credential store):** run `.\setup.ps1` and
     paste your token (hidden input) and chat ID. It validates your token
     against Telegram and stores both in Windows Credential Manager (never in
     `.env`, SQLite, logs, or Git).
   - **Alternative (environment variables — Windows / macOS / Linux):** copy
     `.env.example` as a reference and export your own values in your shell
     before launching both the worker and the app (never commit `.env`):

     PowerShell:

     ```powershell
     $env:SEATFINDER_NOTIFIER = "telegram"
     $env:SEATFINDER_TELEGRAM_BOT_TOKEN = "YOUR_TELEGRAM_BOT_TOKEN"
     $env:SEATFINDER_TELEGRAM_CHAT_ID = "YOUR_TELEGRAM_CHAT_ID"
     ```

     Bash / zsh:

     ```bash
     export SEATFINDER_NOTIFIER="telegram"
     export SEATFINDER_TELEGRAM_BOT_TOKEN="YOUR_TELEGRAM_BOT_TOKEN"
     export SEATFINDER_TELEGRAM_CHAT_ID="YOUR_TELEGRAM_CHAT_ID"
     ```
8. **Enable and verify notifications**: launch with `.\start.ps1` (or start
   the app and worker with the same environment variables), open **My Alerts →
   Notification settings**, confirm Telegram shows **Connected** with your
   masked chat ID, and click **Send test notification**.

If Telegram credentials are missing, FDFS does not crash — the launcher prints
setup instructions, and monitoring can still run without notifications using
`.\start.ps1 -NoNotify` (or `SEATFINDER_NOTIFIER=disabled`).

### One-time setup and one-click startup (recommended, Windows)

Phase 2.2 adds three PowerShell scripts in the project root so you configure
Telegram **once** and then launch everything with a single command. Your bot
token is stored in **Windows Credential Manager** — the same secure vault
Windows uses for saved passwords — never in a file, the database, logs or Git.

**First time — save your Telegram credentials securely:**

```powershell
.\setup.ps1
```

It asks for your **Bot Token** (typed hidden) and your **Chat ID**, verifies
them against Telegram, optionally sends a test message, and saves them securely.
Create a bot with **@BotFather** to get the token; get your numeric chat id from
**@userinfobot**. You only do this once.

**Every time — start FDFS with one command:**

```powershell
.\start.ps1
```

This loads the saved credentials, starts the background worker and the browser
app with the *same* notification settings, and opens http://localhost:8501.
Stop everything with **Ctrl+C** in that window.

- `.\start.ps1 -NoNotify` runs monitoring **without** notifications (no
  credentials required).
- If port 8501 is already in use, FDFS reports the conflict and does **not**
  start a second copy or kill the other program.
- Only one worker runs at a time (the existing file lock enforces this).
- If credentials are missing it prints setup instructions instead of pretending
  notifications are configured.

**Change, inspect or remove saved credentials:**

```powershell
.\setup.ps1                                                  # run again to update
.\.venv\Scripts\python.exe -m seatfinder.setup_cli status    # show status (no secrets)
.\.venv\Scripts\python.exe -m seatfinder.setup_cli remove    # delete saved credentials
```

**Stop FDFS:** the clean way is **Ctrl+C** in the window running `.\start.ps1`.
If that window is gone, use:

```powershell
.\stop.ps1
```

`stop.ps1` stops only the worker and app that the launcher started (after
confirming each is really an FDFS process) and never touches unrelated Python
programs. Your alerts and notification history are always preserved.

**Why this is safe:**

- The token lives only in Windows Credential Manager under the service name
  `FDFS`. It is never written to `.env`, SQLite, logs or Git.
- `setup.ps1` reads the token with masked input and passes it to Python over
  the pipe (stdin), never as a command-line argument.
- `start.ps1` loads the token into memory and hands it to the worker and app as
  environment variables *for that run only*; it is never printed.
- The settings page shows only a **masked** chat id and "Saved securely on this
  device". The bot token is never displayed.

**Verify persistence:** run `.\setup.ps1` once, close **all** terminals, open a
new PowerShell window, and run `.\start.ps1` — notifications are configured
again with nothing to re-enter.

The manual two-terminal commands above still work, and the environment-variable
setup (`$env:SEATFINDER_TELEGRAM_BOT_TOKEN`, etc.) is still honoured for one-off
sessions, so nothing from earlier phases breaks.

### Secure notification setup (ntfy)

Notifications are optional. Without them, monitoring still runs and results are
still saved; you just will not get a push.

1. Install the **ntfy** app on your phone (see
   https://docs.ntfy.sh/subscribe/phone/) and pick a **long, unguessable topic
   name**. Anyone who knows a public topic can read its messages, so treat the
   name like a secret and prefer an access-controlled topic.
2. Set environment variables **in the same terminal that runs the worker** (and
   the app, if you want the "Send test notification" button to work):

   ```powershell
   $env:SEATFINDER_NTFY_TOPIC = "your-long-random-topic"
   $env:SEATFINDER_NTFY_SERVER = "https://ntfy.sh"   # optional
   $env:SEATFINDER_NTFY_TOKEN  = "tk_your_token"      # optional, for protected topics
   ```

   See `.env.example` for the full list. Never hard-code or commit these.
3. Open **My Alerts → Notification settings & worker status → Send test
   notification**. A successful response means the message was **accepted by the
   notification service**, not that it definitely reached your phone.

Remote delivery is HTTPS-only. A booking link in a notification is validated
against the real BookMyShow / District hosts before it is included, and the
notification never claims to open directly at payment.

### Limitations

- Live BookMyShow / District checks need an Indian residential connection, same
  as Phase 1. Where a provider blocks automated access the worker records the
  failure, backs off, and reports it rather than inventing "no seats".
- A notification is "accepted by the service", not a guaranteed phone delivery.
  Delivery uses a durable outbox with bounded retries; if a network response is
  lost after the service accepted the message, a duplicate push is possible.
- The worker is designed for a single local machine and a single user. Do not
  expose the worker, the database or the Streamlit server to the public
  internet.

## Development

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -e '.[dev]'
uvx ruff check src tests
.venv/bin/pytest -q
```

On Windows (PowerShell) the equivalents are:

```powershell
uv pip install --python .\.venv\Scripts\python.exe -e ".[dev]"
uvx ruff check src tests
.\.venv\Scripts\python.exe -m pytest -q
```

Tests are offline and use captured fixtures. `AGENTS.md` contains the
non-interactive contract for coding agents.

## Acknowledgements

FDFS is based on and extends the original
[**seatfinder**](https://github.com/AyushRajSinghParihar/seatfinder) project
created by **Ayush Raj Singh Parihar**. It is not written from scratch and
remains an independent project — it is not endorsed by or affiliated with the
original author.

### Original upstream work (`seatfinder`)

- Read-only BookMyShow and District providers, including seat-map parsing and
  AES decryption.
- Contiguous seat-block finder, geometric seat scoring, and city fallback.
- Non-interactive CLI, `--json` contract, `watch` mode, configuration layer,
  and core test fixtures.

### Additional functionality in FDFS

- **Browser UI & enhancements:** Streamlit interface (`streamlit_app.py` and
  `app_ui/`), city modal, poster carousel with honest booking status, movie
  date syncing, and priority theatre lists.
- **Smart ticket alerts:** Saved preference snapshots, SQLite persistence
  (`storage.py`), scheduler (`monitor.py`), and background worker (`worker.py`)
  with My Alerts and Activity pages.
- **Mobile notifications:** Telegram Bot API and ntfy integrations
  (`notifications.py`), secret redaction, booking-URL validation, and test
  notification support.
- **User configuration & setup:** OS credential-store integration (`keyring`),
  one-time setup CLI (`setup_cli.py`), Windows launcher scripts (`setup.ps1`,
  `start.ps1`, `stop.ps1`), `.env.example`, and local open-data theatre
  catalogue tooling.
- **Testing:** Expanded offline test coverage for UI flows, alerts, storage,
  worker, credentials, launcher scripts, Telegram/ntfy notifications, and
  local poster handling.

The original MIT License and copyright attribution are preserved in
[LICENSE](LICENSE).

## License

MIT — see [LICENSE](LICENSE).

This project preserves the original upstream `seatfinder` MIT License and
copyright attribution (`Copyright (c) 2026 Ayush Raj Singh Parihar`).

- **Repository:** https://github.com/karpaganathank18/FDFS
- **Issues:** https://github.com/karpaganathank18/FDFS/issues
