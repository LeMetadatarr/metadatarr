"""Live identifiers win over mappings, and each role keeps its own entry."""
import pytest
from mediavocab import Signals
from mediavocab.models import ExternalIds

from metadatarr.resolve import base, mappings
from metadatarr.resolve.entities import EntityRole
from metadatarr.resolve.mappings import (MappingEntry, MappingStore, _parse_toml,
                                          add_mapping)

URL = "https://piratech.bandcamp.com"


def test_a_live_identifier_wins_and_the_difference_is_logged(caplog):
    store = MappingStore()
    store.add(MappingEntry(EntityRole.ARTIST, "Band", {
        "bandcamp_artist_url": URL, "musicbrainz_artist": "mapped",
        "my_platform_id": "7"}))
    live = ExternalIds(musicbrainz_artist="live", extra={"bandcamp_artist_url": URL})
    for out in (store.apply(EntityRole.ARTIST, live), store.apply_all(live)):
        assert out.musicbrainz_artist == "live"
        assert out.extra["my_platform_id"] == "7"
    assert "musicbrainz_artist='mapped'" in caplog.text
    assert "bandcamp_artist_url=" not in caplog.text


def test_two_roles_with_one_identifier_are_both_found():
    store = MappingStore()
    for role in (EntityRole.ARTIST, EntityRole.LABEL):
        store.add(MappingEntry(role, role.value, {"bandcamp_artist_url": URL}))
    for role in (EntityRole.ARTIST, EntityRole.LABEL):
        assert store.lookup(role, {"bandcamp_artist_url": URL + "/"}).name == role.value
    assert len(store) == 2


def _apply(*toml_entries, live):
    store = MappingStore()
    for entry in _parse_toml({"artist": list(toml_entries)}):
        store.add(entry)
    return store.apply(EntityRole.ARTIST, ExternalIds(**live))


LIVE = {"soundcloud_user_id": "9", "extra": {"my_platform_id": "a"}}
ENTRY = {"name": "x", "my_platform_id": "a", "soundcloud_user_id": "5"}


def test_override_in_toml_replaces_a_live_id():
    found = _apply({**ENTRY, "override": True}, live=LIVE)
    assert str(found.soundcloud_user_id) == "5"
    assert "override" not in found.extra


def test_without_override_the_live_id_stays():
    kept = _apply({**ENTRY, "override": False}, live=LIVE).soundcloud_user_id
    assert str(kept) == "9"


def test_an_unknown_key_still_loads_as_an_identifier():
    found = _apply({**ENTRY, "some_new_key": "z", "override_note": "n"}, live=LIVE)
    assert (found.extra["some_new_key"], found.extra["override_note"]) == ("z", "n")


def test_override_stays_with_its_own_keys_when_entries_join():
    found = _apply({"my_platform_id": "a", "musicbrainz_artist": "mapped"},
                   {**ENTRY, "override": True},
                   live={**LIVE, "musicbrainz_artist": "live"})
    assert (str(found.soundcloud_user_id), found.musicbrainz_artist) == ("5", "live")


