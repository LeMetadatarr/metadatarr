"""A provider outage is not cached as "no match" (issue 120): the failed
answer is kept for a short time only, with its failure."""
import sys
from types import SimpleNamespace

import pytest
import requests
from mediavocab import Signals
from mediavocab.models import ExternalIds
from unblock_requests import CloudflareSession

from metadatarr.resolve import _cache
from metadatarr.resolve._cache import cache, cached_candidates, cached_enrich
from metadatarr.resolve._errors import trap
from metadatarr.resolve.base import all_providers
from metadatarr.resolve.providers import tvdb, youtube, youtube_music
from metadatarr.transport import bypass_cache, report_failure

PROVIDERS = [
    "anilist", "annas_archive", "apple_podcasts", "audiodb", "bandcamp", "bluray_com",
    "discogs", "dvdcompare", "jikan_anime", "jikan_manga", "librivox", "openlibrary",
    "skyhook", "soundcloud", "tmdb", "tvdb", "tvmaze", "youtube", "youtube_music",
]
# these let the failure out of the call: nothing is kept, the next call asks
RAISING = ["metal_archives", "musicbrainz", "pymal_anime", "pymal_manga"]
# these call an optional client library
OPTIONAL = {"bandcamp", "metal_archives", "pymal_anime", "pymal_manga", "soundcloud"}
SENT = []  # the calls that reached the site


def down(*args, **kwargs):
    SENT.append(args)
    raise requests.ConnectionError("the site is down")


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock(monkeypatch):
    fake = Clock()
    monkeypatch.setattr(_cache, "_now", fake, raising=False)
    return fake


class DownClient:
    def __getattr__(self, name):
        return down


@pytest.fixture(autouse=True)
def outage(monkeypatch):
    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", down)
    for method in ("request", "get", "post", "head"):
        monkeypatch.setattr(CloudflareSession, method, down)
    monkeypatch.setattr(youtube, "search_yt", down)
    monkeypatch.setattr(youtube_music, "search_yt_music", down)
    monkeypatch.setattr(tvdb, "_token", None)
    monkeypatch.setenv("TMDB_API_KEY", "dummy")
    monkeypatch.setenv("TVDB_API_KEY", "dummy")
    cache().clear()
    yield
    cache().clear()


def _provider(name):
    provider = all_providers()[name]
    if name in OPTIONAL:
        provider = type(provider)()
        provider._client, provider._available = DownClient(), True
    return provider


def _signals(provider):
    medium = sorted(provider.media, key=lambda m: m.value)[0]
    return Signals(title="X", artist="Y", medium=medium,
                   content_genres=sorted(provider.genre_filter or []))


def _ask(provider, name, call=cached_candidates, argument=None):
    answer, errors, before = [], [], len(SENT)
    with trap(name, "candidates", errors):
        answer = call(provider, argument or _signals(provider))
    return answer, errors, len(SENT) - before


@pytest.mark.parametrize("name", PROVIDERS)
def test_a_failed_answer_is_kept_for_a_short_time_only(name, clock):
    provider = _provider(name)
    answer, errors, sent = _ask(provider, name)
    assert answer == [] and sent
    assert errors and errors[0].provider == name
    clock.now += 59
    answer, errors, sent = _ask(provider, name)
    assert answer == [] and not sent
    assert errors and errors[0].provider == name
    clock.now += 2
    assert _ask(provider, name)[2]


@pytest.mark.parametrize("name", RAISING)
def test_a_raising_provider_is_asked_again(name, clock, monkeypatch):
    # the pymal providers call the module, not their client
    monkeypatch.setitem(sys.modules, "pymal", SimpleNamespace(search_anime=down, search_manga=down))
    provider = _provider(name)
    for _ in range(2):
        answer, errors, sent = _ask(provider, name)
        assert answer == [] and errors and sent


def test_other_signals_ask_and_refresh_asks_again(clock):
    provider = all_providers()["jikan_anime"]
    assert _ask(provider, "jikan_anime")[2]
    other = _signals(provider).model_copy(update={"title": "Z"})
    assert _ask(provider, "jikan_anime", argument=other)[2]
    with bypass_cache():
        assert _ask(provider, "jikan_anime")[2]


def test_a_good_answer_after_an_outage_is_cached(clock, monkeypatch):
    provider = all_providers()["jikan_anime"]
    _ask(provider, "jikan_anime")

    def up(adapter, request, **kwargs):
        SENT.append(request)
        response = requests.Response()
        response.status_code, response.url = 200, request.url
        response._content = b'{"data": [{"mal_id": 1, "title": "X"}]}'
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", up)
    clock.now += 61
    answer, errors, sent = _ask(provider, "jikan_anime")
    assert [m.signals.title for m in answer] == ["X"] and sent and not errors
    clock.now += 3600
    answer, errors, sent = _ask(provider, "jikan_anime")
    assert answer and not sent and not errors


def test_a_failed_enrich_is_kept_for_a_short_time_only(clock):
    provider, ids = all_providers()["audiodb"], ExternalIds(musicbrainz_artist="x")
    assert _ask(provider, "audiodb", cached_enrich, ids)[2]
    _, errors, sent = _ask(provider, "audiodb", cached_enrich, ids)
    assert errors and not sent
    clock.now += 61
    assert _ask(provider, "audiodb", cached_enrich, ids)[2]


def test_a_404_is_an_answer(monkeypatch):
    def missing(adapter, request, **kwargs):
        response = requests.Response()
        response.status_code, response.url, response._content = 404, request.url, b"{}"
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", missing)
    provider, errors = all_providers()["librivox"], []
    with trap("librivox", "candidates", errors):
        assert cached_candidates(provider, _signals(provider)) == []
    assert not errors
    assert len(cache()) == 1


@pytest.mark.parametrize("error", ["py_bandcamp_now", "with_status"])
def test_a_404_of_py_bandcamp_is_an_answer(error):
    class NotFound(ValueError):
        status = 404

    missing = (NotFound("no such album") if error == "with_status"
               else ValueError("HTTP 404 fetching https://x.bandcamp.com/track/y"))
    errors = []
    with trap("bandcamp", "enrich", errors):
        report_failure(missing)
        report_failure(ValueError("HTTP 503 fetching https://x.bandcamp.com/track/y"))
    assert [e.message[:8] for e in errors] == ["HTTP 503"]


def test_a_kept_failure_holds_no_exception(clock):
    provider = all_providers()["jikan_anime"]
    _, first, _ = _ask(provider, "jikan_anime")
    _, again, sent = _ask(provider, "jikan_anime")
    assert again == first and not sent
    kept = [e for e in cache()._data.values() if isinstance(e, _cache._Failed)]
    assert kept and not [f for e in kept for f in e.failures if isinstance(f, BaseException)]
