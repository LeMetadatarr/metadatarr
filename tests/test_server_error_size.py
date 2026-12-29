# SPDX-License-Identifier: Apache-2.0
"""A refusal does not send the request back. Offline: no provider is registered."""
from __future__ import annotations

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402
from mediavocab import MediaType  # noqa: E402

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
    r = client.post("/resolve", json={"title": "a", **{f"k{i}": 1 for i in range(50)}})

    body = r.json()
    assert len(body["detail"]) == 20
    assert body["errors_omitted"] == 30
    assert body["detail"][0] == {"type": "extra_forbidden", "loc": ["body", "k0"],
                                 "msg": "Extra inputs are not permitted"}


def test_a_list_of_few_errors_omits_none(client):
    r = client.post("/resolve", json={"title": "a", "year": "soon"})

    assert [e["loc"] for e in r.json()["detail"]] == [["body", "year"]]
    assert "errors_omitted" not in r.json()


def test_a_batch_item_names_a_few_errors_and_counts_the_rest(client):
    item = {f"k{i}": 1 for i in range(1000)}

    r = client.post("/api/v1/resolve/batch", json={"items": [item] * 2})

    assert r.status_code == 200
    assert len(r.content) < 10_000
    assert r.json()["results"][0]["error"].endswith("; and 980 more")


@pytest.mark.parametrize("path, body, loc", [
    ("/resolve", {"aka": MANY}, ["body", "aka", 0]),
    ("/api/v1/resolve", {"content_genres": MANY}, ["body", "content_genres", 0]),
    ("/candidates", {"accessibility": MANY}, ["body", "accessibility", 0]),
    ("/api/v1/resolve/batch", {"items": [1] * 100_000}, ["body", "items", 0]),
])
def test_a_list_stops_at_its_first_wrong_element(client, path, body, loc):
    answer = client.post(path, json=body).json()

    assert [e["loc"] for e in answer["detail"]] == [loc]
    assert "errors_omitted" not in answer


def test_a_list_in_a_batch_item_stops_at_its_first_wrong_element(client):
    r = client.post("/api/v1/resolve/batch", json={"items": [{"aka": MANY}]})

    assert r.json()["results"][0]["error"] == "aka.0: Input should be a valid string"


def test_a_list_in_a_video_hint_stops_at_its_first_wrong_element(client):
    r = client.post("/api/v1/identify/video",
                    json={"filename": "a.mkv", "hints": {"aka": MANY}})

    assert (r.status_code, r.json()["detail"]) == (422, "aka.0: Input should be a valid string")


@pytest.mark.parametrize("extra", [{}, {"title": "a"}], ids=["no title", "title"])
def test_a_long_id_scheme_is_cut_in_the_answer(client, extra):
    r = client.post("/api/v1/resolve", json={"ids": {LONG: "1"}, **extra})

    assert r.status_code == (200 if extra else 501)
    assert len(r.content) < 10_000


@pytest.mark.parametrize("path, body, message", [
    ("/resolve", {"medium": "film"}, lambda a: a["detail"][0]["msg"]),
    ("/api/v1/resolve/batch", {"items": [{"medium": "film"}]}, lambda a: a["results"][0]["error"]),
    ("/api/v1/identify/video", {"filename": "a.mkv", "hints": {"medium": "film"}},
     lambda a: a["detail"]),
])
def test_a_wrong_medium_names_every_valid_one(client, path, body, message):
    text = message(client.post(path, json=body).json())

    assert [m.value for m in MediaType if f"'{m.value}'" not in text] == []


def test_the_schema_of_a_422_is_the_answer(client):
    schemas = client.get("/openapi.json").json()["components"]["schemas"]

    assert sorted(schemas["ValidationError"]["properties"]) == ["loc", "msg", "type"]
    assert schemas["HTTPValidationError"]["properties"]["errors_omitted"]["type"] == "integer"


UNKNOWN_KEYS = {f"k{i}": 1 for i in range(5_000)}


@pytest.mark.parametrize("path, body, loc", [
    ("/resolve", UNKNOWN_KEYS, ["body", "k0"]),
    ("/candidates", UNKNOWN_KEYS, ["body", "k0"]),
    ("/api/v1/resolve", UNKNOWN_KEYS, ["body", "k0"]),
    ("/api/v1/resolve/batch", {"items": [{}], **UNKNOWN_KEYS}, ["body", "k0"]),
    ("/api/v1/identify/video", {"filename": "a.mkv", **UNKNOWN_KEYS}, ["body", "k0"]),
    ("/enrich", UNKNOWN_KEYS, ["body", "k0"]),
    ("/enrich", {"external_ids": UNKNOWN_KEYS}, ["body", "external_ids", "k0"]),
])
def test_a_mapping_of_very_many_unknown_keys_stops_at_the_first(client, path, body, loc):
    answer = client.post(path, json=body).json()

    assert [e["loc"] for e in answer["detail"]] == [loc]
    assert "errors_omitted" not in answer


def test_a_batch_item_of_very_many_unknown_keys_names_the_first(client):
    r = client.post("/api/v1/resolve/batch", json={"items": [UNKNOWN_KEYS]})

    assert r.json()["results"][0]["error"] == "k0: Extra inputs are not permitted"


def test_more_ids_than_the_limit_are_one_error(client):
    r = client.post("/api/v1/resolve", json={"ids": {f"k{i}": {} for i in range(5_000)}})

    assert [(e["type"], e["loc"]) for e in r.json()["detail"]] == [("too_long", ["body", "ids"])]
    assert "not 5000" in r.json()["detail"][0]["msg"]
    assert "errors_omitted" not in r.json()


@pytest.mark.parametrize("apply_maps", [True, False])
def test_a_large_extra_is_valid(client, apply_maps):
    extra = {f"k{i}": "v" for i in range(5_000)}

    r = client.post("/enrich", json={"external_ids": {"extra": extra}, "apply_maps": apply_maps})

    assert r.status_code == 200
    assert r.json()["extra"] == extra
