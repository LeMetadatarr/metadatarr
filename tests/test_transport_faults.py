"""A cached answer takes no rate-limit slot, a shared limit only tightens, and a mapping typo is logged."""
import logging

import pytest
import requests
import requests.adapters

from metadatarr import transport
from metadatarr.client import DiscogsClient
from metadatarr.resolve.mappings import _load_file

DISCOGS = "api.discogs.com"


@pytest.fixture
def slept(monkeypatch):
    """A fresh shared limiter on a still clock; returns the sleeps it asked for."""
    sleeps = []
    limiter = transport.HostRateLimiter(per_host=transport.BUILTIN_RATE_LIMITS,
                                        time_func=lambda: 100.0, sleep_func=sleeps.append)
    monkeypatch.setattr(transport, "_GLOBAL_LIMITER", limiter)

    def send(self, request, **kwargs):
        response = requests.Response()
        response.status_code, response.url, response._content = 200, request.url, b"{}"
        response._content_consumed = True
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    monkeypatch.delenv("DISCOGS_TOKEN", raising=False)
    return sleeps


def test_a_cached_answer_does_not_wait(slept, monkeypatch, tmp_path):
    monkeypatch.setenv("METADATARR_HTTP_CACHE", str(tmp_path))
    session = transport.make_session()
    for _ in range(3):
        session.get("https://musicbrainz.org/ws/2/artist/x")
    assert slept == []


def test_a_shared_limit_is_not_loosened(slept):
    transport.make_session(rate_limits={"musicbrainz.org": 0.1})
    session = transport.make_session(rate_limits={"MusicBrainz.org": 0.2})
    session.get("https://musicbrainz.org/a")
    session.get("https://musicbrainz.org/b")
    assert slept == [pytest.approx(1.0)]


@pytest.mark.parametrize("keyed_first", [True, False])
def test_a_token_keeps_its_allowance_beside_a_client_without_one(slept, keyed_first):
    if keyed_first:
        keyed, anonymous = DiscogsClient(token="t"), DiscogsClient()
    else:
        anonymous, keyed = DiscogsClient(), DiscogsClient(token="t")
    url = f"https://{DISCOGS}/releases/1"
    keyed._session.get(url)
    keyed._session.get(url)
    assert slept == [pytest.approx(1.0)]
    del slept[:]
    transport._GLOBAL_LIMITER._last.clear()
    anonymous._session.get(url)
    anonymous._session.get(url)
    assert slept == [pytest.approx(2.5)]


def test_an_unknown_mapping_section_is_named(tmp_path, caplog):
    path = tmp_path / "mappings.toml"
    path.write_text('[[artsit]]\nname = "x"\n[[artist]]\nmusicbrainz_artist = "m"\n')
    with caplog.at_level(logging.WARNING):
        entries = _load_file(path)
    assert len(entries) == 1
    assert "artsit" in caplog.text and str(path) in caplog.text and "'artist'" not in caplog.text
