# SPDX-License-Identifier: Apache-2.0
"""Bad offline settings, provider failures of /enrich and /candidates, and a server under a root path."""
import logging
import re

import pytest

fastapi = pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from mediavocab.models import ExternalIds  # noqa: E402

from metadatarr.offline.config import DEFAULT_GAP, DEFAULT_MAX_AGE, DEFAULT_MIN_FREE, OfflineConfig  # noqa: E402
from metadatarr.resolve.base import MetadataProvider  # noqa: E402
from metadatarr.server.app import create_app  # noqa: E402
from metadatarr.server.config import ServerConfig, ServerConfigError  # noqa: E402


@pytest.mark.parametrize("name, raw", [
    ("METADATARR_OFFLINE_MAX_AGE", "30d"), ("METADATARR_OFFLINE_GAP", "soon"),
    ("METADATARR_OFFLINE_GAP", "-1"), ("METADATARR_OFFLINE_MIN_FREE", "1GiB")])
def test_a_bad_offline_setting_warns_and_the_default_applies(name, raw, caplog):
    with caplog.at_level(logging.WARNING):
        config = OfflineConfig.from_env({name: raw})
    assert (config.max_age, config.gap, config.min_free) == (DEFAULT_MAX_AGE, DEFAULT_GAP, DEFAULT_MIN_FREE)
    assert name in caplog.text and not config.enabled


def test_good_offline_settings_are_kept(caplog):
    config = OfflineConfig.from_env({"METADATARR_OFFLINE_MAX_AGE": "0", "METADATARR_OFFLINE_GAP": "2.5",
                                     "METADATARR_OFFLINE_MIN_FREE": "7"})
    assert (config.max_age, config.gap, config.min_free) == (0, 2.5, 7)
    assert not caplog.records


class Broken(MetadataProvider):
    name = "broken_provider"

    def is_available(self):
        return True

    def lookup(self, signals):
        raise RuntimeError("down")

    def enrich(self, external_ids):
        raise RuntimeError("down")


@pytest.fixture
def broken(monkeypatch):
    monkeypatch.setattr("metadatarr.resolve.base.active_providers", lambda medium=None: [Broken()])


@pytest.mark.parametrize("path, body, stage", [
    ("/api/v1/enrich", {"external_ids": {"imdb": "tt0000001"}}, "enrich"),
    ("/api/v1/candidates", {"title": "a title nobody has"}, "candidates"),
    ("/api/v1/candidates", {"title": "a title nobody has", "kind": "movie"}, "candidates")])
def test_a_provider_failure_is_named_and_the_answer_is_not_cacheable(broken, path, body, stage):
    response = TestClient(create_app(ServerConfig())).post(path, json=body)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-metadatarr-provider-errors"] == f"broken_provider:{stage}:RuntimeError"


def test_a_complete_answer_names_no_failure_and_stays_cacheable(monkeypatch):
    monkeypatch.setattr("metadatarr.resolve.base.active_providers", lambda medium=None: [])
    response = TestClient(create_app(ServerConfig())).post(
        "/api/v1/enrich", json={"external_ids": ExternalIds(imdb="tt0000001").model_dump()})
    assert "max-age" in response.headers["cache-control"]
    assert "x-metadatarr-provider-errors" not in response.headers


def _addresses(html):
    return re.findall(r'(?:href|src|hx-get|hx-post)="([^"]*)"', html)


@pytest.mark.parametrize("page", ["/", "/ui/providers", "/ui/mappings"])
def test_every_address_of_a_page_is_under_the_root_path(page):
    client = TestClient(create_app(ServerConfig()), root_path="/metadatarr")
    found = _addresses(client.get("/metadatarr" + page).text)
    assert found and all(a.startswith("/metadatarr/") for a in found), found
    for address in found:
        if "/static/" in address:
            assert client.get(address).status_code == 200


def test_without_a_root_path_a_page_keeps_its_addresses():
    found = _addresses(TestClient(create_app(ServerConfig())).get("/").text)
    assert set(found) == {"/static/app.css", "/static/htmx.min.js", "/static/app.js", "/", "/ui/providers",
                          "/ui/mappings", "/healthz", "ui/resolve"}


def test_the_open_paths_need_no_key_under_a_root_path():
    client = TestClient(create_app(ServerConfig(api_keys=["k"])), root_path="/metadatarr")
    assert client.get("/metadatarr/healthz").status_code == 200
    assert client.get("/metadatarr/static/app.css").status_code == 200
    assert client.get("/metadatarr/ui/providers").status_code == 401


def test_the_root_path_setting():
    assert ServerConfig.from_env({"METADATARR_ROOT_PATH": "/metadatarr/"}).root_path == "/metadatarr"
    assert ServerConfig.from_env({"METADATARR_ROOT_PATH": "/"}).root_path == ""
    with pytest.raises(ServerConfigError, match="METADATARR_ROOT_PATH"):
        ServerConfig.from_env({"METADATARR_ROOT_PATH": "metadatarr"})


@pytest.mark.parametrize("value, expected", [("/metadatarr", "/metadatarr"), ("", None)])
def test_serve_gives_the_root_path_to_uvicorn(monkeypatch, value, expected):
    import uvicorn

    from metadatarr.server.app import run

    given = {}
    monkeypatch.setenv("METADATARR_ROOT_PATH", value)
    monkeypatch.setattr(uvicorn, "run", lambda app, **kwargs: given.update(kwargs))
    run()
    assert given.get("root_path") == expected


def test_the_providers_page_does_not_list_the_discogs_token_as_a_gate():
    text = " ".join(TestClient(create_app(ServerConfig())).get("/ui/providers").text.split())
    assert "<code>TVDB_API_KEY</code>. <code>DISCOGS_TOKEN</code> is optional" in text