def test_add_mapping_takes_override(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    mappings.reload()
    add_mapping(EntityRole.ARTIST, {"my_platform_id": "a", "soundcloud_user_id": "5"}, override=True)
    try:
        assert mappings.apply_mappings(EntityRole.ARTIST, ExternalIds(**LIVE)).soundcloud_user_id in (5, "5")
    finally:
        mappings.reload()


@pytest.fixture
def overriding_mapping(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    mappings.reload()
    add_mapping(EntityRole.ARTIST, {"my_platform_id": "a", "soundcloud_user_id": "5"}, override=True)
    yield
    mappings.reload()


def _match(confidence, **ids):
    return base.ProviderMatch(provider="p", confidence=confidence, signals=Signals(),
                              external_ids=ExternalIds(**ids))


def test_override_wins_over_an_earlier_match(overriding_mapping):
    result = base.consolidate([_match(0.9, soundcloud_user_id="9"),
                               _match(0.5, extra={"my_platform_id": "a"})], Signals())
    assert str(result.external_ids.soundcloud_user_id) == "5"


def test_override_wins_when_a_plain_entry_matches_first(overriding_mapping, monkeypatch):
    add_mapping(EntityRole.ARTIST, {"bandcamp_artist_url": URL})
    monkeypatch.setattr(base, "active_providers", lambda **kwargs: [])
    found = base.enrich(ExternalIds(soundcloud_user_id="9",
                                    extra={"bandcamp_artist_url": URL, "my_platform_id": "a"}))
    assert str(found.soundcloud_user_id) == "5"


def test_a_plain_entry_does_not_replace_the_value_of_an_override():
    found = _apply({**ENTRY, "override": True},
                   {"my_platform_id": "a", "soundcloud_user_id": "8"}, live=LIVE)
    assert str(found.soundcloud_user_id) == "5"


def _store(*entries):
    store = MappingStore()
    for role, identifiers in entries:
        store.add(MappingEntry(role, "x", identifiers, override=True))
    return store


def test_a_corrected_wrong_id_does_not_return_through_a_stale_key():
    store = _store((EntityRole.ARTIST, {"platform_id": "k", "bandcamp_artist_url": "right"}),
                   (EntityRole.ARTIST, {"bandcamp_artist_url": "wrong", "other_id": "1"}))
    live = ExternalIds(extra={"platform_id": "k", "bandcamp_artist_url": "wrong"})
    out = store.apply_overrides(live)
    assert out.extra["bandcamp_artist_url"] == "right"
    assert "other_id" not in out.extra


def test_an_override_of_another_role_matches_the_corrected_value():
    store = _store((EntityRole.LABEL, {"platform_id": "right", "label_page": "p"}),
                   (EntityRole.ARTIST, {"artist_key": "a", "platform_id": "right"}))
    out = store.apply_overrides(ExternalIds(extra={"artist_key": "a", "platform_id": "wrong"}))
    assert out.extra == {"artist_key": "a", "platform_id": "right", "label_page": "p"}


def test_two_overrides_that_point_at_each_other_end():
    store = _store((EntityRole.ARTIST, {"first_id": "a", "second_id": "b"}),
                   (EntityRole.LABEL, {"second_id": "b", "first_id": "c"}),
                   (EntityRole.LABEL, {"first_id": "c", "second_id": "b"}))
    out = store.apply_overrides(ExternalIds(extra={"first_id": "a", "second_id": "z"}))
    assert set(out.extra) == {"first_id", "second_id"}


@pytest.mark.parametrize("order", [["a_url", "z_id"], ["z_id", "a_url"]])
def test_a_wrong_entry_adds_nothing_when_another_corrects_its_key(order):
    store = _store((EntityRole.ARTIST, {"z_id": "k", "a_url": "right"}),
                   (EntityRole.ARTIST, {"a_url": "wrong", "other_id": "1"}))
    live = {"a_url": "wrong", "z_id": "k"}
    out = store.apply_overrides(ExternalIds(extra={key: live[key] for key in order}))
    assert out.extra == {"a_url": "right", "z_id": "k"}


def test_a_probe_has_the_fields_in_one_order_and_then_the_extra_keys():
    probe = mappings._probe(ExternalIds(tmdb_movie=1, imdb="tt1", extra={"b": "2", "a": "1"}))
    assert list(probe) == ["imdb", "tmdb_movie", "b", "a"]


def test_a_field_chooses_the_plain_entry_before_an_extra_key():
    store = MappingStore()
    store.add(MappingEntry(EntityRole.ARTIST, "x", {"musicbrainz_artist": "m", "other_id": "11"}))
    store.add(MappingEntry(EntityRole.ARTIST, "y", {"bandcamp_artist_url": URL, "other_id": "99"}))
    live = ExternalIds(musicbrainz_artist="m", extra={"bandcamp_artist_url": URL})
    for out in (store.apply(EntityRole.ARTIST, live), store.apply_all(live)):
        assert out.extra["other_id"] == "11"
