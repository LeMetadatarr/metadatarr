# SPDX-License-Identifier: Apache-2.0
"""A double episode keeps both numbers, a .wav takes its tags, and a file that is gone gets no .nfo."""
import wave
from types import SimpleNamespace

import mutagen
import pytest
from mediavocab import MediaType
from mediavocab.models import ExternalIds

from metadatarr import library


def resolve_to(monkeypatch, ids, **fields):
    """A resolver that agrees with the parsed name, apart from *fields*."""
    monkeypatch.setattr(library, "resolve", lambda signals, *, max_workers=8: SimpleNamespace(
        signals=signals.model_copy(update=fields), external_ids=ids))


@pytest.mark.parametrize("name, renamed", [
    ("Dark.S01E02-E03.mkv", "Dark 01x02-E03.mkv"),
    ("Dark.S01E02E04.mkv", "Dark 01x02E04.mkv")])
def test_a_double_episode_keeps_both_numbers_on_a_second_run(tmp_path, monkeypatch, name, renamed):
    resolve_to(monkeypatch, ExternalIds(imdb="tt5753856"), title="Dark")
    path = tmp_path / name
    path.write_bytes(b"")
    for _ in range(2):
        result = library.tag_file(library.LocalMediaFile(path=path, kind="video"), write_nfo=False,
                                  rename=True, rename_pattern="{title} {season}x{episode}")
        path = result.renamed_to or path
        assert path.name == renamed and path.exists()


@pytest.mark.parametrize("name", ["Dark 01x02-E03.mkv", "Dark 01x02E04.mkv"])
def test_a_double_episode_name_of_the_pattern_is_read_as_an_episode(tmp_path, name):
    file = library.LocalMediaFile(path=tmp_path / name, kind="video")
    signals = library.extract_signals(file, probe=False)
    assert (signals.title, signals.season, signals.medium) == ("Dark", 1, MediaType.EPISODIC_SERIES)


def test_write_tags_writes_the_id3_frames_of_a_wav(tmp_path, monkeypatch):
    ids = {"isrc": "GBAAA9900001", "musicbrainz_recording": "abc-123"}
    resolve_to(monkeypatch, SimpleNamespace(model_dump=lambda: dict(ids)),
               title="Windowlicker", artist="Aphex Twin", year=1999, medium=MediaType.MUSIC)
    path = tmp_path / "Aphex Twin - Windowlicker.wav"
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"\0\0" * 800)

    result = library.tag_file(library.LocalMediaFile(path=path, kind="music"), write_nfo=False,
                              write_tags=True, backup_tags=True)

    assert result.tags_written == "written", result.tags_note
    tags = mutagen.File(path).tags
    assert (tags["TIT2"].text, tags["TPE1"].text) == (["Windowlicker"], ["Aphex Twin"])
    assert str(tags["TDRC"].text[0]) == "1999"
    assert tags["TSRC"].text == ["GBAAA9900001"]
    assert tags["UFID:http://musicbrainz.org"].data == b"abc-123"
    with wave.open(str(path), "rb") as audio:
        assert audio.getnframes() == 800
    assert (tmp_path / (path.name + ".origtags.json")).exists()


def test_a_file_that_is_gone_before_its_turn_gets_no_nfo(tmp_path, monkeypatch):
    resolve_to(monkeypatch, ExternalIds(imdb="tt1375666"), title="Inception")
    path = tmp_path / "Inception (2010).mkv"

    result = library.tag_file(library.LocalMediaFile(path=path, kind="video"))

    assert (result.action, result.note) == ("skipped", "the file is gone")
    assert not list(tmp_path.iterdir())
