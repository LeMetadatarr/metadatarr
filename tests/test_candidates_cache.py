"""Candidate lookups use the same process-wide cache as single lookups."""
from typing import List, Optional

import pytest

from mediavocab.models.signals import signal_hash

from metadatarr.resolve import (
    ExternalIds,
    MediaType,
    MetadataProvider,
    ProviderMatch,
    Signals,
    candidates,
)
from metadatarr.resolve._cache import cache, cached_lookup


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


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="LeMetadatarr/metadatarr#119")
def test_override_provider_cached_second_call_no_network(monkeypatch):
    provider = _OverrideSpy("override-cached", [_match("override-cached", tmdb_movie=1)])
    _only(monkeypatch, provider)

    first = candidates(_signals())
    second = candidates(_signals())

    assert first == second
    assert provider.calls == 1


def test_default_provider_still_cached(monkeypatch):
    provider = _DefaultSpy("default-cached", _match("default-cached", tmdb_movie=2))
    _only(monkeypatch, provider)

    first = candidates(_signals())
    second = candidates(_signals())

    assert first == second
    assert provider.calls == 1


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="LeMetadatarr/metadatarr#119")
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


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="LeMetadatarr/metadatarr#119")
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
