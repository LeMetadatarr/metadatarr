"""An accepted catalogue match does not wait for a provider with weak evidence."""
import threading
import time

import pytest
from mediavocab import MediaType, Signals

from metadatarr.resolve import base
from metadatarr.resolve._cache import cache


class Fake(base.MetadataProvider):
    media = {MediaType.MOVIE}

    def __init__(self, name, weak=False, matches=True, delay=None, timeout=None):
        self.name, self.weak_evidence, self.timeout = name, weak, timeout
        self.matches_it, self.delay = matches, delay
        self.release = threading.Event()

    def lookup(self, signals):
        if self.delay:
            self.release.wait(self.delay)
        if self.matches_it:
            return base.ProviderMatch(provider=self.name, confidence=0.5, signals=signals)


@pytest.fixture
def providers(monkeypatch):
    cache().clear()
    made = []

    def use(*fakes):
        made.extend(fakes)
        monkeypatch.setattr(base, "active_providers", lambda **kw: list(fakes))

    yield use
    for fake in made:
        fake.release.set()
    cache().clear()


def _signals(title):
    # one title for each test: a thread of an earlier test still fills the cache
    return Signals(title=title, medium=MediaType.MOVIE)


def _resolve(title):
    start = time.monotonic()
    result = base.resolve(_signals(title))
    return result, time.monotonic() - start


# "youtube" is the registered provider with weak evidence
def test_a_catalogue_answer_does_not_wait_for_a_stalled_weak_provider(providers):
    providers(Fake("youtube", weak=True, delay=30, timeout=5), Fake("tmdb"))
    result, seconds = _resolve("weak wait 1")
    assert [m.provider for m in result.accepted] == ["tmdb"]
    assert result.provider_errors == [] and seconds < 2


def test_without_a_catalogue_answer_the_weak_provider_is_waited_for(providers):
    providers(Fake("youtube", weak=True, delay=0.3), Fake("tmdb", matches=False))
    result, seconds = _resolve("weak wait 2")
    assert [m.provider for m in result.accepted] == ["youtube"] and seconds >= 0.3


def test_without_a_catalogue_answer_a_stalled_weak_provider_is_listed(providers):
    providers(Fake("youtube", weak=True, delay=30, timeout=0.3), Fake("tmdb", matches=False))
    result, _ = _resolve("weak wait 3")
    assert [e.provider for e in result.provider_errors] == ["youtube"]


def test_candidates_still_waits_for_the_weak_provider(providers):
    providers(Fake("youtube", weak=True, delay=0.3), Fake("tmdb"))
    assert {m.provider for m in base.candidates(_signals("weak wait 4"))} == {"tmdb", "youtube"}


def test_a_slow_catalogue_is_still_waited_for(providers):
    providers(Fake("youtube", weak=True), Fake("tmdb", delay=0.3))
    result, _ = _resolve("weak wait 5")
    assert [m.provider for m in result.accepted] == ["tmdb"]


def test_a_weak_provider_that_timed_out_before_the_answer_is_listed(providers):
    providers(Fake("youtube", weak=True, delay=30, timeout=0.2), Fake("tmdb", delay=0.6))
    result, _ = _resolve("weak wait 6")
    assert [m.provider for m in result.accepted] == ["tmdb"]
    assert [(e.provider, e.error_type) for e in result.provider_errors] == [("youtube", "TimeoutError")]


def test_a_skipped_weak_provider_is_logged_once(providers, caplog):
    providers(Fake("youtube", weak=True, delay=30, timeout=5), Fake("tmdb"))
    caplog.set_level("INFO", logger="metadatarr.resolve")
    _resolve("weak wait 7")
    assert [r.getMessage() for r in caplog.records if "youtube" in r.getMessage()] == [
        "provider youtube not waited for: a catalogue answer is accepted"]
