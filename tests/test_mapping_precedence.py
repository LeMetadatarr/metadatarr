"""Live identifiers win over mappings, and each role keeps its own entry."""
from mediavocab.models import ExternalIds

from metadatarr.resolve import mappings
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
