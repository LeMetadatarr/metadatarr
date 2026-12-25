"""``MappingStore.apply_all`` against one ``apply`` call per role."""
from __future__ import annotations

import pytest
from mediavocab.models import ExternalIds
from mediavocab.models.signals import Signals

from metadatarr.resolve import mappings
from metadatarr.resolve.base import ProviderMatch, consolidate
from metadatarr.resolve.entities import EntityRole
from metadatarr.resolve.mappings import MappingEntry, MappingStore

ROLES = list(EntityRole)
FIRST, LAST = ROLES[0], ROLES[-1]


def _store(*entries) -> MappingStore:
    store = MappingStore()
    for role, identifiers in entries:
        store.add(MappingEntry(role, None, identifiers))
    return store


def _per_role(store: MappingStore, ids: ExternalIds) -> ExternalIds:
    for role in EntityRole:
        ids = store.apply(role, ids)
    return ids


#: An ``a2`` id matches the second entry, whose ``link`` matches the third.
CHAIN = ((FIRST, {"a": "1", "b": "2"}),
         (FIRST, {"a2": "1", "link": "9"}),
         (LAST, {"link": "9", "d": "4"}))


@pytest.mark.parametrize("ids", [
    ExternalIds(),
    ExternalIds(extra={"a": "unknown"}),
    ExternalIds(extra={"a": "1"}),
    ExternalIds(extra={"a": "1", "b": "live"}),
    ExternalIds(extra={"a2": "1"}),
    ExternalIds(extra={"d": "4"}),
    ExternalIds(extra={"a": "1", "nested": {"a2": "1"}}),
    ExternalIds(imdb="tt1", tmdb_movie=7, extra={"a2": "1"}),
])
def test_apply_all_equals_one_apply_per_role(ids):
    store = _store(*CHAIN)
    assert store.apply_all(ids) == _per_role(store, ids)


def test_id_added_by_one_role_matches_an_entry_of_a_later_role():
    out = _store(*CHAIN).apply_all(ExternalIds(extra={"a2": "1"}))
    assert out.extra == {"a2": "1", "link": "9", "d": "4"}


def test_input_is_returned_unchanged_without_a_match():
    ids = ExternalIds(extra={"a": "unknown"})
    assert _store(*CHAIN).apply_all(ids) is ids


def test_identifiers_are_read_once_plus_once_per_matched_entry(monkeypatch):
    calls = []
    probe = mappings._probe
    monkeypatch.setattr(mappings, "_probe", lambda ids: calls.append(1) or probe(ids))
    store = _store(*CHAIN)
    store.apply_all(ExternalIds(extra={"a": "unknown"}))
    assert len(calls) == 1
    calls.clear()
    store.apply_all(ExternalIds(extra={"a2": "1"}))  # matches two entries
    assert len(calls) == 3


def test_consolidate_sees_mappings_added_and_dropped_at_runtime(monkeypatch):
    monkeypatch.setattr(mappings, "_build_store", MappingStore)
    monkeypatch.setattr(mappings, "_STORE", None)
    match = ProviderMatch(provider="p", confidence=0.9,
                          signals=Signals(title="T"),
                          external_ids=ExternalIds(extra={"a": "1"}))

    def extra():
        return consolidate([match], Signals(title="T")).external_ids.extra

    assert extra() == {"a": "1"}
    mappings.add_mapping(EntityRole.ARTIST, {"a": "1", "b": "2"})
    assert extra() == {"a": "1", "b": "2"}
    mappings.reload()
    assert extra() == {"a": "1"}


@pytest.mark.parametrize("call", ["apply_all", "apply_overrides"])
def test_ids_of_a_kind_that_no_entry_has_are_not_normalised(monkeypatch, call):
    store = _store(*CHAIN)
    calls = []
    norm = mappings._norm
    monkeypatch.setattr(mappings, "_norm", lambda value: calls.append(value) or norm(value))

    getattr(store, call)(ExternalIds(extra={f"k{i}": "v" for i in range(1000)}))

    assert calls == []
