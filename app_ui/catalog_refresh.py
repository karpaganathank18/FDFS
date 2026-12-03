"""Controlled, discovery-derived master theatre catalogue refresh.

This reuses the existing, permitted movie-scoped discovery
(:meth:`SeatService.fetch_shows`) to collect the theatres that BookMyShow and
District actually list for a city's currently-running and advance-booking
movies, and records them - with provider attribution - into the persistent
master catalogue (:mod:`app_ui.theatre_catalog`).

It adds no Streamlit dependency, no new provider logic and no background worker:
it only calls the existing service read-only and the catalogue's record
function. The UI drives it on an explicit button press, injecting a cached
discover function and a progress callback so it never runs on an ordinary
Streamlit rerun.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from seatfinder.errors import SeatfinderError
from seatfinder.preferences import SelectedMovie
from seatfinder.search import movie_ref_from_selection
from seatfinder.service import SeatService

from . import theatre_catalog

DiscoverFn = Callable[[SeatService, str, SelectedMovie], dict[str, list[str]]]
ProgressFn = Callable[[int, int, "str | None"], None]


@dataclass(slots=True)
class RefreshResult:
    """Real outcome of a catalogue refresh, for honest UI display."""

    city: str
    movies_total: int = 0
    movies_ok: int = 0
    movies_failed: int = 0
    theatres_before: int = 0
    theatres_after: int = 0
    bms_count: int = 0
    district_count: int = 0
    both_count: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def theatres_added(self) -> int:
        return max(0, self.theatres_after - self.theatres_before)


def _resolve_city(service: SeatService, city_name: str):
    try:
        return service.catalog.resolve_city(city_name)
    except SeatfinderError:
        city, _ = service.resolve(city_name, None)
        return city


def discover_by_provider(
    service: SeatService,
    city_name: str,
    movie: SelectedMovie,
    date: str | None = None,
) -> dict[str, list[str]]:
    """Venue names a movie is listed at, grouped by provider.

    Reuses ``SeatService.fetch_shows`` (the existing discovery path) with the
    backend's own "earliest" date resolution, and buckets the returned shows by
    ``platform``. Read-only; it never books or holds.
    """
    movie_ref = movie_ref_from_selection(movie)
    city = _resolve_city(service, city_name)
    bundle = service.fetch_shows(city, movie_ref, date or "earliest")
    grouped: dict[str, set[str]] = {}
    for show in bundle.shows:
        name = (show.venue_name or "").strip()
        if name:
            grouped.setdefault(show.platform, set()).add(name)
    return {prov: sorted(names) for prov, names in grouped.items()}


def eligible_movies(cards) -> list:
    """Movies worth discovering: any with a resolvable provider ID.

    Booking status is not a reliable gate — BookMyShow returns every movie as
    ``"unknown"`` because its explore page exposes no booking flags, and an
    ``"unknown"`` status does not mean bookings are closed.  The only criterion
    that matters is whether the backend can actually fetch shows for the movie:
    a resolvable provider ID (BMS event code or District content ID).
    """
    out = []
    for card in cards or []:
        try:
            resolvable = card.to_selected_movie().is_resolvable()
        except Exception:  # noqa: BLE001 - malformed card is simply skipped
            resolvable = False
        if resolvable:
            out.append(card)
    return out


def refresh_catalogue(
    service: SeatService,
    city_name: str,
    cards,
    *,
    discover: DiscoverFn | None = None,
    progress: ProgressFn | None = None,
) -> RefreshResult:
    """Consolidate permitted discovery for eligible movies into the catalogue.

    For each currently-listed / advance-booking movie it discovers the venues
    each provider lists and records them (with provider attribution) in the
    city's persistent master catalogue. A provider or movie failure is captured
    and skipped so previously learned theatres are preserved. Returns a
    :class:`RefreshResult` with real counts for the UI to display.
    """
    discover = discover or discover_by_provider
    targets = eligible_movies(cards)
    result = RefreshResult(
        city=city_name,
        movies_total=len(targets),
        theatres_before=len(theatre_catalog.known_theatres(city_name)),
    )
    total = len(targets)
    for index, card in enumerate(targets):
        if progress:
            progress(index, total, card.title)
        try:
            grouped = discover(service, city_name, card.to_selected_movie())
        except SeatfinderError as exc:
            result.movies_failed += 1
            result.errors.append(f"{card.title}: {exc.message}")
            continue
        except Exception as exc:  # noqa: BLE001 - never let one movie break refresh
            result.movies_failed += 1
            result.errors.append(f"{card.title}: {exc}")
            continue
        result.movies_ok += 1
        for prov, names in grouped.items():
            if names:
                theatre_catalog.record_theatres(city_name, names, provider=prov)
    if progress:
        progress(total, total, None)
    # Record the refresh time even if nothing new was found, so the UI can show
    # an honest "last updated"; previously learned theatres are untouched.
    theatre_catalog.mark_refreshed(city_name)
    meta = theatre_catalog.catalogue_metadata(city_name)
    result.theatres_after = meta["total_count"]
    result.bms_count = meta["bms_count"]
    result.district_count = meta["district_count"]
    result.both_count = meta["both_count"]
    return result
