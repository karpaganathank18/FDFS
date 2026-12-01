"""Preference-based show search with theatre-priority seat checking.

This is the "brain" that sits between the UI and the existing ``SeatService``.
Given the user's ``Preferences`` it:

1. fetches shows once (network) via the existing service,
2. filters them with :mod:`seatfinder.filters`,
3. groups the survivors by preferred theatre,
4. walks the theatres in priority order and, for each eligible show (in
   chronological order), fetches one seat map and runs the existing
   ``find_blocks`` logic,
5. evaluates *every* eligible theatre (full evaluation), then recommends the
   highest-priority theatre that has a confirmed block and offers the rest as
   alternatives. Within a single theatre it still stops at the first show that
   confirms a block (no need to keep checking that theatre once it matches).

Why we fetch seats one show at a time instead of calling
``SeatService.fetch_seats`` on the whole bundle: that method defaults to a
limit and, for ``platform="both"``, round-robins between providers, which can
reorder or skip a higher-priority theatre. Driving it one show at a time keeps
the priority order exact and lets us stop early, while still reusing the
service's seat-map fetch, ``find_blocks`` call and error handling.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from . import filters
from .errors import SeatfinderError
from .models import MovieRef, Show
from .preferences import Preferences, SelectedMovie
from .service import SeatService, ShowBundle

IST = timezone(timedelta(hours=5, minutes=30))

# Per-theatre outcome codes. The UI turns these into badges and messages.
MATCH = "match"  # confirmed adjacent-seat block found
LISTED_NO_BLOCK = "listed_no_block"  # shows checked, no matching block
LISTED_NOT_ELIGIBLE = "listed_not_eligible"  # shows exist but filtered out
NOT_LISTED = "not_listed"  # theatre has no show for this movie/date
SEAT_UNKNOWN = "seat_unknown"  # every seat request for it failed
NOT_CHECKED = "not_checked"  # skipped: a higher priority already matched


@dataclass(slots=True)
class ShowCheck:
    """The result of looking at one show (and maybe its seat map)."""

    show: Show
    checked: bool
    block_found: bool
    best_blocks: list[dict]
    seat_summary: dict | None
    seat_error: dict | None
    language_known: bool


@dataclass(slots=True)
class ExcludedShow:
    """A show at a preferred theatre that was filtered out, and why."""

    show: Show
    reasons: list[str]


@dataclass(slots=True)
class TheatreResult:
    """What happened for one preferred theatre."""

    name: str
    priority: int  # 1-based
    status: str
    listed_for_date: bool
    eligible_count: int
    checks: list[ShowCheck] = field(default_factory=list)
    reason: str = ""
    excluded: list[ExcludedShow] = field(default_factory=list)


@dataclass(slots=True)
class SearchResult:
    """The whole outcome handed back to the UI."""

    city_name: str
    movie_title: str
    date: str
    checked_at: str
    recommended: ShowCheck | None
    recommended_priority: int | None
    theatres: list[TheatreResult]
    provider_warnings: list[dict]
    uncertain_before_recommendation: list[str]
    alternatives: list[TheatreResult] = field(default_factory=list)
    error: str | None = None


def movie_ref_from_selection(selected: SelectedMovie) -> MovieRef:
    """Build the backend's MovieRef, preserving the provider identifiers."""
    return MovieRef(
        title=selected.title,
        bms_event_code=selected.bms_event_code,
        bms_slug=selected.bms_slug,
        district_content_id=selected.district_content_id,
        district_slug=selected.district_slug,
        language=selected.language,
    )


def _resolve_city(service: SeatService, city_name: str):
    """Resolve a city from the bundled catalog, falling back to live lookup."""
    try:
        return service.catalog.resolve_city(city_name)
    except SeatfinderError:
        city, _ = service.resolve(city_name, None)
        return city


def _chronological(shows: list[Show]) -> list[Show]:
    # Deterministic tie-breaker: start time, then platform, then stable id.
    return sorted(shows, key=lambda s: (s.starts_at, s.platform, s.show_id))


def _exclusion_reasons(show: Show, preferences: Preferences) -> list[str]:
    """Exact reasons a listed show did not qualify (for the search summary)."""
    reasons: list[str] = []
    if not filters.date_matches(show, preferences.date):
        reasons.append(f"different date ({show.starts_at[:10]})")
    if not filters.language_matches(
        show, preferences.languages, preferences.include_unknown_languages
    ):
        label = (show.language or "").strip() or "unverified"
        reasons.append(f"language {label} not in your selection")
    if not filters.time_matches(show, preferences.time_windows):
        reasons.append(
            f"starts {show.starts_at[11:16]} IST, outside the selected time windows"
        )
    return reasons or ["filtered out"]


