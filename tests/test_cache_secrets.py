"""The API key stays out of the debug log and the files of the HTTP cache."""
import io
import json
import logging

import pytest
import requests

from metadatarr.transport import make_session

KEY = "DUMMYSECRET123"
URL = "https://api.example.org/movie"


@pytest.mark.parametrize("name", ["api_key", "apikey", "access_key", "app_key", "auth_key", "key",
                                  "access_token", "access_token[]", "jwt", "sid", "session_id"])
@pytest.mark.parametrize("value", [KEY, f" {KEY}\n"])
def test_log_and_cache_hold_no_key(monkeypatch, tmp_path, caplog, name, value):
    sent = []

    def send(self, request, **kwargs):
        sent.append(request.url)
        response = requests.Response()
        response.status_code, response.url = 200, request.url
        response.raw = io.BytesIO(b"{}")
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    monkeypatch.setenv("METADATARR_HTTP_CACHE", str(tmp_path))
    old = tmp_path / "old.json"
    old.write_text(json.dumps({"url": f"{URL}?api_key={KEY}", "content_b64": ""}))
    other = tmp_path / "other.json"
    other.write_text("[1]")

    with caplog.at_level(logging.DEBUG):
        session = make_session()
        for _ in range(2):
            assert session.get(URL, params={name: value}).status_code == 200

    assert len(sent) == 1  # the second answer came from the cache
    assert "http_cache HIT" in caplog.text and KEY not in caplog.text
    assert not old.exists() and other.exists()
    assert not [p for p in tmp_path.iterdir() if KEY in p.read_text()]


def test_the_key_of_the_environment_is_stripped(monkeypatch):
    from metadatarr.catalog import _http
    from metadatarr.catalog.sources.tmdb import TMDBSource

    seen = []
    monkeypatch.setenv("TMDB_API_KEY", f" {KEY}\n")
    monkeypatch.setattr(_http, "get_json", lambda url, **kwargs: seen.append(kwargs["params"]))
    TMDBSource()._get("/movie/1", 5.0)
    assert seen == [{"api_key": KEY}]
