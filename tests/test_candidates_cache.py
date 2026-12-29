"""Candidate lookups use the same process-wide cache as single lookups."""
import json
import sys
from types import SimpleNamespace
from typing import List, Optional
from urllib.parse import parse_qs, urlsplit

import pytest
import requests

from mediavocab.taxonomy import GENRE_ANIME, GENRE_MANGA

from metadatarr.resolve import (
    EntityRole,
    ExternalIds,
    MediaType,
    MetadataProvider,
    ProviderEntity,
    ProviderMatch,
    Signals,
    candidates,
    resolve,
)
from metadatarr.resolve._cache import cache, cached_candidates, cached_lookup
from metadatarr.transport import bypass_cache


@pytest.fixture(autouse=True)
def _clear_cache():
    cache().clear()
    yield
    cache().clear()


def _match(provider: str, confidence: float = 0.8, **ids) -> ProviderMatch:
    return ProviderMatch(
        provider=provider,
        confidence=confidence,
        signals=Signals(title="X", medium=MediaType.MOVIE),
        external_ids=ExternalIds(**ids),
    )


class _OverrideSpy(MetadataProvider):
    """A provider whose candidate override counts every network call."""

    media = {MediaType.MOVIE}

    def __init__(self, name: str, matches: Optional[List[ProviderMatch]] = None,
                 error: Optional[Exception] = None):
        self.name = name
        self._matches = matches or []
        self._error = error
        self.calls = 0

    def is_available(self) -> bool:
        return True

    def lookup(self, signals: Signals) -> Optional[ProviderMatch]:
        return self._matches[0] if self._matches else None

    def lookup_candidates(self, signals: Signals) -> List[ProviderMatch]:
        self.calls += 1
        if self._error is not None:
            raise self._error
        return list(self._matches)


class _DefaultSpy(MetadataProvider):
    """A provider using the default single-lookup candidate wrapper."""

    media = {MediaType.MOVIE}

    def __init__(self, name: str, match: Optional[ProviderMatch]):
        self.name = name
        self._match = match
        self.calls = 0

    def is_available(self) -> bool:
        return True

    def lookup(self, signals: Signals) -> Optional[ProviderMatch]:
        self.calls += 1
        return self._match


def _only(monkeypatch, provider: MetadataProvider) -> None:
    monkeypatch.setattr(
        "metadatarr.resolve.base.active_providers",
        lambda medium=None: [provider],
    )


def _signals() -> Signals:
    return Signals(title="X", medium=MediaType.MOVIE)


def test_override_provider_cached_second_call_no_network(monkeypatch):
    provider = _OverrideSpy("override-cached", [_match("override-cached", tmdb_movie=1)])
    _only(monkeypatch, provider)

    first = candidates(_signals())
    second = candidates(_signals())

    assert len(first) == 1
    assert first == second
    assert provider.calls == 1


def test_default_provider_still_cached(monkeypatch):
    provider = _DefaultSpy("default-cached", _match("default-cached", tmdb_movie=2))
    _only(monkeypatch, provider)

    first = candidates(_signals())
    second = candidates(_signals())

    assert first == second
    assert provider.calls == 1


def test_empty_candidates_cached_as_miss(monkeypatch):
    provider = _OverrideSpy("empty-cached")
    _only(monkeypatch, provider)

    assert candidates(_signals()) == []
    assert candidates(_signals()) == []
    assert provider.calls == 1


def test_exception_not_cached(monkeypatch):
    provider = _OverrideSpy("raising-candidates", error=RuntimeError("upstream broke"))
    _only(monkeypatch, provider)
    sink = []

    assert candidates(_signals(), sink=sink) == []
    assert candidates(_signals(), sink=sink) == []

    assert provider.calls == 2
    assert len(sink) == 2
    assert all(error.stage == "candidates" for error in sink)


def test_clear_resets_candidate_namespace(monkeypatch):
    provider = _OverrideSpy("clear-candidates", [_match("clear-candidates", tmdb_movie=3)])
    _only(monkeypatch, provider)
    signals = _signals()
    lookup_key = (provider.name, signals.model_dump_json())
    candidate_key = ("cand:" + provider.name, signals.model_dump_json())

    cached_lookup(provider, signals)
    candidates(signals)
    assert lookup_key in cache()
    assert candidate_key in cache()

    cache().clear()
    assert lookup_key not in cache()
    assert candidate_key not in cache()

    candidates(signals)
    assert provider.calls == 2


