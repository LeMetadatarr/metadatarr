"""The cut of a dvdcompare hit, the Discogs address, undo beside a .nfo, and a
pattern for a double episode (offline)."""
import json
import logging
from pathlib import Path

import pytest
from mediavocab import MediaType, VariantKind
from mediavocab.models.signals import Signals

from metadatarr import library
from metadatarr.models import DiscogsSearchHit, DVDCompareEdition
from metadatarr.resolve.providers.dvdcompare import DVDCompareProvider


@pytest.mark.parametrize("title, kind", [
    ("Alien: Director's Cut (Blu-ray) (1979)", VariantKind.DIRECTORS),
    ("Alien: Theatrical & Extended Cuts (Blu-ray) (1979)", None),
    ("The Director (Blu-ray) (1979)", None),
    ("Alien (Blu-ray) (1979)", None),
])
def test_a_lookup_takes_the_cut_that_the_title_of_the_hit_states(title, kind):
    provider = DVDCompareProvider()
    provider._client.search = lambda query: [DVDCompareEdition(title=title, dvdcompare_id="1")]
    match = provider.lookup(Signals(title="Alien", medium=MediaType.MOVIE))
    assert match.signals.variant_kind == kind


def test_a_discogs_search_hit_holds_the_address_of_its_page():
    reply = json.loads((Path(__file__).parent / "fixtures/physical/discogs_search_alien_laserdisc.json").read_text())
    hit = DiscogsSearchHit.model_validate(reply["results"][0])
    assert hit.url == "https://www.discogs.com/release/1383918-Ministry-In-Case-You-Didnt-Feel-Like-Showing-Up-Live"


def _journal(root, **record):
    (root / ".metadatarr-rename-journal.jsonl").write_text(
        json.dumps({k: str(v) for k, v in record.items()}) + "\n")


def test_undo_keeps_a_nfo_that_stands_at_the_old_name(tmp_path):
    for name, text in (("new.mkv", "video"), ("new.nfo", "moved"), ("old.nfo", "of the user")):
        (tmp_path / name).write_text(text)
    _journal(tmp_path, old_path=tmp_path / "old.mkv", new_path=tmp_path / "new.mkv",
             old_nfo=tmp_path / "old.nfo", new_nfo=tmp_path / "new.nfo")
    result = library.undo_renames(str(tmp_path))
    assert (tmp_path / "old.mkv").read_text() == "video"
    assert (tmp_path / "old.nfo").read_text() == "of the user"
    assert (tmp_path / "new.nfo").read_text() == "moved"
    assert any("old.nfo is occupied" in line for line in result.details)


def test_undo_keeps_a_link_without_a_target_at_the_old_name(tmp_path):
    (tmp_path / "new.mkv").write_text("video")
    (tmp_path / "old.mkv").symlink_to(tmp_path / "unmounted")
    _journal(tmp_path, old_path=tmp_path / "old.mkv", new_path=tmp_path / "new.mkv")
    result = library.undo_renames(str(tmp_path))
    assert result.skipped_exists == 1
    assert (tmp_path / "old.mkv").is_symlink() and (tmp_path / "new.mkv").exists()


class _Ids:
    def model_dump(self, **kw):
        return {"tmdb_tv": 1}


def _rename(tmp_path, monkeypatch, name, pattern):
    import guessit
    monkeypatch.setattr(library, "_guessit", guessit)
    monkeypatch.setattr(library, "_ffprobe_tags", lambda path: {})
    monkeypatch.setattr(library, "resolve", lambda signals, **kw: type(
        "R", (), {"signals": signals, "external_ids": _Ids(), "provider_errors": []})())
    (tmp_path / name).write_text("x")
    [result] = library.tag_library(str(tmp_path), rename=True, rename_pattern=pattern)
    return result.renamed_to.name if result.renamed_to else name


@pytest.mark.parametrize("name, renamed", [
    ("Dark.S01E01E02.mkv", "Dark S01E01-E02.mkv"),
    ("Dark.S01E01E03.mkv", "Dark S01E01E03.mkv"),
    ("Dark.S01E05.mkv", "Dark S01E05.mkv"),
])
def test_a_pattern_keeps_the_numbers_of_a_double_episode(tmp_path, monkeypatch, name, renamed):
    assert _rename(tmp_path, monkeypatch, name, "{title} S{season}E{episode}") == renamed


@pytest.mark.parametrize("pattern, word", [
    ("{title} S{season}", "season"), ("{title} {language}", "language"),
])
def test_a_pattern_field_without_a_value_is_named(tmp_path, monkeypatch, caplog, pattern, word):
    caplog.set_level(logging.WARNING, logger="metadatarr.library")
    _rename(tmp_path, monkeypatch, "Dark.S01S02.mkv", pattern)
    assert any("rename pattern" in m and word in m for m in caplog.messages)


@pytest.mark.parametrize("path, expected", [
    ("Inception (2010) [tmdbid-99]/Inception (2010) {tmdb-27205}.mkv", 27205),
    ("Inception (2010) {tmdb-27205}/Inception.2010.mkv", 27205),
])
def test_the_id_of_the_file_name_wins_over_that_of_the_folder(path, expected):
    assert library.extract_embedded_ids(path).tmdb_movie == expected


def test_a_dry_undo_announces_the_nfo_that_stays(tmp_path):
    for name in ("new.mkv", "new.nfo", "old.nfo"):
        (tmp_path / name).write_text(name)
    _journal(tmp_path, old_path=tmp_path / "old.mkv", new_path=tmp_path / "new.mkv",
             old_nfo=tmp_path / "old.nfo", new_nfo=tmp_path / "new.nfo")
    result = library.undo_renames(str(tmp_path), dry_run=True)
    assert any("old.nfo is occupied" in line for line in result.details)
    assert (tmp_path / "new.mkv").exists()
