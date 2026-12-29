# FDFS – Smart Movie Seat Finder

**Find available movie seats. Monitor availability. Get notified.**

FDFS is an open-source movie seat availability and monitoring application that helps you discover available movie seats across **BookMyShow and District**.

It combines a browser-based interface, a powerful command-line tool, smart ticket availability alerts, and optional mobile notifications to make finding available movie seats easier.

Instead of repeatedly checking movie listings and seat maps manually, FDFS allows you to search for available seats, monitor your preferences, and receive notifications when matching seats become available.

FDFS is read-only. It never books or holds seats, accesses your ticketing accounts, or processes payments.

**Built with:** Python · Streamlit · SQLite · Telegram · ntfy

**Repository:** https://github.com/karpaganathank18/FDFS

---

## Features

### 1. Live Movie Seat Availability

- Retrieve movie listings and showtimes from BookMyShow and District.
- Fetch live seat maps from supported providers.
- Identify contiguous available seat blocks.
- Filter results by seat class and accessibility.
- Prioritise seats based on your preferred seating area.
- Display seat availability with clear visual indicators.
- Support multiple cities and theatres.

### 2. Browser-Based Application

FDFS includes a browser-based interface built using Streamlit.

Features include:

- Cinema-themed interface.
- Searchable city selection.
- Movie poster carousel.
- Movie discovery and category filters.
- Preferred theatre management.
- Date, language and time preferences.
- Adjacent seat selection.
- Live seat availability results.
- Recommended theatres and alternative matches.
- Search status and error reporting.

The application makes provider requests when you explicitly initiate an action or refresh the catalogue. It does not automatically book or reserve seats.

### 3. Smart Ticket Availability Alerts

FDFS goes beyond one-time seat searches with background availability monitoring.

You can:

- Create alerts for your preferred movies.
- Save your preferred city and theatres.
- Configure movie dates and languages.
- Select preferred time slots.
- Choose the number of adjacent seats.
- Pause and resume alerts.
- Request an immediate check.
- Edit or delete saved alerts.
- View previous checks and confirmed matches.
- Track notification and monitoring activity.

A background worker periodically checks your saved preferences and sends a notification when matching seats are confirmed.

### 4. Telegram and ntfy Notifications

Receive mobile notifications when your saved seat preferences match available seats.

**Telegram**
- Connect your own Telegram bot.
- Store credentials securely using the operating system's credential store.
- Receive availability alerts.
- Send test notifications.
- View notification connection status.

**ntfy**
- Configure your own notification topic.
- Support protected topics with an optional access token.
- Receive notifications on supported mobile devices.
- Test notification delivery.

Notifications are optional. FDFS can continue monitoring without them.

### 5. Command-Line Interface

FDFS includes a command-line application for developers and users who prefer terminal-based workflows.

The installed CLI command remains:

`seatfinder`

Available functionality includes:

- Interactive city and movie selection.
- Movie and showtime discovery.
- Live seat-map retrieval.
- Contiguous seat-block detection.
- JSON output for automation.
- Watch mode with newline-delimited JSON events.
- Configuration and connectivity diagnostics.

### 6. Secure Local Configuration

- Telegram tokens are stored in the operating system's credential store when using the recommended Windows setup.
- Notification tokens are not stored in the SQLite alert database.
- Environment variables can be used for configuration.
- Private configuration files are excluded through `.gitignore`.
- Notification credentials are masked in application displays and logs.

Each user configures their own notification credentials. No shared Telegram bot credentials or AWS credentials are bundled with FDFS.

---

## Installation

FDFS supports Python 3.11–3.13.

Python 3.12 is used in the repository's continuous integration workflow.

### Option 1: Install the CLI using uv

