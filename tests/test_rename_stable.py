"""A second rename changes nothing: for every pattern and every name."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace

import pytest
from mediavocab import MediaType
from mediavocab.models.signals import Signals

from metadatarr import cli, library

NAMES = (Path(__file__).parent / "fixtures" / "rename_names.txt").read_text().splitlines()
PATTERNS = [
    None,
    "{title} {season}x{episode}",
    "{title} - {season}x{episode}",
    "{title}.{season}x{episode}",
    "{title}_{season}x{episode}",
    "{title} ({year}) {season}x{episode}",
    "{title} ({year}) - {season}x{episode}",
    "{title} {year} {season}x{episode}",
    "{title} {{tmdb-{id}}} {season}x{episode}",
    "{title} ({year}) {{tmdb-{id}}} - {season}x{episode}",
    "{title} {season}x{episode} {{tmdb-{id}}}",
    "{season}x{episode} {title}",
    "{season}x{episode} - {title}",
    "{title} S{season}E{episode}",
    "{title} - s{season}e{episode}",
    "{title} ({year}) - S{season}E{episode}",
    "{title} {season}{episode}",
    "{title} Season {season} Episode {episode}",
    "{title} E{episode}",
    "{title} [{season}x{episode}]",
    "{title} {season}X{episode}",
    "{title} {season} x {episode}",
]
SHOWS = {"dark": (2017, 70523), "mythbusters": (2003, 1428), "the 100": (2014, 48866),
         "formula 1": (1950, 9999), "inception": (2010, 27205)}
DARK = "{title} ({year}) {{tmdb-{id}}} - {season}x{episode}"


def _resolve(signals):
    title = (signals.title or "").lower()
    ids = {}
    if title in SHOWS and not (signals.year and signals.medium == MediaType.MOVIE
                               and abs(signals.year - SHOWS[title][0]) > 1):
        key = "tmdb_tv" if signals.medium == MediaType.EPISODIC_SERIES else "tmdb_movie"
        ids = {key: SHOWS[title][1]}
        signals = signals.model_copy(update={"year": signals.year or SHOWS[title][0]})
    return SimpleNamespace(signals=signals, accepted=[], provider_errors=[],
                           external_ids=SimpleNamespace(model_dump=lambda **_: dict(ids)))


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(library, "resolve", _resolve)
    monkeypatch.setattr(library, "enrich", lambda ids, **_: ids)
    monkeypatch.setattr(library, "_enrich_from_tutubo", lambda video_id: None)
    monkeypatch.setattr(library, "_ffprobe_tags", lambda path: {})
    if library._guessit is not None:  # the table parses the same names many times
        monkeypatch.setattr(library._guessit, "guessit", lru_cache(None)(library._guessit.guessit))


def _runs(folder: Path, name: str, pattern, kind: str = "video", count: int = 3):
    """The name of the file before and after each run, and the results."""
    folder.mkdir(parents=True)
    (folder / name).write_text("x")
    names, results = [name], []
    for _ in range(count):
        result = library.tag_file(library.LocalMediaFile(path=folder / names[-1], kind=kind),
                                  rename=True, rename_pattern=pattern, write_nfo=False)
        results.append(result)
        names.append(result.renamed_to.name if result.renamed_to else names[-1])
    return names, results


@pytest.mark.parametrize("pattern", PATTERNS)
def test_a_second_run_keeps_the_name(tmp_path, pattern):
    changed = {}
    for i, name in enumerate(NAMES):
        names, _ = _runs(tmp_path / str(i), name, pattern)
        if not names[1] == names[2] == names[3]:
            changed[name] = names[1:]
    assert changed == {}


@pytest.mark.parametrize("pattern", [None, "{title}", "{artist} - {title}", "{title} - {artist}",
                                     "{title} ({year})", "{artist} {title} {year}"])
def test_a_second_run_keeps_the_name_of_music(tmp_path, pattern):
    changed = {}
    for i, name in enumerate(["Art - Song.mp3", "01 Song.mp3", "Song.mp3", "Dark - Inception.mp3",
                              "Art - Song (1999).mp3", "Inception - Dark.flac", "A - B - C.mp3"]):
        names, _ = _runs(tmp_path / str(i), name, pattern, kind="music")
        if not names[1] == names[2] == names[3]:
            changed[name] = names[1:]
    assert changed == {}


def test_music_with_tags_is_renamed_whatever_its_name_reads_as(tmp_path, monkeypatch):
    monkeypatch.setattr(library, "_mutagen_music_signals", lambda path: Signals(
        artist="Art", title="Song", medium=MediaType.MUSIC))
    monkeypatch.setattr(library, "resolve", lambda signals: SimpleNamespace(
        signals=signals, accepted=[], provider_errors=[],
        external_ids=SimpleNamespace(model_dump=lambda **_: {"musicbrainz_recording": "x"})))
    names, _ = _runs(tmp_path / "d", "01.mp3", "{title} - {artist}", kind="music")
    assert names == ["01.mp3"] + ["Song - Art.mp3"] * 3


@pytest.mark.parametrize("name, expected", [
    ("Dark (2017) 01x01.mkv", "Dark (2017) {tmdb-70523} - 01x01.mkv"),
    ("Dark.S01E01.mkv", "Dark (2017) {tmdb-70523} - 01x01.mkv"),
    ("Dark (2017) - S01E02.mkv", "Dark (2017) {tmdb-70523} - 01x02.mkv"),
])
def test_the_year_of_a_single_episode_stays(tmp_path, name, expected):
    names, results = _runs(tmp_path / "d", name, DARK)
    assert names == [name, expected, expected, expected]
    assert [r.rename_action for r in results] == ["renamed"] * 3


@pytest.mark.parametrize("pattern, name, expected", [
    ("{title} {season}X{episode}", "Dark.S01E02E03.mkv", "Dark 01X02-E03.mkv"),
    ("{title} {season}X{episode}", "Dark S10E11-E12.mkv", "Dark 10X11-E12.mkv"),
    ("{title} {season} x {episode}", "Dark.S01E02E03.mkv", "Dark 01 x 02-E03.mkv"),
    ("{title} Season {season} Episode {episode}", "Dark.S01E02E03.mkv",
     "Dark Season 01 Episode 02-E03.mkv"),
    ("{title} {season}x{episode}", "MythBusters.S2005E01E02.mkv", "MythBusters 2005x01-E02.mkv"),
    (DARK, "MythBusters.S2005E01E02.mkv", "MythBusters (2003) {tmdb-1428} - 2005x01-E02.mkv"),
])
def test_a_double_episode_of_a_pattern_is_read_back(tmp_path, pattern, name, expected):
    names, results = _runs(tmp_path / "d", name, pattern)
    assert names == [name, expected, expected, expected]
    assert [r.rename_action for r in results] == ["renamed"] * 3


@pytest.mark.parametrize("name, pattern, first, second", [
    ("[Grp] 01x02E04 {tmdb-70523}.mkv", DARK, "[Grp] () {tmdb-70523} - 01x02E04.mkv",
     "[Grp] () {tmdb-70523} () {tmdb-70523} - 01x02E04.mkv"),
    ("Inception (2010).mkv", "{title} {season}x{episode} {{tmdb-{id}}}",
     "Inception x {tmdb-27205}.mkv", "Inception x x {tmdb-27205}.mkv"),
    ("Dark.S01E02E03.mkv", "{title} E{episode}", "Dark E02-E03.mkv", "Dark E.mkv"),
    ("Dark.S01E01E02E03.mkv", "{title} {season}{episode}", "Dark 0101-E03.mkv", "Dark 0101E03.mkv"),
])
def test_a_name_that_would_change_again_is_taken_only_on_request(tmp_path, name, pattern, first, second):
    names, results = _runs(tmp_path / "d", name, pattern, count=1)
    assert names == [name, name]
    assert results[0].rename_action == "skipped-unstable"
    assert results[0].renamed_to is None
    assert results[0].note.endswith(
        f"not renamed: {name!r} would become {first!r}, and a second run would make {second!r} of it; "
        "change --rename-pattern, or use --rename-unstable")
    result = library.tag_file(library.LocalMediaFile(path=tmp_path / "d" / name, kind="video"),
                              rename=True, rename_pattern=pattern, write_nfo=False, rename_unstable=True)
    assert (result.rename_action, result.renamed_to.name) == ("renamed", first)


@pytest.mark.parametrize("name", [
    "Studio 60 Episode 02-E03.mkv", "Area 51 Episode 02-E03.mkv", "Class of 09 Episode 02-E03.mkv",
    "Class of 1999 x 02-E03.mkv",
])
def test_a_number_that_ends_a_title_is_no_season(name):
    signals = library.extract_signals(library.LocalMediaFile(path=Path(name), kind="video"), probe=False)
    assert signals.season is None


@pytest.mark.parametrize("name, pattern, expected", [
    ("Dark 01x09E10.mkv", "{title} S{season}E{episode}", "Dark S01E09-E10.mkv"),
    ("Dark 1x99E100.mkv", "{title} - s{season}e{episode}", "Dark - s01e99-E100.mkv"),
])
def test_a_second_name_that_differs_only_in_punctuation_is_taken(tmp_path, name, pattern, expected):
    names, results = _runs(tmp_path / "d", name, pattern)
    assert names == [name, expected, expected, expected]
    assert [r.rename_action for r in results] == ["renamed"] * 3


def test_the_check_reads_the_tags_of_a_file_once(tmp_path, monkeypatch):
    monkeypatch.undo()
    calls = []

    def run(command, **_):
        calls.append(command)
        return SimpleNamespace(stdout='{"format": {"tags": {}}}')

    monkeypatch.setattr(library, "resolve", _resolve)
    monkeypatch.setattr(library, "enrich", lambda ids, **_: ids)
    monkeypatch.setattr(library.shutil, "which", lambda name: "/usr/bin/ffprobe")
    monkeypatch.setattr(library.subprocess, "run", run)
    (tmp_path / "Dark.S01E01.mkv").write_text("x")
    result = library.tag_file(library.LocalMediaFile(path=tmp_path / "Dark.S01E01.mkv", kind="video"),
                              rename=True, write_nfo=False)
    assert result.rename_action == "renamed"
    assert len(calls) == 1


def test_the_command_takes_the_option(tmp_path, capsys):
    (tmp_path / "Dark.S01E02E03.mkv").write_text("x")
    cli.main(["tag-library", "--path", str(tmp_path), "--no-nfo", "--rename",
              "--rename-pattern", "{title} E{episode}", "--rename-unstable"])
    assert [p.name for p in tmp_path.glob("*.mkv")] == ["Dark E02-E03.mkv"]
