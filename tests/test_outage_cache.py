"""A provider outage is not cached as "no match" (issue 120)."""
import pytest
import requests
from mediavocab import Signals
from mediavocab.models import ExternalIds
from unblock_requests import CloudflareSession

from metadatarr.resolve._cache import cache, cached_candidates, cached_enrich
from metadatarr.resolve._errors import trap
from metadatarr.resolve.base import all_providers
from metadatarr.resolve.providers import tvdb, youtube, youtube_music

PROVIDERS = [
    "anilist", "annas_archive", "apple_podcasts", "audiodb", "bandcamp", "bluray_com",
    "discogs", "dvdcompare", "jikan_anime", "jikan_manga", "librivox", "metal_archives",
    "musicbrainz", "openlibrary", "pymal_anime", "pymal_manga", "skyhook", "soundcloud",
    "tmdb", "tvdb", "tvmaze", "youtube", "youtube_music",
]
# these call an optional client library
OPTIONAL = {"bandcamp", "metal_archives", "pymal_anime", "pymal_manga", "soundcloud"}


def down(*args, **kwargs):
    raise requests.ConnectionError("the site is down")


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


@pytest.mark.parametrize("name", PROVIDERS)
def test_an_outage_is_reported_and_not_cached(name):
    provider, errors = _provider(name), []
    with trap(name, "candidates", errors):
        assert cached_candidates(provider, _signals(provider)) == []
    assert errors and errors[0].provider == name
    assert len(cache()) == 0


def test_an_outage_of_an_enrich_is_not_cached():
    errors = []
    with trap("audiodb", "enrich", errors):
        cached_enrich(all_providers()["audiodb"], ExternalIds(musicbrainz_artist="x"))
    assert errors
    assert len(cache()) == 0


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
