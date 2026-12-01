"""Offline tests for movie discovery, categorisation and reconciliation."""

from seatfinder import discovery
from seatfinder.models import City, Warning


def _city():
    return City(
        name="Chennai",
        bms_slug="chennai",
        district_city_key="chennai",
        lat=13.0827,
        lng=80.2707,
    )


def _entry(title, *, district=None, bms=None, poster=None):
    return {"title": title, "bms": bms, "district": district, "poster": poster}


TODAY = "2026-12-17"


def test_classify_four_categories():
    now = _entry("A", district={"has_no_shows": False, "release_date": "2026-12-10"})
    advance = _entry(
        "B", district={"has_no_shows": False, "release_date": "2027-05-01"}
    )
    upcoming = _entry("C", district={"has_no_shows": True, "not_released": True})
    future_no_shows = _entry(
        "D", district={"has_no_shows": True, "release_date": "2027-01-01"}
    )
    bms_only = _entry("E", bms={"event_code": "ET1"})
    assert discovery.classify_booking_status(now, TODAY) == discovery.NOW_SHOWING
    assert discovery.classify_booking_status(advance, TODAY) == discovery.ADVANCE
    assert discovery.classify_booking_status(upcoming, TODAY) == discovery.UPCOMING
    assert (
        discovery.classify_booking_status(future_no_shows, TODAY) == discovery.UPCOMING
    )
    assert discovery.classify_booking_status(bms_only, TODAY) == discovery.UNKNOWN


def test_entry_to_card_preserves_identifiers_and_poster():
    entry = _entry(
        "Avengers: Doomsday",
        bms={"event_code": "ET00439706", "slug": "avengers-doomsday"},
        district={
            "content_id": "176735",
            "slug": "avengers-doomsday",
            "has_no_shows": False,
            "release_date": "2026-12-10",
            "language": "English",
        },
        poster="https://img.example/poster.jpg",
    )
    card = discovery.entry_to_card(entry, TODAY)
    assert card.bms_event_code == "ET00439706"
    assert card.district_content_id == "176735"
    assert card.booking_status == discovery.NOW_SHOWING
    assert card.category_label == "Now showing"
    assert card.poster == "https://img.example/poster.jpg"
    assert set(card.platforms) == {"bms", "district"}
    assert card.to_selected_movie().is_resolvable()


class _FakeService:
    def __init__(self, entries, warnings=None, platforms=("bms", "district")):
        self.entries = entries
        self.warnings = warnings or []
        self.platforms = list(platforms)
        self.calls = []

    def discover_movies(self, city, *, query="", limit=40):
        self.calls.append((query, limit))
        return self.entries, self.warnings

    def selected_platforms(self):
        return list(self.platforms)


def test_discover_sorts_by_category_and_reports_sources():
    entries = [
        _entry(
            "Zeta", district={"has_no_shows": True, "not_released": True}
        ),  # upcoming
        _entry(
            "Alpha", district={"has_no_shows": False, "release_date": "2026-12-01"}
        ),  # now
        _entry("Mid", bms={"event_code": "ET9"}),  # unknown
    ]
    service = _FakeService(entries)
    result = discovery.discover_movies(service, _city(), limit=25, today=TODAY)
    assert [c.title for c in result.cards] == ["Alpha", "Zeta", "Mid"]
    assert service.calls == [("", 25)]
    assert set(result.sources) == {"bms", "district"}
    assert result.partial is False
    assert result.warnings == []


def test_discover_partial_when_one_provider_fails():
    entries = [_entry("Solo", bms={"event_code": "ET1"})]
    warning = Warning(code="E_BLOCKED", message="blocked", platform="district")
    service = _FakeService(entries, warnings=[warning])
    result = discovery.discover_movies(service, _city(), today=TODAY)
    assert result.partial is True
    assert result.warnings[0]["platform"] == "district"
    assert result.sources == ["bms"]
    assert result.note and "partial" in result.note.lower()


def test_cards_for_status_filters():
    cards = discovery.discover_movies(
        _FakeService(
            [
                _entry(
                    "N", district={"has_no_shows": False, "release_date": "2026-12-01"}
                ),
                _entry("U", bms={"event_code": "ET2"}),
            ]
        ),
        _city(),
        today=TODAY,
    ).cards
    now = discovery.cards_for_status(cards, discovery.NOW_SHOWING)
    assert [c.title for c in now] == ["N"]
    assert len(discovery.cards_for_status(cards, "all")) == 2


def test_merge_cards_enriches_in_place_and_appends_new():
    bms_only = discovery.MovieCard(
        title="Avengers: Doomsday",
        booking_status=discovery.UNKNOWN,
        bms_event_code="ET00439706",
        poster=None,
        platforms=["bms"],
    )
    district_hit = discovery.MovieCard(
        title="Avengers: Doomsday",
        booking_status=discovery.UPCOMING,
        district_content_id="176735",
        poster="https://img/dd.jpg",
        platforms=["district"],
    )
    brand_new = discovery.MovieCard(
        title="Fresh Film", booking_status=discovery.NOW_SHOWING
    )

    merged = discovery.merge_cards([bms_only], [district_hit, brand_new])
    assert [c.title for c in merged] == ["Avengers: Doomsday", "Fresh Film"]
    doomsday = merged[0]
    assert doomsday.bms_event_code == "ET00439706"  # kept
    assert doomsday.district_content_id == "176735"  # enriched
    assert doomsday.poster == "https://img/dd.jpg"  # poster adopted
    assert set(doomsday.platforms) == {"bms", "district"}
    assert doomsday.booking_status == discovery.UPCOMING  # upgraded from unknown


def test_reconcile_keeps_default_and_selection():
    default = discovery.MovieCard(
        title="Avengers: Doomsday", booking_status=discovery.UNKNOWN
    )
    found = [
        discovery.MovieCard(title="Other Film", booking_status=discovery.NOW_SHOWING)
    ]
    cards, selected = discovery.reconcile_cards(found, default, "other film")
    assert any(c.key == default.key for c in cards)  # default always available
    assert selected == "other film"  # existing selection preserved

    cards2, selected2 = discovery.reconcile_cards([], default, "gone")
    assert [c.key for c in cards2] == [default.key]
    assert selected2 == default.key
