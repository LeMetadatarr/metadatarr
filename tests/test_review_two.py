# SPDX-License-Identifier: Apache-2.0
"""Renames of a double episode are stable and a gone file gets no .nfo."""
import os
from types import SimpleNamespace

import pytest
from mediavocab import MediaType
from mediavocab.models import ExternalIds
from mediavocab.models.signals import Signals

from metadatarr import library
from metadatarr.resolve.base import MetadataProvider, ProviderMatch


def resolve_to(monkeypatch, ids, **fields):
    """A resolver that agrees with the parsed name, apart from *fields*."""
    monkeypatch.setattr(library, "resolve", lambda signals, *, max_workers=8: SimpleNamespace(
        signals=signals.model_copy(update=fields), external_ids=ids))
    monkeypatch.setattr(library, "enrich", lambda seed, *, medium=None: seed)


def renames(path, pattern):
    """The names of *path* over three runs."""
    names = []
    for _ in range(3):
        result = library.tag_file(library.LocalMediaFile(path=path, kind="video"), write_nfo=False,
                                  rename=True, rename_pattern=pattern)
        path = result.renamed_to or path
        names.append(path.name)
    assert path.exists()
    return names


@pytest.mark.parametrize("source, pattern, renamed", [
    ("Dark.S01E02E03.mkv", "{title} {season}x{episode}", "Dark 01x02-E03.mkv"),
    ("Dark.S01E02E04.mkv", "{title} {season}x{episode}", "Dark 01x02E04.mkv"),
    ("Dark.S01E02E03.mkv", "{title} {{tmdb-{id}}} {season}x{episode}", "Dark {tmdb-70523} 01x02-E03.mkv"),
    ("Dark.S01E02E03.mkv", "{title} ({year}) {{tmdb-{id}}} - {season}x{episode}",
     "Dark (2017) {tmdb-70523} - 01x02-E03.mkv"),
    ("Dark.S01E02E04.mkv", "{title} ({year}) {season}x{episode}", "Dark (2017) 01x02E04.mkv"),
    ("Dark.S01E100E101.mkv", "{title} [{season}x{episode}]", "Dark [01x100-E101].mkv")])
def test_a_double_episode_keeps_its_name_over_three_runs(tmp_path, monkeypatch, source, pattern, renamed):
    resolve_to(monkeypatch, ExternalIds(tmdb_tv=70523), title="Dark", year=2017)
    path = tmp_path / source
    path.write_bytes(b"")
    assert renames(path, pattern) == [renamed] * 3


@pytest.mark.parametrize("name", [
    "Dark (2017) 01x02-E03.mkv", "Dark.2017.01x02-E03.1080p.mkv", "Dark (US) 01x02-E03.mkv",
    "[Grp] Dark 01x02-E03 [1080p].mkv", "www.site.com - Dark 01x02-E03.mkv", "Dark - Season 1 - 01x02-E03.mkv",
    "Dark 01x02E04.mkv"])
def test_the_title_of_a_double_episode_name_is_the_show(tmp_path, name):
    signals = library.extract_signals(library.LocalMediaFile(path=tmp_path / name, kind="video"), probe=False)
    assert (signals.title, signals.season, signals.episode, signals.medium) == (
        "Dark", 1, 2, MediaType.EPISODIC_SERIES)


@pytest.mark.parametrize("name", ["Inception 4x100E05.mkv", "Inception 2010 12x36E02.mkv"])
def test_numbers_that_do_not_count_up_are_no_double_episode(tmp_path, name):
    signals = library.extract_signals(library.LocalMediaFile(path=tmp_path / name, kind="video"), probe=False)
    assert signals.medium == MediaType.MOVIE


# -- gone files and dead links -------------------------------------------------

def test_a_file_that_is_gone_before_its_turn_gets_no_nfo(tmp_path, monkeypatch):
    resolve_to(monkeypatch, ExternalIds(imdb="tt1375666"), title="Inception")
    path = tmp_path / "Inception (2010).mkv"

    result = library.tag_file(library.LocalMediaFile(path=path, kind="video"))

    assert (result.action, result.note) == ("skipped", "the file is gone")
    assert not list(tmp_path.iterdir())


def test_a_dead_link_is_renamed_and_gets_its_nfo(tmp_path, monkeypatch):
    resolve_to(monkeypatch, ExternalIds(tmdb_movie=27205), title="Inception", year=2010)
    path = tmp_path / "inception.2010.mkv"
    path.symlink_to(tmp_path / "unmounted" / "inception.mkv")

    result = library.tag_file(library.LocalMediaFile(path=path, kind="video"), rename=True)

    renamed = tmp_path / "Inception (2010) {tmdb-27205}.mkv"
    assert (result.action, result.rename_action) == ("wrote", "renamed")
    assert os.path.islink(renamed) and renamed.with_suffix(".nfo").exists()


