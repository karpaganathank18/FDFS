"""Suggest a sensible default show-date for a selected movie.

Pure logic (no network, no Streamlit) so it is easy to test. Given today's
date (IST), a movie's release date and the verified show dates a provider
returned for the chosen city, it decides which date the picker should default
to and a short message explaining the choice.

The rules, in order:

* **Upcoming movie** (release date is in the future): prefer the earliest
  *verified* future show date; otherwise fall back to the release date, making
  clear that a release date is not a confirmed bookable show date.
* **Released movie** (release date today or earlier): default to today; if
  there is no show today but later dates exist, suggest the next one.
* **Unknown** (no release date and no show dates): default to today with a
  gentle note, never inventing release information.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))

# Reason codes travel with the suggestion so the UI can caption it.
DATE_TODAY = "today"  # released; a show is (or may be) on today
DATE_NEXT_SHOW = "next_show"  # released but nothing today; next verified date
DATE_SHOW = "show_date"  # a verified first/again show date (upcoming/unknown)
DATE_RELEASE = "release_date"  # release date, bookings not confirmed yet
DATE_UNKNOWN = "unknown"  # no release/show info at all


@dataclass(slots=True)
class DateSuggestion:
    date: str  # YYYY-MM-DD
    reason: str
    message: str | None = None


def today_ist() -> str:
    """Today's calendar date in Indian Standard Time, as YYYY-MM-DD."""
    return datetime.now(IST).date().isoformat()


def _fmt(value: str) -> str:
    try:
        return datetime.strptime(value, "%Y-%m-%d").strftime("%d %b %Y")
    except ValueError:
        return value


def suggest_date(
    today: str,
    release_date: str | None,
    show_dates: list[str] | None,
) -> DateSuggestion:
    """Pick the default date. ``today`` and dates are YYYY-MM-DD strings."""
    dates = sorted({d for d in (show_dates or []) if d})
    future = [d for d in dates if d >= today]
    release = release_date or None
    released = release is not None and release <= today
    upcoming = release is not None and release > today

    if upcoming:
        if future:
            first = future[0]
            if first == release:
                return DateSuggestion(
                    first, DATE_SHOW, "Opening day — first confirmed show date."
                )
            return DateSuggestion(
                first, DATE_SHOW, f"First confirmed show date ({_fmt(first)})."
            )
        return DateSuggestion(
            release,
            DATE_RELEASE,
            f"Release date ({_fmt(release)}); bookable show dates not confirmed yet.",
        )

    if released:
        if today in dates:
            return DateSuggestion(today, DATE_TODAY, None)
        if future:
            return DateSuggestion(
                future[0],
                DATE_NEXT_SHOW,
                f"No shows listed for today; next available date is {_fmt(future[0])}.",
            )
        return DateSuggestion(today, DATE_TODAY, None)

    # Unknown release date.
    if future:
        return DateSuggestion(
            future[0],
            DATE_SHOW,
            f"Using the first available show date ({_fmt(future[0])}).",
        )
    return DateSuggestion(
        today,
        DATE_UNKNOWN,
        "Release date unavailable. Select your preferred date manually.",
    )