Install [uv](https://docs.astral.sh/uv/) first.

```bash
uv tool install --python 3.12 "git+https://github.com/karpaganathank18/FDFS.git"
```

### Option 2: Install using pipx

Install [pipx](https://pipx.pypa.io/) first.

```bash
pipx install --python 3.12 "git+https://github.com/karpaganathank18/FDFS.git"
```

### Option 3: Clone the repository

```bash
git clone https://github.com/karpaganathank18/FDFS.git

cd FDFS
```

Create a virtual environment:

```bash
uv venv --python 3.12
```

Install the CLI:

```bash
uv pip install --python .venv/bin/python -e .
```

On Windows PowerShell:

```powershell
uv pip install --python .\.venv\Scripts\python.exe -e .
```

---

## Quick Start – Command Line

Start the interactive application:

```bash
seatfinder
```

The interactive wizard guides you through selecting a city, movie and date.

### Search for movie listings

```bash
seatfinder shows --city delhi --movie "movie name" --date earliest
```

### Find available seats

```bash
seatfinder seats \
  --city bengaluru \
  --movie "movie name" \
  --date earliest \
  --min-seats 2
```

### Search both providers

```bash
seatfinder seats \
  --city delhi \
  --movie "movie name" \
  --date 2026-12-17 \
  --platform both \
  --min-seats 2 \
  --limit 4 \
  --json
```

### Display a terminal seat map

```bash
seatfinder seats \
  --city delhi \
  --movie "movie name" \
  --date earliest \
  --platform district \
  --limit 1 \
  --min-seats 2 \
  --map
```

### Watch for available seats

```bash
seatfinder watch \
  --city bengaluru \
  --movie "movie name" \
  --min-seats 2 \
  --interval 120s \
  --timeout 30m \
  --ndjson
```

Watch mode streams availability snapshots and matching events until matching seats are found or the timeout is reached.

### Other commands

| Command | Purpose |
|---|---|
| `seatfinder` | Interactive wizard |
| `seatfinder cities` | List bundled cities |
| `seatfinder movies --city <city>` | Search movies |
| `seatfinder shows --city <city> --movie <title>` | Showtimes and availability |
| `seatfinder seats --city <city> --movie <title>` | Live seat maps |
| `seatfinder watch --city <city> --movie <title>` | Monitor availability |
| `seatfinder doctor --live` | Configuration and connectivity diagnostics |
| `seatfinder schema` | Machine-readable output contract |

### Common command-line options

| Option | Description |
|---|---|
| `--date earliest` | Earliest bookable date |
| `--date YYYY-MM-DD` | Select a specific date |
| `--platform both` | Search both providers |
| `--platform bms` | BookMyShow |
| `--platform district` | District |
| `--min-seats N` | Minimum contiguous seats |
| `--area "PREMIUM"` | Filter by seat class |
| `--include-accessible` | Include accessible seats in blocks |
| `--prefer center` | Prioritise centre seating |
| `--prefer back` | Prioritise back seating |
| `--prefer front` | Prioritise front seating |
| `--prefer any` | Skip row-position preference |
| `--detail full` | Request full seat-map details |
| `--map` | Display a terminal seat map |
| `--limit N` | Limit the number of shows checked |
| `--all` | Check all eligible shows |
| `--strict` | Fail when one provider fails |
| `--proxy` | Use an HTTP/SOCKS proxy |
| `--json` | Output structured JSON |

---

## Browser Application – Streamlit UI

FDFS provides a browser interface for users who prefer a graphical experience.

### Launch the application

Clone the repository and install the application dependencies:

```powershell
uv venv --python 3.12 .venv

uv pip install --python .\.venv\Scripts\python.exe -e ".[app]"
```

Launch Streamlit:

```powershell
.\.venv\Scripts\streamlit run streamlit_app.py
```

The browser application will be available at:

`http://localhost:8501`

### Explore Movies

The Explore page provides:

- Searchable movie catalogue.
- Movie poster carousel.
- Now showing, Advance booking and Upcoming categories.
- Movie search.
- City selection.
- Manual catalogue refresh.
- Movie selection and booking-status information.

Movie booking status is presented honestly. When a provider does not expose sufficient booking information, FDFS labels the status as unverified rather than assuming bookings are closed.

### Preferred Theatres

Users can:

- Add preferred theatres.
- Change theatre priority.
- Remove theatres.
- Discover real venues for a selected movie.
- Add a theatre manually.

### Search Preferences

Configure:

- Movie date.
- Languages.
- Preferred time slots.
- Number of adjacent seats.
- Preferred theatres.
- Advanced search preferences.

### Validate and Find Seats

FDFS retrieves eligible show listings, applies your preferences, and checks the corresponding seat maps.

Results include:

- Recommended theatre.
- Matching adjacent seats.
- Alternative matching theatres.
- Seat availability summaries.
- Provider errors and unknown availability states.

A failed provider request is shown as unknown availability, never as confirmed unavailability.

---

## Smart Ticket Alerts

One of the major extensions in FDFS is its background ticket availability monitoring system.

### How alerts work

1. Select your movie and search preferences.
2. Create an availability alert.
3. FDFS saves a snapshot of your preferences.
4. The background worker checks alerts according to their schedule.
5. Matching seat availability is recorded.
6. A configured notification provider sends an alert.

Your saved alerts remain independent of subsequent changes to your Explore page preferences.

### My Alerts

The My Alerts page allows you to:

- Create alerts.
- View active alerts.
- Edit preferences.
- Pause and resume monitoring.
- Request an immediate check.
- Delete alerts.
- View the latest results.
- Track upcoming and previous checks.

### Activity

The Activity page displays stored monitoring history, including:

- Availability checks.
- Confirmed matches.
- Notification attempts.
- Errors.
- Monitoring timestamps.

### Background Worker

FDFS uses a separate background worker to monitor saved alerts.

The Streamlit interface and worker share a local SQLite database.

Architecture:

```text
          Streamlit Browser UI
                   |
          Create / Edit Alerts
                   |
                   v
             SQLite Database
                   ^
                   |
          Background Worker
                   |
             Alert Scheduler
                   |
             Seat Search
                   |
            Match Detection
                   |
             Notifications
              /         \
          Telegram      ntfy
```

The worker does not start automatically on every Streamlit rerun.

Run the browser application and worker in separate terminals.

**Terminal 1 – Browser application**

```powershell
.\.venv\Scripts\streamlit run streamlit_app.py
```

**Terminal 2 – Background worker**

```powershell
.\.venv\Scripts\python.exe -m seatfinder.worker
```

Useful worker options:

| Option | Description |
|---|---|
| `--once` | Run one monitoring pass |
| `--tick <seconds>` | Set scheduler wake-up interval |
| `--db <path>` | Override database location |

Only one worker instance can run at a time.

---

## Telegram Notification Setup

Every user connects their own Telegram bot.

No shared or preconfigured Telegram credentials are included.

### Step 1: Create your Telegram bot

1. Open Telegram.
2. Search for `@BotFather`.
3. Send `/newbot`.
4. Follow the instructions.
5. Copy the bot token provided by Telegram.

Treat the token like a password.

Never commit or share it.

### Step 2: Start your bot

Open your newly created bot and press Start or send:

```text
/start
```

Telegram requires users to initiate the conversation before the bot can message them.

### Step 3: Obtain your Chat ID

You can use `@userinfobot` to identify your numeric user ID.

Alternatively, after sending a message to your bot, use Telegram's `getUpdates` API locally:

```text
https://api.telegram.org/bot<YOUR_TELEGRAM_BOT_TOKEN>/getUpdates
```

Find the numeric value in:

```text
result[0].message.chat.id
```

Never share a URL containing your real bot token.

### Step 4: Configure FDFS

**Recommended on Windows: Use the secure setup script.**

```powershell
.\setup.ps1
```

The setup script:

- Requests your bot token using hidden input.
- Requests your Chat ID.
- Validates your token with Telegram.
- Optionally sends a test message.
- Saves your credentials in Windows Credential Manager.

Your token is not saved in `.env`, SQLite or Git.

### Alternative: Environment variables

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

Use the same environment configuration for the browser application and worker.

### Step 5: Test notifications

1. Launch FDFS.
2. Open My Alerts.
3. Open Notification Settings.
4. Confirm Telegram is connected.
5. Select Send test notification.

---

## ntfy Notification Setup

Telegram is not required to use FDFS notifications.

You can also use [ntfy](https://ntfy.sh/) to receive mobile notifications.

### Configure ntfy

1. Install the ntfy application on your phone.
2. Choose a long, unguessable topic name.
3. Subscribe to that topic.
4. Configure the following environment variables.

PowerShell:

```powershell
$env:SEATFINDER_NOTIFIER = "ntfy"

$env:SEATFINDER_NTFY_TOPIC = "YOUR_PRIVATE_NTFY_TOPIC"

$env:SEATFINDER_NTFY_SERVER = "https://ntfy.sh"

$env:SEATFINDER_NTFY_TOKEN = "YOUR_NTFY_TOKEN"
```

The token is optional for public topics but can be used for protected topics.

Important: Anyone who knows a public ntfy topic name may be able to read its messages. Prefer an access-controlled topic when privacy matters.

Open My Alerts → Notification Settings and use Send test notification.

---

## Configuration

FDFS supports environment variables and local configuration.

### CLI configuration

The CLI configuration file is stored at:

```text
~/.config/seatfinder/config.toml
```

Example:

```toml
default_city = "Bengaluru"
default_movie = "Movie Name"
default_platform = "both"
timeout = 30
cache_ttl = 300
```

Optional configuration includes:

- Proxy settings.
- BookMyShow TLS profiles.
- BookMyShow seat-map configuration.
- District cookies where required.

### Environment variables

| Variable | Purpose |
|---|---|
| `SEATFINDER_CITY` | Default city |
| `SEATFINDER_MOVIE` | Default movie |
| `SEATFINDER_PLATFORM` | Provider selection |
| `SEATFINDER_TIMEOUT` | Request timeout |
| `SEATFINDER_PROXY` | Proxy configuration |
| `SEATFINDER_NOTIFIER` | Notification provider |
| `SEATFINDER_TELEGRAM_BOT_TOKEN` | Your Telegram bot token |
| `SEATFINDER_TELEGRAM_CHAT_ID` | Your Telegram Chat ID |
| `SEATFINDER_NTFY_TOPIC` | Your ntfy topic |
| `SEATFINDER_NTFY_SERVER` | ntfy server |
| `SEATFINDER_NTFY_TOKEN` | Optional ntfy access token |
| `TMDB_API_KEY` | Optional TMDB API key |

See `.env.example` for the available configuration names.

Never commit your real `.env` file or credentials.

---

## Movie Posters

FDFS does not bundle manually downloaded or copyrighted movie poster images.

Posters are resolved at runtime using the following order:

1. **BookMyShow or District:** Provider poster image URLs, subject to applicable provider terms.
2. **TMDB:** Optional poster integration when `TMDB_API_KEY` is configured.
3. **Local manifest:** `assets/posters/manifest.json`, empty in the public repository by default. Add images only when you have explicit permission to use them.
4. **Placeholder:** Built-in title-aware SVG placeholder.

### Optional TMDB support

Set your API key locally:

```powershell
$env:TMDB_API_KEY = "YOUR_TMDB_API_KEY"
```

Launch the browser application.

TMDB is used for poster images only. Movie booking status and seat availability are determined by the ticketing providers, not TMDB.

Attribution:

This product uses the TMDB API but is not endorsed or certified by TMDB.

**Image rights:** Fetching or displaying a remote poster at runtime does not grant permission to download, permanently store, commit or redistribute copyrighted artwork.

See `assets/posters/README.md` for additional information.

---

## How Seat Availability Works

### BookMyShow

BookMyShow server-renders showtimes into its web application state.

Seat maps are retrieved through its web-client endpoint. FDFS decrypts and parses the returned seat-layout data to identify seat rows, areas, prices and statuses.

### District

District exposes movie-session and seat-selection endpoints.

Its seat-layout response is structured JSON, which FDFS parses to identify available seats and aisle gaps.

### Seat Selection and Scoring

FDFS scores available seats using geometric positioning rather than relying on hardcoded row names.

- Row depth is normalised from front to back.
- Centre preference targets the centre area, slightly behind the middle.
- Back preference prioritises rear rows.
- Front preference prioritises front rows.
- Horizontal seat position helps break ties.
- Only contiguous available seats count.
- Aisle gaps are respected.

The result identifies useful blocks such as:

```text
Row E: Seats 1, 2, 3
```

instead of selecting a single arbitrary empty seat.

### Availability Accuracy

Availability is a snapshot, not a guarantee that seats will remain available.

A provider timeout or failed seat-map request is never reported as confirmed unavailability.

---

## Data Storage and Privacy

FDFS stores monitoring data locally.

The alert database uses SQLite and is located in the user's application data directory.

On Windows, the default location is similar to:

```text
%LOCALAPPDATA%\seatfinder\alerts.db
```

The database stores:

- Saved alerts and preferences.
- Availability checks.
- Result snapshots.
- Notification history.
- Monitoring worker state.
- Activity events.

Notification credentials and provider cookies are not written to the alert database.

The worker and browser application share the same local database.

FDFS is designed for a single local machine and a single user.

Do not expose the worker, database or Streamlit application directly to the public internet.

---

## Safety and Responsible Use

FDFS is an observe-only application.

It:

- Does not log in to ticketing accounts.
- Does not book seats.
- Does not hold or reserve seats.
- Does not process payments.
- Does not interact with checkout.
- Does not store ticketing account credentials.

It retrieves availability information and displays results to the user.

### Provider limitations

BookMyShow and District may restrict automated access, and their services can change.

If a provider blocks a request or changes its response format, FDFS reports the failure rather than inventing availability.

Use FDFS responsibly and respect the providers' applicable Terms of Service, rate limits and usage policies.

FDFS is an independent community project and is not affiliated with, sponsored by or endorsed by BookMyShow or District.

---

## Technology Stack

FDFS uses:

| Technology | Purpose |
|---|---|
| Python | Core application |
| Streamlit | Browser-based interface |
| SQLite | Local alert and activity storage |
| Telegram Bot API | Mobile notifications |
| ntfy | Alternative mobile notifications |
| keyring | Operating system credential storage |
| curl_cffi | Provider HTTP requests and TLS profiles |
| cryptography | Seat-map data processing |
| platformdirs | User-specific configuration and data directories |
| pytest | Automated testing |
| Ruff | Code linting and formatting |
| uv | Python project and dependency management |

---

## Development

### Clone the repository

```bash
git clone https://github.com/karpaganathank18/FDFS.git

cd FDFS
```

### Create a virtual environment

```bash
uv venv --python 3.12
```

### Install development and application dependencies

Windows PowerShell:

```powershell
uv pip install --python .\.venv\Scripts\python.exe -e ".[dev,app]"
```

Linux / macOS:

```bash
uv pip install --python .venv/bin/python -e ".[dev,app]"
```

### Run tests

Windows:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Linux / macOS:

```bash
.venv/bin/python -m pytest -q
```

Tests use offline fixtures and do not require real Telegram credentials or live provider requests.

### Run Ruff

```bash
uvx ruff check src tests

uvx ruff format --check src tests
```

### Continuous Integration

FDFS includes GitHub Actions CI for:

- Dependency installation.
- Ruff linting.
- Formatting verification.
- Automated pytest execution.

The workflow is defined in `.github/workflows/ci.yml`.

---

## Contributing

Contributions, suggestions, bug reports and improvements are welcome.

You can help FDFS through:

- Bug reports.
- Feature suggestions.
- Documentation improvements.
- UI and accessibility improvements.
- Testing and compatibility fixes.
- Code contributions.
- Security improvements.

### How to contribute

1. Fork the repository.
2. Create a feature branch.
3. Make your changes.
4. Run the automated tests.
5. Submit a Pull Request with a clear description of your changes.

Repository:

https://github.com/karpaganathank18/FDFS

Issues:

https://github.com/karpaganathank18/FDFS/issues

Please preserve the original upstream attribution and applicable third-party licence notices when contributing.

---

## Acknowledgements

FDFS is based on and extends the original **[seatfinder](https://github.com/AyushRajSinghParihar/seatfinder)** project created by **Ayush Raj Singh Parihar**.

FDFS is not written from scratch. It is independently maintained and is not endorsed by or affiliated with the original author.

We sincerely thank **Ayush Raj Singh Parihar** for creating and sharing the original Seatfinder project, which provided the foundation for FDFS.

### Original upstream work

The original Seatfinder project provides foundational functionality including:

- Read-only BookMyShow and District providers.
- Seat-map parsing and BookMyShow seat-layout decryption.
- Contiguous seat-block detection.
- Geometric seat scoring.
- City fallback and discovery.
- Non-interactive CLI and JSON output contract.
- Watch functionality and core test fixtures.

### Additional functionality developed in FDFS

FDFS extends the original project with:

- **Browser application:** Streamlit interface, movie discovery, city selection, poster carousel and theatre preferences.
- **Smart ticket alerts:** Saved preference snapshots, SQLite persistence, scheduling and background availability monitoring.
- **Mobile notifications:** Telegram and ntfy integrations, credential management, notification redaction and testing.
- **User configuration:** Secure setup workflows, operating system credential-store integration and Windows launcher scripts.
- **Activity tracking:** Availability checks, match history, notification results and worker status.
- **Testing and maintenance:** Expanded offline test coverage, security improvements, documentation and ongoing project maintenance.

The original MIT licence and copyright attribution are preserved in `LICENSE`.

---

## License

FDFS preserves the original upstream **MIT License**.

See the [`LICENSE`](LICENSE) file for the complete licence text.

Original copyright:

Copyright (c) 2026 Ayush Raj Singh Parihar

Repository:

https://github.com/karpaganathank18/FDFS

Issues:

https://github.com/karpaganathank18/FDFS/issues

---

**FDFS – Find seats. Monitor availability. Get notified.**
