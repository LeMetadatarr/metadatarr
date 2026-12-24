# SPDX-License-Identifier: Apache-2.0
"""``--write-tags`` on a ``.wav`` writes ID3 frames, and never moves or cuts the audio of a broken file."""
import hashlib
import wave
from types import SimpleNamespace

import mutagen
import pytest
from mediavocab import MediaType

from metadatarr import library

IDS = {"isrc": "GBAAA9900001", "musicbrainz_recording": "abc-123"}


def wav(path, width=2, frames=801, riff=None, data=None, sample=1):
    """A .wav of *frames* samples; *riff* and *data* overwrite the two size fields."""
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(width)
        audio.setframerate(8000)
        audio.writeframes(bytes([sample]) * width * frames)
    raw = bytearray(path.read_bytes())
    if riff is not None:
        raw[4:8] = riff.to_bytes(4, "little")
    if data is not None:
        raw[40:44] = data.to_bytes(4, "little")
    path.write_bytes(raw)


def write_tags(monkeypatch, path):
    monkeypatch.setattr(library, "resolve", lambda signals, *, max_workers=8: SimpleNamespace(
        signals=signals.model_copy(update={"title": "Windowlicker", "artist": "Aphex Twin", "year": 1999,
                                           "medium": MediaType.MUSIC}),
        external_ids=SimpleNamespace(model_dump=lambda: dict(IDS))))
    return library.tag_file(library.LocalMediaFile(path=path, kind="music"), write_nfo=False,
                            write_tags=True, backup_tags=True)


def audio_of(path):
    """A checksum of the samples."""
    with wave.open(str(path), "rb") as audio:
        return hashlib.sha1(audio.readframes(audio.getnframes())).hexdigest()


def pad_outside_the_riff_size(path):
    wav(path, width=1, frames=801)
    path.write_bytes(path.read_bytes() + b"\0")


def trailing_bytes(path):
    wav(path)
    path.write_bytes(path.read_bytes() + b"TRAILING")


@pytest.mark.parametrize("name, make", [
    ("s.wav", wav), ("s.WAV", wav), ("s.wav", trailing_bytes), ("s.wav", pad_outside_the_riff_size),
    ("s.wav", lambda path: wav(path, width=1, frames=800))],
    ids=["plain", "capitals", "trailing-bytes", "pad-outside-the-riff-size", "8-bit"])
def test_write_tags_writes_id3_frames_and_keeps_the_audio(tmp_path, monkeypatch, name, make):
    path = tmp_path / name
    make(path)
    before = audio_of(path)

    result = write_tags(monkeypatch, path)

    assert result.tags_written == "written", result.tags_note
    tags = mutagen.File(path).tags
    assert (tags["TIT2"].text, tags["TPE1"].text) == (["Windowlicker"], ["Aphex Twin"])
    assert str(tags["TDRC"].text[0]) == "1999"
    assert tags["TSRC"].text == ["GBAAA9900001"]
    assert tags["UFID:http://musicbrainz.org"].data == b"abc-123"
    assert audio_of(path) == before
    assert (tmp_path / (name + ".origtags.json")).exists()


def empty_data_before_the_samples(path):
    wav(path)
    raw = path.read_bytes()
    raw = raw[:36] + b"data" + bytes(4) + raw[36:]
    path.write_bytes(raw[:4] + (len(raw) - 8).to_bytes(4, "little") + raw[8:])


def cut_short(path):
    wav(path, frames=4000)
    path.write_bytes(path.read_bytes()[:-3001])


def read_only(path):
    wav(path)
    path.chmod(0o444)


@pytest.mark.parametrize("make", [
    lambda path: wav(path, riff=36, data=0),
    lambda path: wav(path, riff=36),
    lambda path: wav(path, riff=100),
    lambda path: wav(path, riff=0xFFFFFFFF, data=0xFFFFFFFF),
    cut_short,
    empty_data_before_the_samples,
    lambda path: wav(path, frames=800, data=0, sample=0),
    lambda path: wav(path, frames=0),
    lambda path: wav(path, frames=800, data=400, sample=0),
    lambda path: wav(path, width=1),
    read_only,
    lambda path: path.write_bytes(b"")],
    ids=["recorder-stopped", "riff-36", "riff-100", "streamed", "cut-short", "two-data-chunks",
         "data-0-silence", "no-samples", "data-a-quarter", "odd-without-pad",
         "read-only", "empty"])
def test_write_tags_leaves_a_wav_it_cannot_tag_byte_for_byte(tmp_path, monkeypatch, make):
    path = tmp_path / "s.wav"
    make(path)
    before = hashlib.sha1(path.read_bytes()).hexdigest()

    result = write_tags(monkeypatch, path)

    assert result.tags_written == "error"
    assert hashlib.sha1(path.read_bytes()).hexdigest() == before


def test_an_mp3_stream_named_wav_gets_its_tags_once(tmp_path, monkeypatch):
    stream = (b"\xff\xfb\x90\x64" + bytes(413)) * 20  # MPEG-1 layer III frames
    path = tmp_path / "s.wav"
    path.write_bytes(b"ID3\x04\x00\x00\x00\x00\x00\x00" + stream)

    assert write_tags(monkeypatch, path).tags_written == "written"
    first = path.read_bytes()
    write_tags(monkeypatch, path)

    assert mutagen.File(path, easy=True).tags["title"] == ["Windowlicker"]
    assert first.endswith(stream) and path.read_bytes() == first
