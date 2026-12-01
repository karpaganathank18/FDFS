"""User preferences for the SeatFinder browser app.

This module holds the choices a user makes in the web UI and the rules that
check those choices make sense. It is deliberately plain Python: no network
calls and no Streamlit imports, so every rule here can be unit-tested offline
and reused by both the search layer and the UI.

Key ideas a beginner should know:

* Times are stored as "minutes from midnight" in Indian Standard Time (IST).
  Midnight is 0, 6 AM is 360, noon is 720, 10 PM is 1320 and the end of the
  day is 1440 (that is 24:00). We use an *inclusive* start and an *exclusive*
  end, written ``start <= minute < end``. That avoids a show that starts
  exactly at a boundary being counted in two windows at once.
* Theatres are stored in *priority order*: the first theatre in the list is
  priority 1 (checked first).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date as date_cls

from .catalog import normalize

# Named time windows, in minutes-from-midnight IST. Start inclusive, end
# exclusive. 1440 means 24:00 (end of the day). "Late night" stops at 1440
# rather than wrapping past midnight, which keeps each window simple.
TIME_WINDOWS: dict[str, tuple[int, int]] = {
    "Early morning (12 AM-6 AM)": (0, 360),
    "Morning (6 AM-12 PM)": (360, 720),
    "Afternoon (12 PM-6 PM)": (720, 1080),
    "Evening (6 PM-10 PM)": (1080, 1320),
    "Afternoon and evening (1 PM-10 PM)": (780, 1320),
    "Late night (10 PM-12 AM)": (1320, 1440),
}

# Languages offered in the UI. "Unknown" is handled separately via the
# include_unknown_languages flag, so it is not in this list.
SUPPORTED_LANGUAGES = ["Tamil", "English", "Hindi", "Telugu"]

# Default theatre preferences for Chennai, in priority order.
DEFAULT_CHENNAI_THEATRES = ["Devi Cinemas", "Ega Cinemas", "Rohini Silver Screens"]

UNKNOWN_LANGUAGE = "Unknown"


@dataclass(slots=True)
class SelectedMovie:
    """A movie the user picked, with the provider identifiers preserved.

    The identifiers (``bms_event_code`` / ``district_content_id``) are what the
    providers actually need to look up shows and seat maps. We keep both so a
    search can use whichever platform has the movie.
    """

    title: str
    bms_event_code: str | None = None
    bms_slug: str | None = None
    district_content_id: str | None = None
    district_slug: str | None = None
    language: str | None = None

    def is_resolvable(self) -> bool:
        """True if at least one provider can look this movie up."""
        return bool(self.bms_event_code or self.district_content_id)


@dataclass(slots=True)
class TheatrePreference:
    """One preferred theatre and any explicit aliases for matching.

    Aliases let a user say "this venue is also written as ...". They help when
    a provider lists a cinema under a slightly different name.
    """

    name: str
    aliases: list[str] = field(default_factory=list)


@dataclass(slots=True)
class TimeWindow:
    """A span of the day in IST minutes, inclusive start and exclusive end.

    A window may wrap past midnight (for custom ranges like 10 PM-2 AM). In
    that case ``end_minute`` is less than ``start_minute`` and membership is
    the union of ``[start, 1440)`` and ``[0, end)``.
    """

    start_minute: int
    end_minute: int
    label: str = ""

    def contains(self, minute_of_day: int) -> bool:
        if self.end_minute <= self.start_minute:
            # Wraps past midnight, e.g. 22:00 -> 02:00.
            return minute_of_day >= self.start_minute or minute_of_day < self.end_minute
        return self.start_minute <= minute_of_day < self.end_minute


def named_window(label: str) -> TimeWindow:
    """Build a TimeWindow from one of the names in TIME_WINDOWS."""
    start, end = TIME_WINDOWS[label]
    return TimeWindow(start_minute=start, end_minute=end, label=label)


@dataclass(slots=True)
class Preferences:
    """Everything the user chose before pressing "Validate & Find Seats"."""

    city: str
    movie: SelectedMovie
    date: str  # YYYY-MM-DD
    theatres: list[TheatrePreference]  # priority order: index 0 == priority 1
    languages: list[str]
    include_unknown_languages: bool = False
    time_windows: list[TimeWindow] = field(default_factory=list)
    min_adjacent_seats: int = 2

    def validate(self) -> list[str]:
        """Return a list of human-readable problems (empty means valid)."""
        errors: list[str] = []
        if not (self.city or "").strip():
            errors.append("Select a city.")
        if not self.movie or not (self.movie.title or "").strip():
            errors.append("Select a movie.")
        elif not self.movie.is_resolvable():
            errors.append(
                f"'{self.movie.title}' has no BookMyShow or District identifier yet. "
                "Search for the movie and pick it from the results list."
            )
        errors.extend(self._validate_date())
        errors.extend(self._validate_theatres())
        if not self.languages and not self.include_unknown_languages:
            errors.append(
                "Select at least one language, or turn on 'Include unknown languages'."
            )
        errors.extend(self._validate_time_windows())
        if not (1 <= self.min_adjacent_seats <= 10):
            errors.append("Adjacent seats must be a number between 1 and 10.")
        return errors

    def _validate_date(self) -> list[str]:
        if not (self.date or "").strip():
            return ["Select a date."]
        try:
            date_cls.fromisoformat(self.date)
        except ValueError:
            return [f"Date '{self.date}' is not a valid YYYY-MM-DD date."]
        return []

    def _validate_theatres(self) -> list[str]:
        if not self.theatres:
            return ["Add at least one theatre to the priority list."]
        errors: list[str] = []
        seen: set[str] = set()
        for theatre in self.theatres:
            key = normalize(theatre.name)
            if not key:
                errors.append("Theatre names cannot be empty.")
                continue
            if key in seen:
                errors.append(f"Theatre '{theatre.name}' is listed more than once.")
            seen.add(key)
        return errors

    def _validate_time_windows(self) -> list[str]:
        if not self.time_windows:
            return ["Select at least one time window."]
        errors: list[str] = []
        for window in self.time_windows:
            label = window.label or f"{window.start_minute}-{window.end_minute}"
            in_range = (
                0 <= window.start_minute <= 1440 and 0 <= window.end_minute <= 1440
            )
            if not in_range:
                errors.append(f"Time window '{label}' is out of the 0-1440 range.")
            elif window.start_minute == window.end_minute:
                errors.append(f"Time window '{label}' has zero length.")
        return errors
