"""Tests for memoized mapping application."""
from __future__ import annotations

import threading
from unittest.mock import patch

from mediavocab.models import ExternalIds

import metadatarr.resolve.mappings as mappings
from metadatarr.resolve.entities import EntityRole
from metadatarr.resolve.mappings import MappingEntry, MappingStore


ROLE = EntityRole.ARTIST
SOUNDCLOUD_URL = "https://soundcloud.com/acidkid"
BANDCAMP_URL = "https://piratech.bandcamp.com"


def _entry() -> MappingEntry:
    return MappingEntry(
        role=ROLE,
        name="Acidkid / Piratech",
        identifiers={
            "soundcloud_artist_url": SOUNDCLOUD_URL,
            "bandcamp_artist_url": BANDCAMP_URL,
        },
    )


def _store() -> MappingStore:
    store = MappingStore()
    store.add(_entry())
    return store


def _ids() -> ExternalIds:
    return ExternalIds(extra={"soundcloud_artist_url": SOUNDCLOUD_URL})


def test_apply_memoizes_successful_lookup():
    store = _store()
    with patch.object(store, "lookup", wraps=store.lookup) as lookup:
        first = store.apply(ROLE, _ids())
        second = store.apply(ROLE, _ids())

    assert first == second
    assert second.extra["bandcamp_artist_url"] == BANDCAMP_URL
    assert lookup.call_count == 1


def test_apply_memoizes_unsuccessful_lookup():
    store = MappingStore()
    with patch.object(store, "lookup", wraps=store.lookup) as lookup:
        first = store.apply(ROLE, _ids())
        second = store.apply(ROLE, _ids())

    assert first == second == _ids()
    assert lookup.call_count == 1


def test_add_invalidates_memoized_miss():
    store = MappingStore()
    ids = _ids()
    assert store.apply(ROLE, ids) == ids

    store.add(_entry())

    enriched = store.apply(ROLE, ids)
    assert enriched.extra["bandcamp_artist_url"] == BANDCAMP_URL


def test_add_mapping_invalidates_global_store(monkeypatch):
    store = MappingStore()
    monkeypatch.setattr(mappings, "_STORE", store)
    ids = _ids()
    assert mappings.apply_mappings(ROLE, ids) == ids

    mappings.add_mapping(
        ROLE,
        {
            "soundcloud_artist_url": SOUNDCLOUD_URL,
            "bandcamp_artist_url": BANDCAMP_URL,
        },
        name="Acidkid / Piratech",
    )

    assert mappings.apply_mappings(ROLE, ids).extra["bandcamp_artist_url"] == BANDCAMP_URL


def test_reload_uses_a_fresh_store(monkeypatch):
    empty = MappingStore()
    populated = _store()
    monkeypatch.setattr(mappings, "_STORE", empty)
    monkeypatch.setattr(mappings, "_build_store", lambda: populated)
    ids = _ids()
    assert mappings.apply_mappings(ROLE, ids) == ids

    mappings.reload()

    assert mappings.apply_mappings(ROLE, ids).extra["bandcamp_artist_url"] == BANDCAMP_URL


def test_min_score_is_part_of_the_memoized_result():
    store = MappingStore()
    store.add(MappingEntry(
        role=ROLE,
        name="Probabilistic entry",
        identifiers={"soundcloud_artist_url": SOUNDCLOUD_URL,
                     "bandcamp_artist_url": BANDCAMP_URL},
        score=0.5,
    ))
    ids = _ids()

    assert store.apply(ROLE, ids, min_score=0.9) == ids
    enriched = store.apply(ROLE, ids, min_score=0.0)
    assert enriched.extra["bandcamp_artist_url"] == BANDCAMP_URL
    assert store.apply(ROLE, ids, min_score=0.9) == ids


def test_memoization_does_not_mix_non_string_extra_payloads():
    store = _store()
    first_ids = ExternalIds(extra={
        "soundcloud_artist_url": SOUNDCLOUD_URL,
        "payload": {"source": "first"},
    })
    second_ids = ExternalIds(extra={
        "soundcloud_artist_url": SOUNDCLOUD_URL,
        "payload": {"source": "second"},
    })

    first = store.apply(ROLE, first_ids)
    second = store.apply(ROLE, second_ids)

    assert first.extra["payload"] == {"source": "first"}
    assert second.extra["payload"] == {"source": "second"}


def test_cached_results_are_isolated_from_caller_mutation():
    store = _store()
    first = store.apply(ROLE, _ids())
    first.extra["injected"] = "caller mutation"

    second = store.apply(ROLE, _ids())

    assert "injected" not in second.extra


def test_thread_safety_smoke():
    store = _store()
    errors = []

    def worker() -> None:
        try:
            for _ in range(100):
                store.apply(ROLE, _ids())
        except Exception as exc:  # pragma: no cover - reported by the assertion
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert not errors
