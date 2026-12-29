"""The API key stays out of the debug log and the files of the HTTP cache."""
import io
import json
import logging
import pathlib

import pytest
import requests

from metadatarr.transport import DiskCache, _purge_secrets, make_session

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


def _old_entry(directory, name="old.json"):
    path = directory / name
    path.write_text(json.dumps({"url": f"{URL}?api_key={KEY}", "content_b64": ""}))
    return path


def test_the_purge_waits_for_the_first_use_and_runs_once(monkeypatch, tmp_path):
    old = _old_entry(tmp_path)
    cache = DiskCache(tmp_path, None)
    assert old.exists()
    cache.get("GET", URL, None)
    assert not old.exists() and (tmp_path / ".secrets-purged").exists()
    _purge_secrets.cache_clear()  # as in a new process
    later = _old_entry(tmp_path, "later.json")
    DiskCache(tmp_path, None).get("GET", URL, None)
    assert later.exists()


@pytest.mark.parametrize("error", [PermissionError, KeyboardInterrupt])
def test_a_purge_that_does_not_finish_runs_again(monkeypatch, tmp_path, error):
    old = _old_entry(tmp_path)

    def fail(self, *args, **kwargs):
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(pathlib.Path, "unlink", fail)
        try:
            DiskCache(tmp_path, None).get("GET", URL, None)
        except KeyboardInterrupt:
            pass
    assert old.exists() and not (tmp_path / ".secrets-purged").exists()
    _purge_secrets.cache_clear()
    DiskCache(tmp_path, None).get("GET", URL, None)
    assert not old.exists() and (tmp_path / ".secrets-purged").exists()


def test_a_read_only_directory_does_not_fail(tmp_path):
    _old_entry(tmp_path)
    tmp_path.chmod(0o500)
    try:
        assert DiskCache(tmp_path, None).get("GET", URL, None) is None
    finally:
        tmp_path.chmod(0o700)


@pytest.mark.parametrize("cached", [True, False])
def test_the_text_of_an_error_holds_no_key(monkeypatch, tmp_path, cached):
    def send(self, request, **kwargs):
        if "down" in request.url:
            raise requests.ConnectionError(f"Max retries exceeded with url: {request.url}", request=request)
        response = requests.Response()
        response.status_code, response.url, response.reason = 401, request.url, "Unauthorized"
        response.raw = io.BytesIO(b"{}")
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    if cached:
        monkeypatch.setenv("METADATARR_HTTP_CACHE", str(tmp_path))
    else:
        monkeypatch.delenv("METADATARR_HTTP_CACHE", raising=False)
    session = make_session()
    with pytest.raises(requests.ConnectionError) as down:
        session.get(f"{URL}/down", params={"api_key": KEY})
    with pytest.raises(requests.HTTPError) as refused:
        session.get(URL, params={"api_key": KEY}).raise_for_status()
    for caught in (down, refused):
        assert "api_key=***" in str(caught.value) and KEY not in str(caught.value)


@pytest.mark.parametrize("tail", [b'"content_b6', b'"x": "\xc3'], ids=["cut", "cut inside a character"])
def test_a_cut_entry_is_deleted(tmp_path, tail):
    cut = tmp_path / f"{'a' * 40}.json"
    cut.write_bytes(f'{{"url": "{URL}?api_key={KEY}", '.encode() + tail)
    other = tmp_path / "notes.json"
    other.write_text("{")
    DiskCache(tmp_path, None).get("GET", URL, None)
    assert not cut.exists() and other.exists()
    assert (tmp_path / ".secrets-purged").exists()
