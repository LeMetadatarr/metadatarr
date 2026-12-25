"""A value that is no id is refused from a person and identifies nobody.

The tests hold with a mediavocab that raises for a value of the wrong type and
with one that keeps such a value in ``extra``.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from mediavocab.models import ExternalIds

from metadatarr.catalog.ids import person_ids
from metadatarr.resolve.base import flat_ids
from metadatarr.resolve.entities import EntityRecord, EntityRole, EntitySidecar, allocate_entity_id
from metadatarr.resolve.mappings import _probe
from metadatarr.resolve.sidecar import build_index
from metadatarr.server import routes
from metadatarr.server.app import create_app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(routes, "run_enrich", lambda ids, **_: ids)
    return TestClient(create_app())


@pytest.mark.parametrize("field, value", [
    ("tvdb", '"abc"'), ("tvdb", '""'), ("tvdb", "NaN"), ("tvdb", '{"a": 1}'), ("tvdb", '["x"]'),
    ("imdb", "111161"),
])
def test_enrich_refuses_a_wrong_id_and_names_the_field(client, field, value):
    response = client.post("/api/v1/enrich", headers={"content-type": "application/json"},
                           content='{"external_ids": {"%s": %s, "wikidata": "Q1"}}' % (field, value))
    assert response.status_code == 422
    assert [error["loc"] for error in response.json()["detail"]] == [["body", "external_ids", field]]


@pytest.mark.parametrize("ids", [
    {"tvdb": "5"}, {"extra": {"bandcamp_band_id": "123"}}, {"extra": {"tvdb": "abc"}},
])
def test_enrich_takes_a_good_id_and_what_extra_holds(client, ids):
    assert client.post("/api/v1/enrich", json={"external_ids": ids}).status_code == 200


@pytest.mark.parametrize("key, value", [
    ("tmdb_person", "N/A"), ("imdb_person", "unknown"), ("tmdb_person", "nm1"),
])
def test_a_value_that_is_no_id_identifies_no_person(key, value):
    ids = ExternalIds(extra={key: value})
    ann, bob = (allocate_entity_id(EntityRole.ACTOR, name=n, external_ids=ids) for n in ("Ann", "Bob"))
    assert ann == allocate_entity_id(EntityRole.ACTOR, name="Ann")
    assert ann != bob


def test_a_placeholder_in_a_text_field_identifies_no_person():
    ids = ExternalIds(imdb_person="N/A")
    assert (allocate_entity_id(EntityRole.ACTOR, name="Ann", external_ids=ids)
            != allocate_entity_id(EntityRole.ACTOR, name="Bob", external_ids=ids))
    assert person_ids(ids) == {}


def test_a_good_id_in_extra_still_identifies():
    ids = ExternalIds(extra={"tmdb_person": "5"})
    assert (allocate_entity_id(EntityRole.ACTOR, name="Ann", external_ids=ids)
            == allocate_entity_id(EntityRole.ACTOR, name="B", external_ids=ExternalIds(tmdb_person=5)))


def test_the_typed_field_wins_over_extra():
    ids = ExternalIds(tvdb=5, extra={"tvdb": "abc", "bandcamp_band_id": "123"})
    assert _probe(ids) == {"tvdb": "5", "bandcamp_band_id": "123"}
    assert flat_ids(ids) == {"tvdb": "5", "bandcamp_band_id": "123"}


def test_the_sidecar_index_holds_no_value_that_is_no_id():
    record = EntityRecord(id="a", role=EntityRole.ACTOR, name="Ann", external_ids=ExternalIds(
        imdb_person="N/A", extra={"tmdb_person": "N/A", "bandcamp_band_id": "123"}))
    index = build_index(EntitySidecar(entities={"a": record}))
    assert list(index.by_external_id) == [("actor", "bandcamp_band_id", "123")]


def test_a_number_under_a_text_field_identifies():
    ids = ExternalIds(extra={"soundcloud_user_id": 44345})
    one = allocate_entity_id(EntityRole.ARTIST, name="DJ One", external_ids=ids)
    other = allocate_entity_id(EntityRole.ARTIST, name="DJ One Official",
                               external_ids=ExternalIds(soundcloud_user_id="44345"))
    assert one == other
    record = EntityRecord(id="a", role=EntityRole.ARTIST, name="DJ One", external_ids=ids)
    index = build_index(EntitySidecar(entities={"a": record}))
    assert list(index.by_external_id) == [("artist", "soundcloud_user_id", "44345")]


@pytest.mark.parametrize("value", [float("nan"), {"a": 1}])
def test_what_is_no_number_and_no_text_is_no_id(value):
    ids = ExternalIds(extra={"imdb_person": value})
    assert (allocate_entity_id(EntityRole.ACTOR, name="Ann", external_ids=ids)
            == allocate_entity_id(EntityRole.ACTOR, name="Ann"))


def test_a_typed_placeholder_is_not_looked_up():
    assert _probe(ExternalIds(wikidata="N/A", imdb_person="nm1")) == {"imdb_person": "nm1"}


def test_a_candidate_shows_no_bad_value():
    ids = ExternalIds(imdb="tt1", extra={"tvdb": "abc", "wikidata": "N/A", "bandcamp_band_id": "123"})
    assert flat_ids(ids) == {"imdb": "tt1", "bandcamp_band_id": "123"}


def test_a_candidate_keeps_what_is_no_id_field():
    ids = ExternalIds(extra={"title_english": "Unknown", "episode_count": 0, "tvdb": "abc"})
    assert flat_ids(ids) == {"title_english": "Unknown", "episode_count": "0"}