def _fetch_one_seat_map(
    service: SeatService, bundle: ShowBundle, show: Show, min_seats: int
) -> dict:
    """Fetch and analyse the seat map for a single show via the service.

    We wrap the show in a one-show bundle so ``fetch_seats`` cannot reorder or
    skip it. It returns the show dict plus ``best_blocks``, ``block_found``,
    ``seat_map`` and (on failure) ``seat_map_error``.
    """
    one = ShowBundle(
        city=bundle.city, movie=bundle.movie, date=bundle.date, shows=[show]
    )
    results = service.fetch_seats(one, min_seats=min_seats, limit=1, detail="summary")
    return results[0] if results else {}


def _to_check(show: Show, item: dict) -> ShowCheck:
    seat_map = item.get("seat_map") or None
    summary = seat_map.get("summary") if isinstance(seat_map, dict) else None
    return ShowCheck(
        show=show,
        checked=True,
        block_found=bool(item.get("block_found")),
        best_blocks=item.get("best_blocks") or [],
        seat_summary=summary,
        seat_error=item.get("seat_map_error"),
        language_known=bool((show.language or "").strip()),
    )


def _checked_status(
    listed: list[Show],
    eligible: list[Show],
    checks: list[ShowCheck],
    found_here: bool,
    any_error: bool,
    any_success: bool,
) -> tuple[str, str]:
    if found_here:
        return MATCH, "Confirmed adjacent seats available."
    if not listed:
        return NOT_LISTED, "No shows listed for this movie and date."
    if not eligible:
        return (
            LISTED_NOT_ELIGIBLE,
            "Shows exist but none match the selected languages or time windows.",
        )
    if any_error and not any_success:
        return (
            SEAT_UNKNOWN,
            (
                "Seat layout could not be read (provider unavailable or request "
                "failed); availability is unknown, not confirmed empty."
            ),
        )
    if any_error:
        return (
            LISTED_NO_BLOCK,
            (
                "Some seat layouts failed to load; no matching block in the ones "
                "that did load."
            ),
        )
    return LISTED_NO_BLOCK, "Listed, but no matching adjacent-seat block was found."


def _all_not_listed(prefs, reason: str) -> list[TheatreResult]:
    return [
        TheatreResult(
            name=pref.name,
            priority=index + 1,
            status=NOT_LISTED,
            listed_for_date=False,
            eligible_count=0,
            checks=[],
            reason=reason,
        )
        for index, pref in enumerate(prefs)
    ]


def discover_venues(
    service: SeatService,
    city_name: str,
    selected: SelectedMovie,
    date: str,
) -> tuple[list[str], list[dict]]:
    """List the venue names that have shows for this movie and date.

    Used by the UI's "Discover theatres" button so a user can merge real venue
    names into their saved preferences. Makes one network call via the service.
    Returns ``(venue_names, provider_warnings)``.
    """
    movie = movie_ref_from_selection(selected)
    city = _resolve_city(service, city_name)
    bundle = service.fetch_shows(city, movie, date)
    names = sorted({s.venue_name for s in bundle.shows if s.starts_at[:10] == date})
    warnings = [w.to_dict() for w in bundle.warnings]
    return names, warnings


def show_dates_for(
    service: SeatService,
    city_name: str,
    selected: SelectedMovie,
    release_date: str | None = None,
) -> tuple[list[str], list[dict]]:
    """Return the verified show dates for a movie in a city (one network call).

    Reuses ``fetch_shows`` with date resolution left to the backend; the bundle
    carries the provider-reported ``show_dates`` (the dates that actually have
    listings). Returns ``(sorted_dates, provider_warnings)``.
    """
    movie = movie_ref_from_selection(selected)
    if release_date:
        movie.release_date = release_date
    city = _resolve_city(service, city_name)
    bundle = service.fetch_shows(city, movie, None)
    dates = sorted({d for d in bundle.show_dates if d})
    warnings = [w.to_dict() for w in bundle.warnings]
    return dates, warnings