# -- the year of the file name -------------------------------------------------

def one_provider(monkeypatch, name, title, year):
    """The real ``resolve`` and ``consolidate`` over one provider that knows one show."""
    class Show(MetadataProvider):
        media = {MediaType.EPISODIC_SERIES}

        def is_available(self):
            return True

        def lookup(self, signals):
            return ProviderMatch(provider=self.name, confidence=0.9, external_ids=ExternalIds(tmdb_tv=456),
                                 signals=Signals(title=title, year=year, medium=MediaType.EPISODIC_SERIES))

    Show.name = name  # lookups are cached by provider name
    provider = Show()
    monkeypatch.setattr("metadatarr.resolve.base.active_providers", lambda medium=None: [provider])
    monkeypatch.setattr(library, "enrich", lambda seed, *, medium=None: seed)


@pytest.mark.parametrize("name, title, first_year", [
    ("The Simpsons 2010 21x09-E10.mkv", "The Simpsons", 1989),
    ("The Simpsons 21x09-E10 (2010) 1080p.mkv", "The Simpsons", 1989),
    ("MythBusters 1x02-E03 2006.mkv", "MythBusters", 2003),
    ("Dark 01x02-E03 (2019) 1080p.mkv", "Dark", 2017),
    ("Dark (2017) 01x02-E03.mkv", "Dark", 2017)])
def test_the_air_year_in_a_double_episode_name_does_not_drop_the_show(tmp_path, monkeypatch, name, title, first_year):
    one_provider(monkeypatch, f"show-{name}", title, first_year)
    path = tmp_path / name
    path.write_bytes(b"")

    result = library.tag_file(library.LocalMediaFile(path=path, kind="video"), write_nfo=False)

    assert result.matched and result.external_ids == {"tmdb_tv": 456}


def test_the_year_of_a_renamed_double_episode_stays_over_three_runs(tmp_path, monkeypatch):
    one_provider(monkeypatch, "show-three-runs", "Dark", 2017)
    path = tmp_path / "Dark.S01E02E03.mkv"
    path.write_bytes(b"")
    pattern = "{title} ({year}) {{tmdb-{id}}} - {season}x{episode}"
    assert renames(path, pattern) == ["Dark (2017) {tmdb-456} - 01x02-E03.mkv"] * 3


@pytest.mark.parametrize("name", ["01x02E04.mkv", "01x02E04 {tmdb-70523}.mkv"])
def test_a_name_that_is_only_a_double_number_gets_its_nfo(tmp_path, monkeypatch, name):
    resolve_to(monkeypatch, ExternalIds())
    path = tmp_path / name
    path.write_bytes(b"")

    result = library.tag_file(library.LocalMediaFile(path=path, kind="video"))

    assert result.action == "wrote" and result.nfo_path.exists()


def test_two_years_in_a_double_episode_name_write_no_list(tmp_path, monkeypatch):
    resolve_to(monkeypatch, ExternalIds())
    path = tmp_path / "Dark (2017) {tmdb-70523} - 01x02-E03 (2019).mkv"
    path.write_bytes(b"")

    result = library.tag_file(library.LocalMediaFile(path=path, kind="video"), write_nfo=False,
                              rename=True, rename_pattern="{title} ({year}) {season}x{episode}")

    assert result.renamed_to.name == "Dark () 01x02-E03.mkv"


@pytest.mark.parametrize("source, names", [
    ("4x04E10 {tmdb-70523}.mkv", ["4x04E10 () {tmdb-70523} - 04x04E10.mkv"] * 3),
    # with a year and an id it is the name of a film first; the numbers come at the second run
    ("12x12E14 (2015) {tmdb-70523}.mkv", ["12x12E14 (2015) {tmdb-70523} - x.mkv"]
     + ["12x12E14 (2015) {tmdb-70523} - 12x12E14.mkv"] * 2)])
def test_a_name_that_starts_with_the_number_keeps_its_title_over_three_runs(tmp_path, monkeypatch, source, names):
    resolve_to(monkeypatch, ExternalIds())
    path = tmp_path / source
    path.write_bytes(b"")
    assert renames(path, "{title} ({year}) {{tmdb-{id}}} - {season}x{episode}") == names
