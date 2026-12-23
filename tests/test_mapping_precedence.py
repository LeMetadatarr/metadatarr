"""Live identifiers win over mappings, and each role keeps its own entry."""
from mediavocab.models import ExternalIds

from metadatarr.resolve.entities import EntityRole
from metadatarr.resolve.mappings import MappingEntry, MappingStore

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
