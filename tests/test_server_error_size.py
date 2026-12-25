# SPDX-License-Identifier: Apache-2.0
"""A refusal does not send the request back. Offline: no provider is registered."""
from __future__ import annotations

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from metadatarr.resolve import base as resolve_base  # noqa: E402
from metadatarr.server.app import create_app  # noqa: E402
from metadatarr.server.config import ServerConfig  # noqa: E402

MANY = [{}] * 100_000
LONG = "x" * 1_000_000


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(resolve_base, "_REGISTRY", {})
    return TestClient(create_app(ServerConfig()))


@pytest.mark.parametrize("path, body", [
    ("/resolve", {"title": MANY}),
    ("/api/v1/resolve", {"title": MANY, "year": MANY}),
    ("/resolve", {"aka": MANY}),
    ("/candidates", {"title": "a", "content_genres": MANY}),
    ("/enrich", {"external_ids": {"imdb": MANY, "isbn": MANY}}),
    ("/enrich", {"external_ids": {"extra": MANY}}),
    ("/enrich", {"external_ids": {}, "medium": LONG}),
    ("/enrich", {"external_ids": {"extra": {"dvdcompare_url": LONG}}}),
    ("/api/v1/resolve", {"ids": {"tmdb": LONG}}),
    ("/enrich", {"external_ids": {"musicbrainz_artist": LONG}}),
    ("/enrich", {"external_ids": {"isbn_13": LONG}}),
    ("/api/v1/resolve", {LONG: 1}),
    ("/api/v1/identify/video", {"filename": "a.mkv", "hints": {LONG: 1}}),
    ("/api/v1/identify/video", {"filename": "a.mkv", "hints": {"aka": MANY}}),
    ("/api/v1/identify/video", {"filename": "a.mkv", "hints": {"medium": LONG}}),
])
def test_a_refusal_is_short(client, path, body):
    r = client.post(path, json=body)

    assert r.status_code == 422
    assert len(r.content) < 10_000


def test_each_listed_error_has_its_place_message_and_type(client):
    r = client.post("/resolve", json={"title": "a", "aka": [{}] * 50})

    body = r.json()
    assert len(body["detail"]) == 20
    assert body["errors_omitted"] == 30
    assert body["detail"][0] == {"type": "string_type", "loc": ["body", "aka", 0],
                                 "msg": "Input should be a valid string"}


def test_a_list_of_few_errors_omits_none(client):
    r = client.post("/resolve", json={"title": "a", "year": "soon"})

    assert [e["loc"] for e in r.json()["detail"]] == [["body", "year"]]
    assert "errors_omitted" not in r.json()


def test_a_batch_item_names_a_few_errors_and_counts_the_rest(client):
    r = client.post("/api/v1/resolve/batch", json={"items": [{"aka": MANY}] * 2})

    assert r.status_code == 200
    assert len(r.content) < 10_000
    assert r.json()["results"][0]["error"].endswith("; and 99980 more")
