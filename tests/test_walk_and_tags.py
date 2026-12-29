"""One walk meets each file once, and --rename with --write-tags writes the moved file (offline)."""
import json
import types

import pytest

from metadatarr import library


class _Ids:
    def __init__(self, ids):
        self.ids = ids

    def model_dump(self, **kw):
        return dict(self.ids)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(library, "_guessit", None)
    monkeypatch.setattr(library, "_ffprobe_tags", lambda path: {})


def _match(monkeypatch, **updates):
    monkeypatch.setattr(library, "resolve", lambda signals, **kw: types.SimpleNamespace(
        signals=signals.model_copy(update=updates), external_ids=_Ids({"tmdb_movie": 1}),
        accepted=[], provider_errors=[]))


@pytest.mark.parametrize("pattern", [None, "new {title}"])
def test_a_file_moved_into_a_folder_that_exists_is_met_once(tmp_path, monkeypatch, pattern):
    (tmp_path / "Heat (1995)").mkdir()
    (tmp_path / "Heat.1995.mkv").write_text("x")
    _match(monkeypatch, title="Heat", year=1995)
    [result] = library.tag_library(str(tmp_path), rename=True, rename_folder=True, rename_pattern=pattern)
    assert result.rename_action == "renamed"
    assert [p.name for p in tmp_path.rglob("*.mkv")] == [result.renamed_to.name]


def _mp3(path):
    """A few empty MPEG frames, which mutagen reads and can tag."""
    path.write_bytes((b"\xff\xfb\x90\x64" + bytes(413)) * 8)
    return path


def test_rename_with_write_tags_tags_the_moved_file_and_undo_takes_the_backup_back(tmp_path, monkeypatch):
    from mutagen.easyid3 import EasyID3

    _mp3(tmp_path / "01 song.mp3")
    _match(monkeypatch, artist="Art", title="Song")
    [result] = library.tag_library(str(tmp_path), rename=True, write_tags=True, backup_tags=True)
    assert (result.rename_action, result.tags_written) == ("renamed", "written")
    moved = tmp_path / "Art - Song.mp3"
    assert EasyID3(moved)["artist"] == ["Art"]
    assert sorted(p.name for p in tmp_path.glob("*.origtags.json")) == ["Art - Song.mp3.origtags.json"]
    library.undo_renames(str(tmp_path))
    assert sorted(p.name for p in tmp_path.glob("*.origtags.json")) == ["01 song.mp3.origtags.json"]
    assert (tmp_path / "01 song.mp3").exists()


@pytest.mark.parametrize("flags", [{"write_nfo": False}, {"dry_run": True}])
def test_write_tags_beside_rename_reports_no_error(tmp_path, monkeypatch, flags):
    _mp3(tmp_path / "01 song.mp3")
    _match(monkeypatch, artist="Art", title="Song")
    [result] = library.tag_library(str(tmp_path), rename=True, write_tags=True, **flags)
    assert result.tags_written == ("would-write" if flags.get("dry_run") else "written")


def test_undo_leaves_a_backup_that_stands_at_the_old_name(tmp_path, monkeypatch):
    _mp3(tmp_path / "01 song.mp3")
    _match(monkeypatch, artist="Art", title="Song")
    library.tag_library(str(tmp_path), rename=True, write_tags=True, backup_tags=True)
    (tmp_path / "01 song.mp3.origtags.json").write_text("of the user")
    result = library.undo_renames(str(tmp_path))
    assert (tmp_path / "01 song.mp3.origtags.json").read_text() == "of the user"
    assert (tmp_path / "Art - Song.mp3.origtags.json").exists()
    assert any("origtags.json is occupied" in line for line in result.details)


def test_write_tags_tags_an_mp3_that_has_no_id3_tag(tmp_path):
    from mutagen.easyid3 import EasyID3

    path = _mp3(tmp_path / "a.mp3")
    library._write_music_tags(path, fields={"artist": "Art"}, isrc=None, mb_recording_id=None,
                              backup_tags=False)
    assert EasyID3(path)["artist"] == ["Art"]