def test_caller_cannot_change_the_cached_list():
    provider = _OverrideSpy("own-list", [_match("own-list", tmdb_movie=4)])

    cached_candidates(provider, _signals()).clear()

    assert len(cached_candidates(provider, _signals())) == 1
    assert provider.calls == 1


def test_bypass_replaces_the_cached_candidates():
    provider = _OverrideSpy("refreshed", [_match("refreshed", tmdb_movie=5)])
    cached_candidates(provider, _signals())
    provider._matches = [_match("refreshed", tmdb_movie=6)]

    with bypass_cache():
        cached_candidates(provider, _signals())

    assert provider.calls == 2
    assert cached_candidates(provider, _signals())[0].external_ids.tmdb_movie == 6
    assert provider.calls == 2


# ---------------------------------------------------------------------------
# Built-in overrides: an upstream outage is reported and asked again, never
# cached as "no match".
# ---------------------------------------------------------------------------

def _down(*args, **kwargs):
    raise requests.ConnectionError("upstream is down")


def _musicbrainz(monkeypatch):
    from metadatarr.resolve.providers import musicbrainz

    monkeypatch.setattr(musicbrainz._SESSION, "get", _down)
    return musicbrainz.MusicBrainzProvider()


def _wikidata(monkeypatch):
    from metadatarr.resolve.providers import wikidata

    monkeypatch.setattr(wikidata._SESSION, "get", _down)
    return wikidata.WikidataProvider()


def _metal_archives(monkeypatch):
    from metadatarr.resolve.providers.metal_archives import MetalArchivesProvider

    provider = MetalArchivesProvider()
    provider._available = True
    provider._client = SimpleNamespace(search_songs=_down)
    return provider


def _pymal_anime(monkeypatch):
    from metadatarr.resolve.providers.pymal_anime import PymalAnimeProvider

    monkeypatch.setitem(sys.modules, "pymal", SimpleNamespace(search_anime=_down))
    return PymalAnimeProvider()


def _pymal_manga(monkeypatch):
    from metadatarr.resolve.providers.pymal_manga import PymalMangaProvider

    monkeypatch.setitem(sys.modules, "pymal", SimpleNamespace(search_manga=_down))
    return PymalMangaProvider()


@pytest.mark.parametrize("build, signals", [
    (_musicbrainz, Signals(title="X", artist="Y", medium=MediaType.MUSIC)),
    (_metal_archives, Signals(title="X", artist="Y", medium=MediaType.MUSIC)),
    (_wikidata, Signals(title="X", medium=MediaType.MOVIE)),
    (_pymal_anime, Signals(title="X", medium=MediaType.MOVIE, content_genres=[GENRE_ANIME])),
    (_pymal_manga, Signals(title="X", medium=MediaType.COMIC, content_genres=[GENRE_MANGA])),
])
def test_outage_of_a_builtin_override_is_not_cached(monkeypatch, build, signals):
    provider = build(monkeypatch)
    _only(monkeypatch, provider)
    sink = []

    assert candidates(signals, sink=sink) == []
    assert candidates(signals, sink=sink) == []

    assert [(e.provider, e.stage, e.error_type) for e in sink] == [
        (provider.name, "candidates", "ConnectionError")] * 2
    assert provider.lookup(signals) is None


# ---------------------------------------------------------------------------
# Titles that differ only in brackets or symbols are different requests.
# ---------------------------------------------------------------------------

class _Reply:
    def __init__(self, data: dict):
        self._data = data

    def raise_for_status(self) -> None:
        pass

    def json(self) -> dict:
        return self._data


@pytest.mark.parametrize("titles", [
    ["About a Girl", "About a Girl (Live)", "About a Girl (Demo)"],
    ["[REC]", "(!)"],
])
def test_musicbrainz_bracketed_titles_are_not_shared(monkeypatch, titles):
    from metadatarr.resolve.providers import musicbrainz

    ids = {f'recording:"{t}" AND artist:"Nirvana"': f"mbid-{n}"
           for n, t in enumerate(titles)}

    def get(url, params=None, **kwargs):
        return _Reply({"recordings": [{"id": ids[params["query"]], "score": 100}]})

    monkeypatch.setattr(musicbrainz._SESSION, "get", get)
    provider = musicbrainz.MusicBrainzProvider()

    found = [cached_candidates(provider, Signals(title=t, artist="Nirvana", medium=MediaType.MUSIC))
             for t in titles]

    assert [m[0].external_ids.musicbrainz_recording for m in found] == list(ids.values())