def run_search(
    service: SeatService,
    preferences: Preferences,
    *,
    pace_seconds: float = 1.0,
    sleeper: Callable[[float], None] = time.sleep,
    now: datetime | None = None,
) -> SearchResult:
    """Run the full preference search and return a structured result.

    ``pace_seconds`` adds a human-like pause between seat-map requests (set to
    0 in tests). ``sleeper`` and ``now`` are injectable for testing.
    """
    checked_at = (now or datetime.now(IST)).isoformat(timespec="seconds")
    movie = movie_ref_from_selection(preferences.movie)
    city = _resolve_city(service, preferences.city)

    try:
        bundle = service.fetch_shows(city, movie, preferences.date)
    except SeatfinderError as exc:
        return SearchResult(
            city_name=city.name,
            movie_title=movie.title,
            date=preferences.date,
            checked_at=checked_at,
            recommended=None,
            recommended_priority=None,
            theatres=_all_not_listed(
                preferences.theatres, "Could not load show listings."
            ),
            provider_warnings=[{"code": exc.code, "message": exc.message}],
            uncertain_before_recommendation=[],
            error=exc.message,
        )

    provider_warnings = [w.to_dict() for w in bundle.warnings]

    # "listed" = any show for the chosen date at that theatre (before the
    # language/time filters). "eligible" = survives every filter. Comparing the
    # two lets us tell "theatre not listed" from "listed but filtered out".
    date_shows = filters.filter_by_date(bundle.shows, preferences.date)
    eligible = filters.eligible_shows(bundle.shows, preferences)
    listed_groups = filters.group_by_theatre(date_shows, preferences.theatres)
    eligible_groups = filters.group_by_theatre(eligible, preferences.theatres)
    all_groups = filters.group_by_theatre(bundle.shows, preferences.theatres)
    eligible_ids = {show.show_id for show in eligible}

    theatres: list[TheatreResult] = []
    seat_calls = 0

    # Full evaluation: check every *eligible* theatre, even after one matches.
    # Theatres filtered out by date/language/time make no network calls.
    for index, pref in enumerate(preferences.theatres):
        priority = index + 1
        listed = listed_groups[index]
        eligible_here = _chronological(eligible_groups[index])
        excluded = [
            ExcludedShow(show, _exclusion_reasons(show, preferences))
            for show in _chronological(all_groups[index])
            if show.show_id not in eligible_ids
        ]

        checks: list[ShowCheck] = []
        found_here = False
        any_error = False
        any_success = False

        for show in eligible_here:
            if seat_calls and pace_seconds:
                sleeper(pace_seconds)
            seat_calls += 1
            item = _fetch_one_seat_map(
                service, bundle, show, preferences.min_adjacent_seats
            )
            check = _to_check(show, item)
            checks.append(check)
            if check.seat_error:
                any_error = True
            else:
                any_success = True
            if check.block_found:
                # First confirmed show for this theatre is enough to mark it a
                # match; no need to keep checking this theatre's later shows.
                found_here = True
                break

        status, reason = _checked_status(
            listed, eligible_here, checks, found_here, any_error, any_success
        )
        theatres.append(
            TheatreResult(
                name=pref.name,
                priority=priority,
                status=status,
                listed_for_date=bool(listed),
                eligible_count=len(eligible_here),
                checks=checks,
                reason=reason,
                excluded=excluded,
            )
        )

    # Recommend the highest-priority theatre that matched (theatres are already
    # in priority order). The other matches become alternatives.
    recommended: ShowCheck | None = None
    recommended_priority: int | None = None
    for theatre in theatres:
        if theatre.status == MATCH:
            recommended = next(c for c in theatre.checks if c.block_found)
            recommended_priority = theatre.priority
            break

    alternatives = [
        theatre
        for theatre in theatres
        if theatre.status == MATCH and theatre.priority != recommended_priority
    ]

    # Higher-priority theatres that could not be verified (seat request failed)
    # are flagged so the UI can caveat the recommendation below them.
    if recommended_priority is not None:
        uncertain_before = [
            theatre.name
            for theatre in theatres
            if theatre.status == SEAT_UNKNOWN
            and theatre.priority < recommended_priority
        ]
    else:
        uncertain_before = []

    return SearchResult(
        city_name=city.name,
        movie_title=movie.title,
        date=preferences.date,
        checked_at=checked_at,
        recommended=recommended,
        recommended_priority=recommended_priority,
        theatres=theatres,
        provider_warnings=provider_warnings,
        uncertain_before_recommendation=uncertain_before,
        alternatives=alternatives,
    )
