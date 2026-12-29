"""Names and moves of ``tag-library --rename``, in a temporary folder (offline)."""
import pytest

from mediavocab import MediaType
from mediavocab.models.signals import Signals

from metadatarr import library


class _Ids:
    def __init__(self, ids):
        self.ids = ids

    def model_dump(self, **kw):
        return dict(self.ids)


class _Result:
    def __init__(self, signals, ids):
        self.signals, self.external_ids = signals, _Ids(ids)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(library, "_guessit", None)
    monkeypatch.setattr(library, "_ffprobe_tags", lambda path: {})
    # a second run reads the id from the name and asks for the other ids
    monkeypatch.setattr(library, "enrich", lambda ids, **kw: _Ids({k: v for k, v in ids.model_dump().items() if v}))


def _match(monkeypatch, title, year, ids):
    """A resolve that matches and, as the real one does, keeps what the file says."""
    monkeypatch.setattr(library, "resolve", lambda signals, **kw: _Result(
        signals.model_copy(update={"title": title, "year": year}), ids))


def _file(path, data=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _videos(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*.mkv"))


def test_a_second_run_with_rename_folder_moves_nothing(tmp_path, monkeypatch):
    _file(tmp_path / "Inception 2010.mkv")
    _match(monkeypatch, "Inception", 2010, {"tmdb_movie": 27205})
    for _ in range(2):
        library.tag_library(str(tmp_path), rename=True, rename_folder=True)
    assert _videos(tmp_path) == ["Inception (2010)/Inception (2010) {tmdb-27205}.mkv"]
    library.undo_renames(str(tmp_path))
    assert _videos(tmp_path) == ["Inception 2010.mkv"]


@pytest.mark.parametrize("year, ids, names", [
    (2008, {"tmdb_tv": 1396}, ["Bad (2008) {tmdb-1396} - S01E01.mkv", "Bad (2008) {tmdb-1396} - S01E02.mkv"]),
    (None, {"tvdb": 7}, ["Bad - S01E01.mkv", "Bad - S01E02.mkv"]),
])
def test_the_name_of_an_episode_holds_its_number(tmp_path, monkeypatch, year, ids, names):
    _file(tmp_path / "Bad.S01E01.mkv", b"one")
    _file(tmp_path / "Bad.S01E02.mkv", b"two")
    _match(monkeypatch, "Bad", year, ids)
    library.tag_library(str(tmp_path), rename=True)
    assert _videos(tmp_path) == names
    assert [(tmp_path / n).read_bytes() for n in names] == [b"one", b"two"]
    again = library.tag_library(str(tmp_path), rename=True)
    assert _videos(tmp_path) == names, [r.renamed_to for r in again]
    library.undo_renames(str(tmp_path))
    assert _videos(tmp_path) == ["Bad.S01E01.mkv", "Bad.S01E02.mkv"]


def test_a_pattern_of_the_user_stays_as_it_is(tmp_path, monkeypatch):
    _file(tmp_path / "Bad.S01E01.mkv")
    _match(monkeypatch, "Bad", 2008, {"tmdb_tv": 1396})
    library.tag_library(str(tmp_path), rename=True, rename_pattern="{title} ({year})")
    assert _videos(tmp_path) == ["Bad (2008).mkv"]


def _actions(results):
    return [(r.path.name, r.rename_action) for r in results]


@pytest.mark.parametrize("folder", [False, True])
def test_a_dry_run_shows_a_collision_as_the_run_treats_it(tmp_path, monkeypatch, folder):
    for name in ("Inception 2010.mkv", "Inception.2010.mkv"):
        _file(tmp_path / name)
    _match(monkeypatch, "Inception", 2010, {"tmdb_movie": 27205})
    dry = _actions(library.tag_library(str(tmp_path), rename=True, rename_folder=folder, dry_run=True))
    real = _actions(library.tag_library(str(tmp_path), rename=True, rename_folder=folder))
    assert [a for _, a in dry] == ["would-rename", "skipped-exists"]
    assert [a for _, a in real] == ["renamed", "skipped-exists"]
    assert [n for n, _ in dry] == [n for n, _ in real]


def test_a_dry_run_sees_the_name_that_an_earlier_move_frees(tmp_path, monkeypatch):
    # "a" holds the name that "z" gets, and moves away first
    _file(tmp_path / "Inception (2010).mkv", b"old")
    _file(tmp_path / "z.mkv", b"new")
    monkeypatch.setattr(library, "resolve", lambda signals, **kw: _Result(
        Signals(title="Inception" if signals.title in ("z", "Inception") else "Other", year=2010, medium=MediaType.MOVIE),
        {"tmdb_movie": 1}))
    # the container title of "a" keeps it apart from "z", which takes its name
    monkeypatch.setattr(library, "_ffprobe_tags",
                        lambda path: {"title": "Other"} if path.read_bytes() == b"old" else {})
    monkeypatch.setattr(library, "build_rename_target", lambda *, signals, **kw: (
        "Inception (2010).mkv" if signals.title == "Inception" else "Other.mkv"))
    dry = _actions(library.tag_library(str(tmp_path), rename=True, dry_run=True))
    real = _actions(library.tag_library(str(tmp_path), rename=True))
    assert dry == [("Inception (2010).mkv", "would-rename"), ("z.mkv", "would-rename")]
    assert [a for _, a in real] == ["renamed", "renamed"]


# The tests below read names with guessit, as an install with the [tag] extra does.

_YEARS = {"dark": (2017, 70523), "naruto": (2002, 46260), "the daily show": (1996, 2224),
          "the lord of the rings - the two towers": (2002, 121), "the lord of the rings": (1978, 123),
          "mission impossible - fallout": (2018, 353081), "spider-man - homecoming": (2017, 315635)}


def _catalogue(monkeypatch, key="tmdb"):
    """A resolve that knows ``_YEARS`` and keeps what the name says, as the real one does."""
    import guessit

    def resolve(signals, **kw):
        found = _YEARS.get((signals.title or "").lower())
        if not found or (signals.year and abs(signals.year - found[0]) > 1):
            return _Result(signals, {})
        kind = "tvdb" if key == "tvdb" else (
            "tmdb_tv" if signals.medium == MediaType.EPISODIC_SERIES else "tmdb_movie")
        return _Result(signals.model_copy(update={"year": signals.year or found[0]}), {kind: found[1]})

    monkeypatch.setattr(library, "_guessit", guessit)
    monkeypatch.setattr(library, "resolve", resolve)


def _three_runs(root, files, **kw):
    """The names after three runs that agree with each other; undo gives *files* back."""
    for name in files:
        _file(root / name, name.encode())
    first = None
    for _ in range(3):
        library.tag_library(str(root), rename=True, **kw)
        first = first or _videos(root)
        assert _videos(root) == first
    library.undo_renames(str(root))
    assert _videos(root) == sorted(files)
    return first


@pytest.mark.parametrize("key, name, renamed", [
    ("tmdb", "Dark.S01E01E02.mkv", "Dark (2017) {tmdb-70523} - S01E01-E02.mkv"),
    ("tmdb", "Dark S01E03-E04.mkv", "Dark (2017) {tmdb-70523} - S01E03-E04.mkv"),
    ("tmdb", "Dark.S01E01E03.mkv", "Dark (2017) {tmdb-70523} - S01E01E03.mkv"),
    ("tmdb", "Dark.S00E01.mkv", "Dark (2017) {tmdb-70523} - S00E01.mkv"),
    ("tmdb", "The.Daily.Show.2024.03.05.mkv", "The Daily Show (1996) {tmdb-2224} - 2024-03-05.mkv"),
    ("tvdb", "Dark.S01E01.mkv", "Dark (2017) - S01E01.mkv"),
    ("tvdb", "Dark.S01E01E02.mkv", "Dark (2017) - S01E01-E02.mkv"),
    ("tvdb", "The.Daily.Show.2024.03.05.mkv", "The Daily Show (1996) - 2024-03-05.mkv"),
])
def test_an_episode_name_holds_what_the_old_one_said(tmp_path, monkeypatch, key, name, renamed):
    _catalogue(monkeypatch, key)
    assert _three_runs(tmp_path, [name]) == [renamed]


@pytest.mark.parametrize("name", [
    "[Grp] Naruto - 012 [1080p].mkv", "Dark E04.mkv", "Dark - E01-E02.mkv", "Dark Season 2.mkv",
])
def test_an_episode_without_a_number_keeps_its_name(tmp_path, monkeypatch, name):
    _catalogue(monkeypatch)
    _file(tmp_path / name)
    for dry_run in (True, False):
        [result] = library.tag_library(str(tmp_path), rename=True, rename_folder=True, dry_run=dry_run)
        assert result.rename_action == "skipped-no-number"
        assert "no episode number or date" in result.note
        assert _videos(tmp_path) == [name]
    [result] = library.tag_library(str(tmp_path), rename=True, rename_pattern="{title}")
    assert result.rename_action == "renamed"


@pytest.mark.parametrize("title, number", [
    ("The Lord of the Rings - The Two Towers", 121), ("Mission Impossible - Fallout", 353081),
    ("Spider-Man - Homecoming", 315635),
])
def test_a_second_run_keeps_a_film_title_with_a_dash(tmp_path, monkeypatch, title, number):
    _catalogue(monkeypatch)
    year = _YEARS[title.lower()][0]
    name = f"{title} ({year}) {{tmdb-{number}}}.mkv"
    _file(tmp_path / name)
    for folder, expected in ((False, name), (True, f"{title} ({year})/{name}")):
        for _ in range(2):
            library.tag_library(str(tmp_path), rename=True, rename_folder=folder)
            assert _videos(tmp_path) == [expected]


@pytest.mark.parametrize("name", [
    "[Grp] Dark (2017) - S01E01.mkv", "The.Office (2005) - S01E01.mkv", "Dark (2019) - S02E01.mkv",
])
def test_a_name_with_only_a_year_is_read_by_guessit(monkeypatch, name):
    import guessit
    monkeypatch.setattr(library, "_guessit", guessit)
    signals = library.extract_signals(library.LocalMediaFile(path=library.Path(name), kind="video"), probe=False)
    assert signals.title == guessit.guessit(name)["title"]
    assert signals.year is None


@pytest.mark.parametrize("stem", [
    "Inception 2010 {tmdb-27205}", "Inception.2010 {tmdb-27205}", "Inception (2010) [1080p] {tmdb-27205}",
    "Inception (2010) {imdb-tt1375666} {tmdb-27205}", "[Grp] Inception (2010) {tmdb-27205}",
])
def test_a_name_that_this_module_did_not_write_is_read_by_guessit(monkeypatch, stem):
    import guessit
    monkeypatch.setattr(library, "_guessit", guessit)
    signals = library.extract_signals(
        library.LocalMediaFile(path=library.Path(stem + ".mkv"), kind="video"), probe=False)
    assert (signals.title, signals.year) == ("Inception", 2010)


@pytest.mark.parametrize("name, date", [
    ("The.Daily.Show.20240306.mkv", "2024-03-06"),
    ("The Daily Show 25.03.2024.mkv", "2024-03-25"),
    ("The Daily Show 03-25-2024.mkv", "2024-03-25"),
    ("The Daily Show 05.05.2024.mkv", "2024-05-05"),
    ("The Daily Show (1996) - 25.03.2024.mkv", "2024-03-25"),
])
def test_a_date_with_one_reading_names_a_daily_episode(tmp_path, monkeypatch, name, date):
    _catalogue(monkeypatch)
    assert _three_runs(tmp_path, [name]) == [f"The Daily Show (1996) {{tmdb-2224}} - {date}.mkv"]


@pytest.mark.parametrize("name", [
    "The Daily Show 05.03.2024.mkv", "The Daily Show (1996) - 05.03.2024.mkv", "The Daily Show 03.05.2024.mkv",
    "The Daily Show 03-06-24.mkv", "The Daily Show 24.03.07.mkv",
])
def test_a_date_with_two_readings_names_nothing(tmp_path, monkeypatch, name):
    _catalogue(monkeypatch)
    _file(tmp_path / name)
    [result] = library.tag_library(str(tmp_path), rename=True)
    assert result.rename_action == "skipped-no-number"
    assert _videos(tmp_path) == [name]


@pytest.mark.parametrize("pattern, renamed", [
    (None, "MythBusters (2003) {tmdb-1428} - S2005E01.mkv"),
    ("{title} S{season}E{episode}", "MythBusters S2005E01.mkv"),
])
def test_a_season_with_a_marker_of_its_own_can_be_a_year(tmp_path, monkeypatch, pattern, renamed):
    _catalogue(monkeypatch)
    monkeypatch.setitem(_YEARS, "mythbusters", (2003, 1428))
    _file(tmp_path / "MythBusters.S2005E01.mkv")
    [result] = library.tag_library(str(tmp_path), rename=True, rename_pattern=pattern)
    assert result.renamed_to.name == renamed
    nfo = result.renamed_to.with_suffix(".nfo").read_text()
    assert "<season>2005</season>" in nfo and "<episode>1</episode>" in nfo


@pytest.mark.parametrize("stem", [
    "[Grp] Blade Runner 2049 (2017) {tmdb-335984}", "[Grp] Blade Runner 2049 (2017)",
])
def test_a_year_is_not_a_season(tmp_path, monkeypatch, stem):
    _catalogue(monkeypatch)
    _file(tmp_path / f"{stem}.mkv")
    library.tag_library(str(tmp_path), rename=True)
    [left] = _videos(tmp_path)
    assert "S2017" not in left and "2049" in left


@pytest.mark.parametrize("folder", [
    "Inception (2010) {tmdb-27205}", "inception (2010)", "INCEPTION (2010) [tmdbid-27205]",
])
def test_the_folder_of_the_film_is_its_own(tmp_path, monkeypatch, folder):
    _match(monkeypatch, "Inception", 2010, {"tmdb_movie": 27205})
    assert _three_runs(tmp_path, [f"{folder}/Inception.2010.mkv"], rename_folder=True) == [
        f"{folder}/Inception (2010) {{tmdb-27205}}.mkv"]


def test_the_folder_of_another_id_is_not_its_own(tmp_path, monkeypatch):
    _file(tmp_path / "Inception (2010) {tmdb-1}" / "Inception.2010.mkv")
    monkeypatch.setattr(library, "_embedded_ids_from_tags", lambda *a, **kw: None)
    monkeypatch.setattr(library, "extract_embedded_ids", lambda *a, **kw: None)
    _match(monkeypatch, "Inception", 2010, {"tmdb_movie": 27205})
    library.tag_library(str(tmp_path), rename=True, rename_folder=True)
    assert _videos(tmp_path) == [
        "Inception (2010) {tmdb-1}/Inception (2010)/Inception (2010) {tmdb-27205}.mkv"]
