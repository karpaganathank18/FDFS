"""City-level movie discovery and honest booking-status labelling.

This turns the merged entries from ``SeatService.discover_movies`` into tidy
``MovieCard`` objects the UI shows as poster cards, and sorts them into four
honest buckets:

* **Now showing** - District confirms current, bookable shows (release reached).
* **Advance booking** - District confirms bookable shows for a future release.
* **Upcoming** - listed as not-yet-released / no shows, with no open booking.
* **Status unverified** - we cannot confirm the booking state (e.g. a
  BookMyShow-only listing, whose explore page does not expose booking flags).

Only District exposes reliable booking metadata (``not_released`` /
``has_no_shows`` / ``release_date``). We never guess "now showing" for a title
we cannot verify; it stays "Status unverified" and remains visible under
*All movies*. An unverified movie is therefore never treated as "bookings
closed".
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from .catalog import normalize
from .models import City
from .preferences import SelectedMovie
from .service import SeatService

IST = timezone(timedelta(hours=5, minutes=30))

# Category values (describe the *listing*, not whether seats are free).
NOW_SHOWING = "now_showing"
ADVANCE = "advance"
UPCOMING = "upcoming"
UNKNOWN = "unknown"

CATEGORY_LABEL = {
    NOW_SHOWING: "Now showing",
    ADVANCE: "Advance booking",
    UPCOMING: "Upcoming",
    UNKNOWN: "Status unverified",
}

_ORDER = {NOW_SHOWING: 0, ADVANCE: 1, UPCOMING: 2, UNKNOWN: 3}

# Backwards-compatible alias (Phase 1.1 called a bookable movie "open").
BOOKINGS_OPEN = NOW_SHOWING


def today_ist() -> str:
    return datetime.now(IST).date().isoformat()


@dataclass(slots=True)
class MovieCard:
    """One movie ready to display, with provider IDs and a poster hint."""

    title: str
    booking_status: str
    release_date: str | None = None
    language: str | None = None
    poster: str | None = None
    bms_event_code: str | None = None
    bms_slug: str | None = None
    district_content_id: str | None = None
    district_slug: str | None = None
    platforms: list[str] = field(default_factory=list)

    @property
    def key(self) -> str:
        return normalize(self.title)

    @property
    def category_label(self) -> str:
        return CATEGORY_LABEL.get(self.booking_status, CATEGORY_LABEL[UNKNOWN])

    def to_selected_movie(self) -> SelectedMovie:
        return SelectedMovie(
            title=self.title,
            bms_event_code=self.bms_event_code,
            bms_slug=self.bms_slug,
            district_content_id=self.district_content_id,
            district_slug=self.district_slug,
            language=self.language,
        )


@dataclass(slots=True)
class CatalogResult:
    """Outcome of a discovery run, ready for the UI to render and summarise."""

    cards: list[MovieCard]
    warnings: list[dict] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    partial: bool = False
    note: str | None = None


def classify_booking_status(entry: dict, today: str | None = None) -> str:
    """Decide the category for a merged entry using District metadata.

    * ``has_no_shows is False`` -> has bookable shows: *now showing* if the
      release date has arrived, otherwise *advance booking*.
    * explicitly not released, or a future release with no shows yet ->
      *upcoming*.
    * anything else (including BookMyShow-only entries) -> *unknown*.
    """
    today = today or today_ist()
    district = entry.get("district") or {}
    if district:
        has_no_shows = district.get("has_no_shows")
        not_released = bool(district.get("not_released"))
        release = district.get("release_date")
        future_release = bool(release) and str(release) > today
        if has_no_shows is False:
            return ADVANCE if future_release else NOW_SHOWING
        if not_released or future_release:
            return UPCOMING
    return UNKNOWN


def entry_to_card(entry: dict, today: str | None = None) -> MovieCard:
    bms = entry.get("bms") or {}
    district = entry.get("district") or {}
    platforms: list[str] = []
    if bms:
        platforms.append("bms")
    if district:
        platforms.append("district")
    return MovieCard(
        title=entry.get("title") or "",
        booking_status=classify_booking_status(entry, today),
        release_date=district.get("release_date"),
        language=district.get("language"),
        poster=entry.get("poster") or bms.get("image") or district.get("image"),
        bms_event_code=bms.get("event_code"),
        bms_slug=bms.get("slug"),
        district_content_id=district.get("content_id"),
        district_slug=district.get("slug"),
        platforms=platforms,
    )


def _sort_key(card: MovieCard) -> tuple[int, str]:
    return (_ORDER.get(card.booking_status, 9), card.title.casefold())


def discover_movies(
    service: SeatService,
    city: City,
    *,
    query: str = "",
    limit: int = 40,
    today: str | None = None,
) -> CatalogResult:
    """Discover and categorise movies for a city.

    Returns a :class:`CatalogResult`. ``partial`` is True when a provider failed
    or only one provider contributed, so the UI can label the catalogue
    honestly instead of implying it is complete.
    """
    today = today or today_ist()
    entries, warnings = service.discover_movies(city, query=query, limit=limit)
    cards = [entry_to_card(e, today) for e in entries if (e.get("title") or "")]
    cards.sort(key=_sort_key)

    sources = sorted({p for card in cards for p in card.platforms})
    expected = set(service.selected_platforms())
    warning_dicts = [w.to_dict() for w in warnings]
    partial = bool(warning_dicts) or set(sources) != expected

    note: str | None = None
    if not cards:
        note = (
            "No movies were returned for this city. A provider may be "
            "unreachable from this network, or there may be no current listings."
        )
    elif partial:
        missing = expected - set(sources)
        if missing:
            note = (
                "Showing a partial catalogue: "
                + ", ".join(sorted(missing))
                + " did not return results."
            )
        else:
            note = "Showing a partial catalogue; some provider data was missing."

    return CatalogResult(
        cards=cards,
        warnings=warning_dicts,
        sources=sources,
        partial=partial,
        note=note,
    )


def cards_for_status(cards: list[MovieCard], status: str | None) -> list[MovieCard]:
    """Filter cards by category; ``None`` or ``"all"`` returns everything."""
    if not status or status == "all":
        return list(cards)
    return [card for card in cards if card.booking_status == status]


def _enrich(base: MovieCard, extra: MovieCard) -> MovieCard:
    """Fill gaps in ``base`` from ``extra`` without losing existing data.

    Used when the same movie is found by two routes (e.g. a BookMyShow explore
    listing later enriched by a District keyword search): we keep both provider
    IDs, adopt a poster/metadata we did not have, and upgrade an "unverified"
    status once a provider can confirm it.
    """
    base.bms_event_code = base.bms_event_code or extra.bms_event_code
    base.bms_slug = base.bms_slug or extra.bms_slug
    base.district_content_id = base.district_content_id or extra.district_content_id
    base.district_slug = base.district_slug or extra.district_slug
    base.poster = base.poster or extra.poster
    base.release_date = base.release_date or extra.release_date
    base.language = base.language or extra.language
    for platform in extra.platforms:
        if platform not in base.platforms:
            base.platforms.append(platform)
    if base.booking_status == UNKNOWN and extra.booking_status != UNKNOWN:
        base.booking_status = extra.booking_status
    return base


def merge_cards(existing: list[MovieCard], new: list[MovieCard]) -> list[MovieCard]:
    """Merge newly found cards into an existing list, de-duplicating by title.

    Existing order is preserved; a matching movie is enriched in place rather
    than duplicated, and genuinely new movies are appended.
    """
    by_key: dict[str, MovieCard] = {}
    order: list[str] = []
    for card in [*existing, *new]:
        if card.key in by_key:
            _enrich(by_key[card.key], card)
        else:
            by_key[card.key] = card
            order.append(card.key)
    return [by_key[key] for key in order]


def reconcile_cards(
    new_cards: list[MovieCard],
    default_card: MovieCard,
    selected_key: str | None,
) -> tuple[list[MovieCard], str]:
    """Finalise a freshly discovered list before it reaches the UI.

    * Guarantees the bundled default movie stays selectable (so the app always
      works offline), appending it only if discovery did not already return it.
    * Keeps the current selection if it still exists, otherwise selects the
      first card.
    """
    cards = list(new_cards)
    if not cards:
        cards = [default_card]
    elif not any(c.key == default_card.key for c in cards):
        cards.append(default_card)
    if any(c.key == selected_key for c in cards):
        return cards, selected_key or cards[0].key
    return cards, cards[0].key
