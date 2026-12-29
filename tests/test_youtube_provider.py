"""The YouTube provider over tutubo's search results."""
import threading
import time

import pytest
from mediavocab import MediaType
from mediavocab.models import ExternalIds
from mediavocab.models.signals import Signals
from tutubo.models import VideoPreview

from metadatarr.resolve import base
from metadatarr.resolve._cache import cache
from metadatarr.resolve.base import MetadataProvider, ProviderMatch
from metadatarr.resolve.providers import youtube


def _renderer(title: str) -> VideoPreview:
    return VideoPreview({
        "videoId": "abc123def45",
        "title": {"runs": [{"text": title}]},
        "lengthText": {"simpleText": "1:40:00"},
        "ownerText": {"runs": [{"text": "Mosfilm", "navigationEndpoint": {
            "browseEndpoint": {"browseId": "UC123"}}}]},
    })


def _search(monkeypatch, *results):
    monkeypatch.setattr(youtube, "search_yt", lambda *args, **kwargs: iter(results))


def test_the_first_video_is_matched(monkeypatch):
    _search(monkeypatch, {"channelId": "UCother", "title": "A channel"},
            _renderer("Solaris Full Movie 1972").as_dict)

    match = youtube.YouTubeProvider().lookup(Signals(title="Solaris", medium=MediaType.MOVIE))

    assert match.external_ids.extra == {
        "youtube_video_id": "abc123def45",
        "youtube_channel_id": "UC123",
        "youtube_content_type": "movie",
    }
    assert match.signals.medium == MediaType.MOVIE
    assert match.signals.runtime == 6000
    assert [e.name for e in match.relations["channel"]] == ["Mosfilm"]


@pytest.mark.parametrize("results", [[], [{"query": "a suggestion"}]])
def test_no_video_is_no_match(monkeypatch, results):
    _search(monkeypatch, *results)

    assert youtube.YouTubeProvider().lookup(Signals(title="Solaris")) is None


def test_music_is_left_to_youtube_music(monkeypatch):
    _search(monkeypatch, _renderer("Solaris (Official Music Video)").as_dict)

    assert youtube.YouTubeProvider().lookup(Signals(title="Solaris")) is None


class _Catalogue(MetadataProvider):
    name = "catalogue"

    def __init__(self, signals):
        self.answer = signals

    def lookup(self, signals):
        return ProviderMatch(provider=self.name, confidence=0.4, signals=self.answer,
                             external_ids=ExternalIds(imdb="tt0034583"))


QUERIES = [
    (Signals(title="Casablanca", medium=MediaType.MOVIE),
     Signals(title="Casablanca", medium=MediaType.MOVIE, year=1942, runtime=6120)),
    (Signals(title="Casablanca"),
     Signals(title="Casablanca", medium=MediaType.MOVIE, runtime=6120)),
    (Signals(title="Ozymandias", medium=MediaType.EPISODIC_SERIES),
     Signals(title="Ozymandias", medium=MediaType.EPISODIC_SERIES, runtime=2820)),
    (Signals(title="Money", medium=MediaType.MUSIC),
     Signals(title="Money", medium=MediaType.MUSIC, runtime=382)),
    (Signals(title="Serial", medium=MediaType.PODCAST),
     Signals(title="Serial", medium=MediaType.PODCAST)),
]


@pytest.mark.parametrize("query, answer", QUERIES)
def test_youtube_does_not_change_a_catalogue_answer(monkeypatch, query, answer):
    _search(monkeypatch, _renderer(f"{query.title} Full Movie").as_dict)
    catalogue = _Catalogue(answer)
    results = []
    for providers in ({"catalogue": catalogue},
                      {"youtube": youtube.YouTubeProvider(), "catalogue": catalogue}):
        monkeypatch.setattr(base, "_REGISTRY", providers)
        cache().clear()
        result = base.resolve(query)
        results.append((result.signals, result.external_ids, result.accepted,
                        result.dropped, result.relations))

    assert results[0] == results[1]
    assert results[0][0].runtime == answer.runtime


def test_youtube_alone_still_answers(monkeypatch):
    _search(monkeypatch, _renderer("Solaris Full Movie").as_dict)
    monkeypatch.setattr(base, "_REGISTRY", {"youtube": youtube.YouTubeProvider()})
    cache().clear()

    result = base.resolve(Signals(title="Solaris Full Movie", medium=MediaType.MOVIE))

    assert result.external_ids.extra["youtube_video_id"] == "abc123def45"


def test_a_stalled_youtube_is_dropped_after_its_own_timeout(monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(youtube, "search_yt",
                        lambda *a, **k: release.wait(10) and iter(()) or iter(()))
    assert youtube.YouTubeProvider.timeout == 5.0
    monkeypatch.setattr(youtube.YouTubeProvider, "timeout", 0.2)
    monkeypatch.setattr(base, "_REGISTRY", {
        "youtube": youtube.YouTubeProvider(), "catalogue": _Catalogue(QUERIES[0][1])})
    cache().clear()

    started = time.monotonic()
    result = base.resolve(QUERIES[0][0])
    elapsed = time.monotonic() - started
    release.set()

    assert elapsed < 5
    assert result.signals.title == "Casablanca"
    assert result.provider_errors == []  # the catalogue answered: no wait


@pytest.mark.parametrize("title, medium", [
    ("Funniest Videos 2024", MediaType.GENERIC),
    ("Funniest Videos Compilation Full Movie", MediaType.GENERIC),
    ("Solaris Official Trailer", MediaType.GENERIC),
    ("Akira anime trailer", MediaType.GENERIC),
    ("Solaris Full Movie 1972", MediaType.MOVIE),
])
def test_only_a_stated_kind_makes_a_film(monkeypatch, title, medium):
    _search(monkeypatch, _renderer(title).as_dict)

    match = youtube.YouTubeProvider().lookup(Signals(title=title))

    assert match.signals.medium == medium