def test_wikidata_bracketed_titles_are_not_shared(monkeypatch):
    from metadatarr.resolve.providers import wikidata

    qids = {"Kill Bill (Vol. 1)": "Q1", "Kill Bill (Vol. 2)": "Q2"}

    def get(url, params=None, **kwargs):
        if params["action"] == "wbsearchentities":
            title = params["search"]
            return _Reply({"search": [{"id": qids[title], "label": title}]})
        return _Reply({"entities": {params["ids"]: {"claims": {}}}})

    monkeypatch.setattr(wikidata._SESSION, "get", get)
    provider = wikidata.WikidataProvider()

    found = [cached_candidates(provider, Signals(title=t, medium=MediaType.MOVIE)) for t in qids]

    assert [m[0].external_ids.wikidata for m in found] == ["Q1", "Q2"]


def test_single_lookup_keeps_bracketed_titles_apart():
    provider = _DefaultSpy("single-brackets", _match("single-brackets", tmdb_movie=7))

    cached_lookup(provider, Signals(title="Song", medium=MediaType.MOVIE))
    cached_lookup(provider, Signals(title="Song (Live)", medium=MediaType.MOVIE))

    assert provider.calls == 2


def test_resolve_does_not_change_the_cached_entities(monkeypatch):
    def match(name: str, confidence: float, **ids) -> ProviderMatch:
        found = _match(name, confidence)
        found.relations = {EntityRole.ARTIST: [ProviderEntity(
            name="Nirvana", role=EntityRole.ARTIST, attributes={name: "yes"},
            external_ids=ExternalIds(musicbrainz_artist="a1", **ids))]}
        return found

    providers = [
        _OverrideSpy("first", [match("first", 0.9)]),
        _OverrideSpy("second", [match("second", 0.5, discogs_artist=5)]),
    ]
    monkeypatch.setattr("metadatarr.resolve.base.active_providers",
                        lambda medium=None: providers)

    merged = resolve(_signals()).relations[EntityRole.ARTIST]
    cached = candidates(_signals())[0].relations[EntityRole.ARTIST][0]

    assert len(merged) == 1
    assert merged[0].external_ids.discogs_artist == 5
    assert cached.external_ids.discogs_artist is None
    assert cached.attributes == {"first": "yes"}


def test_one_entity_under_two_names_does_not_raise(monkeypatch):
    def match(name: str) -> ProviderMatch:
        found = _match(name)
        found.relations = {EntityRole.ARTIST: [ProviderEntity(
            name=name, role=EntityRole.ARTIST,
            external_ids=ExternalIds(musicbrainz_artist="a1"))]}
        return found

    providers = [_OverrideSpy(n, [match(n)]) for n in ("Nirvana", "Nirvana (US)")]
    monkeypatch.setattr("metadatarr.resolve.base.active_providers",
                        lambda medium=None: providers)

    assert len(resolve(_signals()).relations[EntityRole.ARTIST]) == 1


# ---------------------------------------------------------------------------
# Wikidata reports an error in the body of an HTTP 200 answer.
# ---------------------------------------------------------------------------

LAGGED = {"error": {"code": "maxlag", "info": "Waiting for 10.64.0.170: 6 seconds lagged."}}


def _wikidata_over_http(monkeypatch, tmp_path, answer):
    """The provider with its HTTP disk cache on. ``answer(params)`` gives the
    body of a request or a bad status, or raises."""
    from metadatarr import transport
    from metadatarr.resolve.providers import wikidata

    def send(adapter, request, **kwargs):
        params = {k: v[0] for k, v in parse_qs(urlsplit(request.url).query).items()}
        body = answer(params)
        response = requests.Response()
        response.status_code, response.url = body if isinstance(body, int) else 200, request.url
        response._content = json.dumps(body).encode()
        return response

    monkeypatch.setenv("METADATARR_HTTP_CACHE", str(tmp_path))
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    monkeypatch.setattr(transport.HostRateLimiter, "wait", lambda *args: None)
    monkeypatch.setattr(wikidata, "_SESSION", transport.make_session())
    _only(monkeypatch, wikidata.WikidataProvider())


