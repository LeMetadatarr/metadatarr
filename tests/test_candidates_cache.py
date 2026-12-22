"""Candidate lookups use the same process-wide cache as single lookups."""
import sys
from types import SimpleNamespace
from typing import List, Optional

import pytest
import requests

from mediavocab.models.signals import signal_hash
from mediavocab.taxonomy import GENRE_ANIME, GENRE_MANGA

from metadatarr.resolve import (
    ExternalIds,
    MediaType,
    MetadataProvider,
    ProviderMatch,
    Signals,
    candidates,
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
    lookup_key = (provider.name, signal_hash(signals))
    candidate_key = ("cand:" + provider.name, signal_hash(signals))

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
