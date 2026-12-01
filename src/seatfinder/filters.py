"""Pure, reusable filters that decide which shows match the user's wishes.

None of these functions touch the network. They take the backend's ``Show``
objects (already fetched) plus the user's ``Preferences`` and return the shows
that qualify. Keeping the rules here means the priority search and the UI use
exactly the same logic, and each rule can be tested on its own.

The four rules are:

* theatre matching  (token based, so "Ega Cinemas" never matches "Egatoor")
* language matching (empty language means "Unknown")
* IST time-window matching
* date matching
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from .catalog import normalize
from .models import Show
from .preferences import Preferences, TheatrePreference, TimeWindow

IST = timezone(timedelta(hours=5, minutes=30))

# Words that show up in lots of cinema names. On their own they must not drive
# a match, otherwise every "... Cinemas" would match every other "... Cinemas".
_GENERIC_VENUE_WORDS = {
    "cinema",
    "cinemas",
    "theatre",
    "theatres",
    "theater",
    "theaters",
    "screen",
    "screens",
    "multiplex",
    "cineplex",
    "pictures",
    "picture",
    "talkies",
    "the",
    "mall",
}


def venue_tokens(name: str) -> set[str]:
    """Split a venue name into a set of lowercase word tokens."""
    return set(normalize(name).split())


def theatre_matches(venue_name: str, pref: TheatrePreference) -> bool:
    """Decide if a venue name refers to the preferred theatre.

    We compare whole *words*, not substrings. The preference's distinctive
    words (everything except generic words like "cinemas") must all appear as
    words in the venue name. So "Ega Cinemas" needs the word "ega" in the
    venue; "Egatoor" is a different word and will not match.
    """
    venue = venue_tokens(venue_name)
    if not venue:
        return False
    for candidate in (pref.name, *pref.aliases):
        tokens = venue_tokens(candidate)
        if not tokens:
            continue
        distinctive = tokens - _GENERIC_VENUE_WORDS
        needed = distinctive or tokens  # fall back if the name is all-generic
        if needed <= venue:
            return True
    return False


def match_theatre_index(venue_name: str, prefs: list[TheatrePreference]) -> int | None:
    """Return the priority index of the first matching theatre, or None."""
    for index, pref in enumerate(prefs):
        if theatre_matches(venue_name, pref):
            return index
    return None


def filter_by_theatres(shows: list[Show], prefs: list[TheatrePreference]) -> list[Show]:
    return [s for s in shows if match_theatre_index(s.venue_name, prefs) is not None]


def group_by_theatre(
    shows: list[Show], prefs: list[TheatrePreference]
) -> list[list[Show]]:
    """Bucket shows into one list per preferred theatre (same order as prefs).

    A show lands in the bucket of the *first* preference it matches, so a show
    is never counted twice even if two preferences could both match it.
    """
    groups: list[list[Show]] = [[] for _ in prefs]
    for show in shows:
        index = match_theatre_index(show.venue_name, prefs)
        if index is not None:
            groups[index].append(show)
    return groups


# --------------------------------------------------------------------------- #
# Language
# --------------------------------------------------------------------------- #


def show_language(show: Show) -> str | None:
    """Return the show's language, or None when the provider left it empty."""
    language = (show.language or "").strip()
    return language or None


def language_matches(show: Show, selected: list[str], include_unknown: bool) -> bool:
    language = show_language(show)
    if language is None:
        return include_unknown
    wanted = {value.strip().casefold() for value in selected}
    return language.casefold() in wanted


def filter_by_language(
    shows: list[Show], selected: list[str], include_unknown: bool
) -> list[Show]:
    return [s for s in shows if language_matches(s, selected, include_unknown)]


# --------------------------------------------------------------------------- #
# Time (IST)
# --------------------------------------------------------------------------- #


def show_minute_of_day(show: Show) -> int | None:
    """Minutes past midnight IST for a show, or None if the time is unparsable.

    ``starts_at`` already carries the +05:30 offset, but we convert to IST
    explicitly so a value from any source is evaluated in the same timezone.
    """
    try:
        parsed = datetime.fromisoformat(show.starts_at)
    except (ValueError, TypeError):
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=IST)
    parsed = parsed.astimezone(IST)
    return parsed.hour * 60 + parsed.minute


def time_matches(show: Show, windows: list[TimeWindow]) -> bool:
    minute = show_minute_of_day(show)
    if minute is None:
        return False
    return any(window.contains(minute) for window in windows)


def filter_by_time(shows: list[Show], windows: list[TimeWindow]) -> list[Show]:
    # A show is kept if it falls in *any* selected window. Because membership
    # is a yes/no test per show, overlapping windows never duplicate a show.
    return [s for s in shows if time_matches(s, windows)]


# --------------------------------------------------------------------------- #
# Date
# --------------------------------------------------------------------------- #


def date_matches(show: Show, date: str) -> bool:
    return show.starts_at[:10] == date


def filter_by_date(shows: list[Show], date: str) -> list[Show]:
    return [s for s in shows if date_matches(s, date)]


# --------------------------------------------------------------------------- #
# Everything together
# --------------------------------------------------------------------------- #


def eligible_shows(shows: list[Show], prefs: Preferences) -> list[Show]:
    """Apply date, theatre, language and time filters in one pass.

    The order does not change the result (each filter is independent); date and
    theatre are applied first because they usually remove the most shows.
    """
    result = filter_by_date(shows, prefs.date)
    result = filter_by_theatres(result, prefs.theatres)
    result = filter_by_language(
        result, prefs.languages, prefs.include_unknown_languages
    )
    result = filter_by_time(result, prefs.time_windows)
    return result