def _good_answer(params, hits=("Q1",)):
    if params["action"] == "wbsearchentities":
        return {"search": [{"id": qid, "label": "X"} for qid in hits]}
    return {"entities": {params["ids"]: {"claims": {}}}}


def _qids(matches):
    return sorted(m.external_ids.wikidata for m in matches)


def test_wikidata_error_body_is_a_failure_and_not_cached(monkeypatch, tmp_path):
    errors = [LAGGED]
    _wikidata_over_http(monkeypatch, tmp_path,
                        lambda params: errors.pop() if errors else _good_answer(params))
    sink = []

    assert candidates(_signals(), sink=sink) == []
    assert _qids(candidates(_signals(), sink=sink)) == ["Q1"]
    assert [e.provider for e in sink] == ["wikidata"]
    assert "maxlag" in sink[0].message


def test_wikidata_unknown_entity_is_an_answer(monkeypatch, tmp_path):
    def answer(params):
        if params.get("ids") == "Q1":
            return {"error": {"code": "no-such-entity", "info": "Could not find an entity."}}
        return _good_answer(params, hits=("Q1", "Q2"))

    _wikidata_over_http(monkeypatch, tmp_path, answer)
    sink = []

    assert _qids(candidates(_signals(), sink=sink)) == ["Q2"]
    assert sink == []


def test_wikidata_keeps_the_good_hits_when_one_entity_request_fails(monkeypatch, tmp_path, caplog):
    from metadatarr.resolve import _cache

    now, broken = [1000.0], ["Q2"]

    def answer(params):
        if params.get("ids") in broken:
            raise requests.ConnectionError("upstream is down")
        return _good_answer(params, hits=("Q1", "Q2", "Q3"))

    monkeypatch.setattr(_cache, "_now", lambda: now[0])
    _wikidata_over_http(monkeypatch, tmp_path, answer)
    sink = []

    assert _qids(candidates(_signals(), sink=sink)) == ["Q1", "Q3"]
    assert [(e.provider, e.error_type) for e in sink] == [("wikidata", "ConnectionError")]
    assert "wikidata wbgetentities failed: upstream is down" in caplog.text

    broken.clear()
    now[0] += _cache.FAILURE_TTL + 1
    assert _qids(candidates(_signals())) == ["Q1", "Q2", "Q3"]


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="metadatarr#184")
def test_wikidata_entity_404_is_a_failure(monkeypatch, tmp_path):
    from metadatarr.resolve import _cache

    now, missing = [1000.0], ["Q2"]

    def answer(params):
        if params.get("ids") in missing:
            return 404  # an unknown id has status 200
        return _good_answer(params, hits=("Q1", "Q2", "Q3"))

    monkeypatch.setattr(_cache, "_now", lambda: now[0])
    _wikidata_over_http(monkeypatch, tmp_path, answer)
    sink = []

    assert _qids(candidates(_signals(), sink=sink)) == ["Q1", "Q3"]
    assert [(e.provider, e.error_type) for e in sink] == [("wikidata", "WikidataError")]
    assert "404" in sink[0].message

    missing.clear()
    now[0] += _cache.FAILURE_TTL + 1
    assert _qids(candidates(_signals())) == ["Q1", "Q2", "Q3"]


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="metadatarr#184")
@pytest.mark.parametrize("action", ["wbsearchentities", "wbgetentities"])
def test_refresh_in_a_wikidata_outage_keeps_the_disk_cache(monkeypatch, tmp_path, action):
    down = []

    def answer(params):
        if params["action"] in down:
            return 503
        return _good_answer(params, hits=("Q1", "Q2", "Q3"))

    _wikidata_over_http(monkeypatch, tmp_path, answer)
    candidates(_signals())
    down.append(action)
    with bypass_cache():
        candidates(_signals())
    cache().clear()

    assert _qids(candidates(_signals())) == ["Q1", "Q2", "Q3"]


def test_wikidata_body_that_is_no_object_is_a_failure_and_not_cached(monkeypatch, tmp_path):
    bodies = [["not", "an", "object"]]
    _wikidata_over_http(monkeypatch, tmp_path,
                        lambda params: bodies.pop() if bodies else _good_answer(params))
    sink = []

    assert candidates(_signals(), sink=sink) == []
    assert _qids(candidates(_signals(), sink=sink)) == ["Q1"]
    assert [(e.provider, e.error_type) for e in sink] == [("wikidata", "WikidataError")]
