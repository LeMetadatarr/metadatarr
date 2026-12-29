"""The API key stays out of the urllib3 debug log and out of error texts."""
import json
import logging
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
import requests

from metadatarr.catalog.sources import tmdb as catalog_tmdb
from metadatarr.resolve._errors import trap
from metadatarr.resolve.providers import _tmdb_client, tmdb
from metadatarr.resolve.providers._tmdb_client import TMDBClient
from metadatarr.transport import _GLOBAL_LIMITER, CachingRateLimitedAdapter, DiskCache, make_session

KEY = "0123456789abcdef0123456789abcdef"  # dummy v3 keys
TOKEN = "eyJkdW1teSI6MX0.eyJkdW1teSI6Mn0.ZHVtbXk"  # a dummy v4 token
POOL = logging.getLogger("urllib3.connectionpool")


@pytest.fixture
def server():
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers.get("Authorization")))
            if self.path.startswith("/moved"):
                self.send_response(302)
                self.send_header("Location", self.path.replace("/moved", "/3", 1))
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = json.dumps({"results": []}).encode()
            self.send_response(401 if self.path.startswith("/denied") else 200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}", seen
    httpd.shutdown()


@pytest.fixture
def stealth(monkeypatch):
    """A new stealth session of the provider, without curl_cffi."""
    for name in ("curl_cffi", "curl_cffi.const", "curl_cffi.requests"):
        monkeypatch.setitem(sys.modules, name, None)
    monkeypatch.setattr(tmdb, "_session", None)
    return tmdb._http


def test_the_debug_log_holds_no_key(server, caplog):
    url, _ = server
    caplog.set_level(logging.DEBUG)
    make_session().get(f"{url}/3", params={"query": "x", "api_key": KEY})
    assert "api_key=***" in caplog.text and KEY not in caplog.text


@pytest.mark.parametrize("session", [requests.Session, make_session])
def test_a_key_changed_at_run_time_is_masked(server, monkeypatch, caplog, session):
    url, seen = server
    monkeypatch.setattr(_tmdb_client, "BASE", url)
    caplog.set_level(logging.DEBUG)
    client = TMDBClient(KEY, session())
    later = "00112233445566778899aabbccddeeff"
    for key in (KEY, later):
        client.api_key = key
        client.search_movie("x")
        assert f"api_key={key}" in seen[-1][0] and key not in caplog.text
    assert "api_key=***" in caplog.text


def test_a_stealth_session_logs_and_reports_no_key(server, stealth, monkeypatch, caplog):
    url, seen = server
    monkeypatch.setattr(_tmdb_client, "BASE", f"{url}/denied")
    caplog.set_level(logging.DEBUG)
    key = "fedcba9876543210fedcba9876543210"
    errors = []
    with trap("tmdb", "lookup", errors):
        TMDBClient(key, stealth()).search_movie("x")
    assert seen and errors and "api_key=***" in errors[0].message
    assert key not in errors[0].message and key not in caplog.text


def test_the_reply_of_a_stealth_session_holds_no_key(server, stealth):
    url, seen = server
    response = stealth().get(f"{url}/moved", params={"api_key": KEY})
    assert len(seen) == 2
    assert response.url == f"{url}/3?api_key=***"
    assert [r.url for r in response.history] == [f"{url}/moved?api_key=***"]


def test_a_v4_token_goes_only_in_the_header(server, monkeypatch):
    url, seen = server
    monkeypatch.setattr(_tmdb_client, "BASE", url)
    monkeypatch.setattr(catalog_tmdb, "API", url)
    monkeypatch.setenv("TMDB_API_KEY", TOKEN)
    TMDBClient(TOKEN).search_movie("x")
    catalog_tmdb.TMDBSource()._get("/movie/1", 5)
    assert len(seen) == 2
    for path, authorization in seen:
        assert authorization == f"Bearer {TOKEN}"
        assert "api_key" not in path and TOKEN not in path


def test_a_provider_error_holds_no_key():
    errors = []
    with trap("any", "lookup", errors):
        raise requests.HTTPError(f"500 for url: http://h/x?api_key={KEY}&q=1")
    assert errors[0].message == "500 for url: http://h/x?api_key=***&q=1"


def test_the_filter_takes_a_malformed_call_and_the_retry_log(server, monkeypatch, caplog):
    monkeypatch.setattr(_tmdb_client, "BASE", server[0])
    TMDBClient(KEY, requests.Session()).search_movie("x")
    caplog.set_level(logging.DEBUG)
    POOL.filter(logging.LogRecord(POOL.name, logging.DEBUG, "f", 1, "%d", ("x",), None))
    logging.getLogger("urllib3.util.retry").debug("Retry: %s", f"/3?api_key={KEY}")
    POOL.debug('"GET %s"', "/other?api_key=not-ours&page=2")
    assert caplog.messages == ["Retry: /3?api_key=***", '"GET /other?api_key=not-ours&page=2"']


def test_the_cache_keeps_two_tokens_apart_and_ignores_a_signature(server, tmp_path):
    url, seen = server
    session = requests.Session()
    session.mount("http://", CachingRateLimitedAdapter(_GLOBAL_LIMITER, DiskCache(tmp_path, None)))
    for token in ("Bearer one", "Bearer two", "Bearer one"):
        session.get(f"{url}/3", headers={"Authorization": token})
    assert [a for _, a in seen] == ["Bearer one", "Bearer two"]
    # Podcast Index signs each request anew: the entry stays
    for signature in ("aaaa", "bbbb"):
        session.get(f"{url}/4", headers={"Authorization": signature})
    assert len(seen) == 3
