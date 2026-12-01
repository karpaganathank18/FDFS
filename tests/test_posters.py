"""Offline tests for poster resolution (no real network)."""

from seatfinder import posters


def test_placeholder_is_a_data_uri_with_initials():
    uri = posters.placeholder_data_uri("Avengers: Doomsday")
    assert uri.startswith("data:image/svg+xml;base64,")
    assert posters._initials("Avengers: Doomsday") == "AD"
    assert posters._initials("Inception") == "IN"
    assert posters._initials("") == "?"


def test_provider_url_wins_over_everything():
    url, source = posters.resolve_poster(
        "Any", provider_url="https://cdn.example/p.jpg", api_key="key"
    )
    assert url == "https://cdn.example/p.jpg"
    assert source == posters.SOURCE_PROVIDER


def test_tmdb_used_when_key_present_and_no_provider_url():
    def fake_lookup(title, year, key):
        assert key == "secret"
        return "https://image.tmdb.org/t/p/w500/abc.jpg"

    url, source = posters.resolve_poster(
        "Dune", year="2021", api_key="secret", tmdb_lookup=fake_lookup
    )
    assert source == posters.SOURCE_TMDB
    assert url.endswith("/abc.jpg")


def test_placeholder_when_no_key_and_no_provider():
    url, source = posters.resolve_poster("Mystery Film", api_key=None)
    assert source == posters.SOURCE_PLACEHOLDER
    assert url.startswith("data:image/svg+xml;base64,")


def test_tmdb_search_builds_request(monkeypatch):
    captured = {}

    def fake_get(url, timeout=8.0):
        captured["url"] = url
        return {"results": [{"title": "Interstellar", "poster_path": "/x.jpg"}]}

    monkeypatch.setattr(posters, "_http_get_json", fake_get)
    results = posters._tmdb_search("Interstellar", "2014", "KEY")
    assert results and results[0]["poster_path"] == "/x.jpg"
    assert "query=Interstellar" in captured["url"]
    assert "primary_release_year=2014" in captured["url"]
    assert "api_key=KEY" in captured["url"]


def test_tmdb_search_swallows_errors(monkeypatch):
    def boom(url, timeout=8.0):
        raise OSError("network down")

    monkeypatch.setattr(posters, "_http_get_json", boom)
    assert posters._tmdb_search("X", None, "KEY") == []


def test_best_match_prefers_exact_title_and_year():
    results = [
        {"title": "Dune", "release_date": "1984-12-14", "poster_path": "/old.jpg"},
        {"title": "Dune", "release_date": "2021-10-22", "poster_path": "/new.jpg"},
        {
            "title": "Dune: Part Two",
            "release_date": "2024-03-01",
            "poster_path": "/two.jpg",
        },
    ]
    best = posters._best_match(results, "Dune", "2021")
    assert best["poster_path"] == "/new.jpg"


def test_best_match_skips_results_without_poster():
    results = [
        {"title": "No Art", "poster_path": None},
        {"title": "Has Art", "poster_path": "/a.jpg"},
    ]
    assert posters._best_match(results, "Whatever", None)["poster_path"] == "/a.jpg"
    assert posters._best_match([{"title": "x", "poster_path": None}], "x", None) is None


def test_tmdb_poster_url_builds_full_url_and_caches(monkeypatch):
    posters.tmdb_poster_url.cache_clear()
    calls = {"n": 0}

    def fake_search(title, year, api_key):
        calls["n"] += 1
        return [{"title": title, "release_date": "2014-11-07", "poster_path": "/i.jpg"}]

    monkeypatch.setattr(posters, "_tmdb_search", fake_search)
    first = posters.tmdb_poster_url("Interstellar", "2014", "KEY")
    second = posters.tmdb_poster_url("Interstellar", "2014", "KEY")
    assert first == "https://image.tmdb.org/t/p/w500/i.jpg"
    assert second == first
    assert calls["n"] == 1  # cached: the second call did not re-search
    posters.tmdb_poster_url.cache_clear()


def test_tmdb_poster_url_none_when_no_results(monkeypatch):
    posters.tmdb_poster_url.cache_clear()
    monkeypatch.setattr(posters, "_tmdb_search", lambda *a, **k: [])
    assert posters.tmdb_poster_url("Nothing", None, "KEY") is None
    posters.tmdb_poster_url.cache_clear()
