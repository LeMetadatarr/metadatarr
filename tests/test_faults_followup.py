# SPDX-License-Identifier: Apache-2.0
"""The provider-errors header, the key check, the root path, ignored rate limits and the WebUI error card."""
import logging

import pytest

fastapi = pytest.importorskip("fastapi")
import requests  # noqa: E402
import requests.adapters  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from starlette.datastructures import URL  # noqa: E402
from starlette.requests import HTTPConnection  # noqa: E402

from metadatarr import transport  # noqa: E402
from metadatarr.catalog import _http  # noqa: E402
from metadatarr.resolve.base import MetadataProvider  # noqa: E402
from metadatarr.server.app import create_app  # noqa: E402
from metadatarr.server.config import ServerConfig, ServerConfigError  # noqa: E402
from metadatarr.transport import report_failure  # noqa: E402


class Failing(MetadataProvider):
    """Reports ``times`` failed requests in one lookup."""

    def __init__(self, name, times=1):
        self.name, self.times = name, times

    def is_available(self):
        return True

    def lookup(self, signals):
        for _ in range(self.times):
            report_failure(RuntimeError("down"))


def header(monkeypatch, *providers):
    monkeypatch.setattr("metadatarr.resolve.base.active_providers", lambda medium=None: list(providers))
    response = TestClient(create_app(ServerConfig())).post("/api/v1/candidates", json={"title": "no such title"})
    assert response.status_code == 200
    return response.headers["x-metadatarr-provider-errors"]


def test_each_failure_is_named_once(monkeypatch):
    assert header(monkeypatch, Failing("a", times=5)) == "a:candidates:RuntimeError"


def test_a_name_that_a_header_cannot_carry_is_encoded(monkeypatch):
    assert header(monkeypatch, Failing("Ω,1")) == "%CE%A9%2C1:candidates:RuntimeError"


def test_control_characters_do_not_reach_the_header(monkeypatch):
    assert header(monkeypatch, Failing("a\r\nb\t\x00")) == "ab:candidates:RuntimeError"


@pytest.mark.parametrize("name, encoded", [("Échec", "%C3%89chec"), ("Σφάλμα", "%CE%A3%CF%86%CE%AC%CE%BB%CE%BC%CE%B1")])
def test_an_exception_class_outside_ascii_does_not_break_the_answer(monkeypatch, name, encoded):
    class Raising(Failing):
        def lookup(self, signals):
            raise type(name, (RuntimeError,), {})("down")

    assert header(monkeypatch, Raising(f"raises_{len(name)}")) == f"raises_{len(name)}:lookup:{encoded}"


def test_a_long_list_is_cut_and_counted(monkeypatch):
    value = header(monkeypatch, *[Failing(f"provider_{n:03}") for n in range(200)])
    named, rest = value.rsplit(", +", 1)
    assert len(named) <= 2000
    assert len(named.split(", ")) + int(rest.removesuffix(" more")) == 200


def test_a_forged_host_header_does_not_open_a_keyed_route(monkeypatch):
    # releases of Starlette before 1.0.1 build request.url from the Host header as it comes
    monkeypatch.setattr(HTTPConnection, "url", property(
        lambda self: URL(f"http://{self.headers.get('host')}{self.scope['path']}")))
    client = TestClient(create_app(ServerConfig(api_keys=["k"])))
    assert client.get("/api/v1/providers", headers={"Host": "x/healthz?"}).status_code == 401


def test_a_root_path_outside_ascii_stops_the_start():
    with pytest.raises(ServerConfigError, match="METADATARR_ROOT_PATH.*ASCII"):
        ServerConfig.from_env({"METADATARR_ROOT_PATH": "/média"})


def test_an_ignored_rate_limit_is_named(monkeypatch, caplog):
    monkeypatch.setattr(transport, "_GLOBAL_LIMITER",
                        transport.HostRateLimiter(per_host=transport.BUILTIN_RATE_LIMITS))
    with caplog.at_level(logging.WARNING):
        transport.make_session(rate_limits={"musicbrainz.org": 1.0, "example.org": 3.0})
        assert not caplog.records
        transport.make_session(rate_limits={"musicbrainz.org": 0.1})
    assert len(caplog.records) == 1
    assert "musicbrainz.org" in caplog.text and "allowances=" in caplog.text


def test_the_catalogue_keeps_the_token_allowance_of_discogs(monkeypatch):
    slept = []
    limiter = transport.HostRateLimiter(per_host={"api.discogs.com": 2.5},  # a client without a token
                                        time_func=lambda: 100.0, sleep_func=slept.append)
    monkeypatch.setattr(transport, "_GLOBAL_LIMITER", limiter)
    monkeypatch.setattr(_http, "_SESSION", None)
    monkeypatch.setattr(_http, "_DISCOGS_TOKEN_SESSION", None, raising=False)

    def send(self, request, **kwargs):
        response = requests.Response()
        response.status_code, response.url, response._content = 200, request.url, b"{}"
        response._content_consumed = True
        return response

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", send)
    monkeypatch.delenv("METADATARR_HTTP_CACHE", raising=False)
    url = "https://api.discogs.com/releases/1"
    for _ in range(2):
        _http.get_json(url, timeout=5, headers={"Authorization": "Discogs token=t"})
    assert slept == [pytest.approx(1.0)]
    del slept[:]
    limiter._last.clear()
    for _ in range(2):
        _http.get_json(url, timeout=5)
    assert slept == [pytest.approx(2.5)]


def test_the_web_page_counts_the_provider_errors(monkeypatch):
    monkeypatch.setattr("metadatarr.resolve.base.active_providers",
                        lambda medium=None: [Failing("broken_provider")])
    page = TestClient(create_app(ServerConfig())).post("/ui/resolve", data={"title": "no such title"}).text
    assert "broken_provider" in page
