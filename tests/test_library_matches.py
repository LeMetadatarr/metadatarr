"""Matches and tags of ``tag-library``, in a temporary folder (offline)."""
import sys
import types

import pytest

from mediavocab import MediaType

from metadatarr import cli, library
from metadatarr.resolve.providers.dvdcompare import _infer_variant
from mediavocab import VariantKind


class _Ids:
    def __init__(self, ids):
        self.ids = ids

    def model_dump(self, **kw):
        return dict(self.ids)


def _result(signals, ids, confidence=0.9):
    return types.SimpleNamespace(
        signals=signals, external_ids=_Ids(ids), provider_errors=[],
        accepted=[types.SimpleNamespace(confidence=confidence)] if ids else [])


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(library, "_guessit", None)
    monkeypatch.setattr(library, "_mutagen", None)
    monkeypatch.setattr(library, "_ffprobe_tags", lambda path: {})
    monkeypatch.setattr(library, "_enrich_from_tutubo", lambda vid: None)


def _file(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    return path


@pytest.mark.parametrize("name", ["Ratatouille.mkv", "Oppenheimer.mkv"])
def test_an_eleven_letter_title_is_searched(tmp_path, monkeypatch, name):
    _file(tmp_path / name)
    monkeypatch.setattr(library, "resolve", lambda signals, **kw: _result(signals, {"tmdb_movie": 2062}))
    [result] = library.tag_library(str(tmp_path))
    assert result.external_ids == {"tmdb_movie": 2062}


@pytest.mark.parametrize("name", ["dQw4w9WgXcQ.mp4", "Talk [dQw4w9WgXcQ].mp4"])
def test_a_youtube_id_still_counts(tmp_path, monkeypatch, name):
    _file(tmp_path / name)
    monkeypatch.setattr(library, "resolve", lambda signals, **kw: _result(signals, {}))
    [result] = library.tag_library(str(tmp_path))
    assert result.matched
    assert result.external_ids == {"extra": {"youtube": "dQw4w9WgXcQ"}}


@pytest.mark.parametrize("extra, matched", [
    ([], True),
    (["--min-confidence", "0.3"], True),
    (["--min-confidence", "0.5"], False),
])
def test_min_confidence_is_used_when_given(tmp_path, monkeypatch, capsys, extra, matched):
    _file(tmp_path / "Inception 2010.mkv")
    monkeypatch.setattr(library, "resolve",
                        lambda signals, **kw: _result(signals, {"tmdb_movie": 27205}, confidence=0.4))
    assert cli.main(["tag-library", "-p", str(tmp_path), "--rename", *extra]) == 0
    assert f"matched={int(matched)} " in capsys.readouterr().out
    assert (tmp_path / "Inception 2010.mkv").exists() is not matched


def test_write_tags_writes_the_album_of_an_m4a(tmp_path, monkeypatch):
    saved = {}

    class MP4(dict):
        tags = None

        def __init__(self, path):
            super().__init__()

        def save(self):
            saved.update(self)

    mp4 = types.ModuleType("mutagen.mp4")
    mp4.MP4, mp4.MP4FreeForm = MP4, bytes
    monkeypatch.setitem(sys.modules, "mutagen", types.ModuleType("mutagen"))
    monkeypatch.setitem(sys.modules, "mutagen.mp4", mp4)
    library._write_music_tags(tmp_path / "a.m4a", fields={"album": "Drukqs"}, isrc=None,
                              mb_recording_id=None, backup_tags=False)
    assert saved == {"\xa9alb": ["Drukqs"]}


@pytest.mark.parametrize("folder", ["Other", "Extras"])
def test_the_folders_above_the_library_do_not_make_an_extra(tmp_path, folder):
    root = tmp_path / folder / "Movies"
    _file(root / "Heat (1995).mkv")
    _file(root / "Extras" / "x.mkv")
    assert [f.path.name for f in library.scan(str(root))] == ["Heat (1995).mkv"]


@pytest.mark.parametrize("version, kind", [
    ("Multiple versions (Theatrical + Director's Cut)", None),
    ("Theatrical & Extended Cuts", None),
    ("Director's Cut", VariantKind.DIRECTORS),
    ("Theatrical Cut (Remastered)", VariantKind.THEATRICAL),
])
def test_more_than_one_cut_gives_no_single_cut(version, kind):
    assert _infer_variant(version) == kind


def _song(monkeypatch):
    """An audio fingerprint that knows each file; returns the files it was asked for."""
    from metadatarr import identify

    asked = []

    def fake(path, **kw):
        asked.append(path)
        return types.SimpleNamespace(matched=True, external_ids=_Ids({"isrc": "XX"}), signals=None,
                                     album=None, isrc="XX")

    monkeypatch.setattr(identify, "identify_audio", fake)
    return asked


def test_an_audio_file_named_by_a_youtube_id_is_not_fingerprinted(tmp_path, monkeypatch):
    asked = _song(monkeypatch)
    _file(tmp_path / "dQw4w9WgXcQ.m4a")
    monkeypatch.setattr(library, "resolve", lambda signals, **kw: _result(signals, {}))
    [result] = library.tag_library(str(tmp_path))
    assert result.external_ids == {"extra": {"youtube": "dQw4w9WgXcQ"}}
    assert asked == []


@pytest.mark.parametrize("name", ["Ratatouille.mkv", "OPPENHEIMER.mkv", "nterstellar.mkv"])
@pytest.mark.parametrize("ids, minimum", [({}, None), ({"tmdb_movie": 2062}, 0.9)])
def test_a_plain_word_is_never_a_youtube_id(tmp_path, monkeypatch, name, ids, minimum):
    _file(tmp_path / name)
    monkeypatch.setattr(library, "resolve", lambda signals, **kw: _result(signals, ids, confidence=0.7))
    [result] = library.tag_library(str(tmp_path), min_confidence=minimum, rename=True)
    assert (result.matched, result.external_ids) == (False, None)
    assert result.note == "filename-only"
    assert sorted(p.suffix for p in tmp_path.iterdir()) == [".mkv", ".nfo"]


def _broken_provider(signals, **kw):
    result = _result(signals, {})
    result.provider_errors = ["bluray_com: 403"]
    return result


def test_a_word_that_ends_in_digits_is_never_a_youtube_id(tmp_path, monkeypatch):
    _file(tmp_path / "Terminator2.mkv")
    monkeypatch.setattr(library, "resolve", _broken_provider)
    [result] = library.tag_library(str(tmp_path))
    assert (result.matched, result.external_ids, result.note) == (False, None, "filename-only")


def test_a_youtube_id_counts_beside_a_broken_provider(tmp_path, monkeypatch):
    _file(tmp_path / "dQw4w9WgXcQ.mp4")
    monkeypatch.setattr(library, "resolve", _broken_provider)
    [result] = library.tag_library(str(tmp_path))
    assert result.external_ids == {"extra": {"youtube": "dQw4w9WgXcQ"}}


@pytest.mark.parametrize("path", [
    "Inception.2010.1280x720 {tmdb-27205}.mkv",
    "Inception (2010) 1920x800 {tmdb-27205}.mp4",
    "Inception.2010.1920x1080 {tmdb-27205}.mkv",
    "Inception (2010) {tmdb-27205}/Inception.1024x576.mkv",
])
def test_a_resolution_does_not_make_the_id_one_of_a_show(tmp_path, monkeypatch, path):
    _file(tmp_path / path)
    monkeypatch.setattr(library, "enrich",
                        lambda ids, **kw: _Ids({k: v for k, v in ids.model_dump().items() if v}))
    [result] = library.tag_library(str(tmp_path))
    assert result.external_ids == {"tmdb_movie": 27205}
