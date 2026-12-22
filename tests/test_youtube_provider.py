"""The YouTube provider over tutubo's search results."""
import pytest
from mediavocab import MediaType
from mediavocab.models.signals import Signals
from tutubo.models import VideoPreview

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
