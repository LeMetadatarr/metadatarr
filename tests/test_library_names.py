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
        Signals(title="Inception" if signals.title == "z" else "Other", year=2010, medium=MediaType.MOVIE),
        {"tmdb_movie": 1}))
    monkeypatch.setattr(library, "build_rename_target", lambda *, signals, **kw: (
        "Inception (2010).mkv" if signals.title == "Inception" else "Other.mkv"))
    dry = _actions(library.tag_library(str(tmp_path), rename=True, dry_run=True))
    real = _actions(library.tag_library(str(tmp_path), rename=True))
    assert dry == [("Inception (2010).mkv", "would-rename"), ("z.mkv", "would-rename")]
    assert [a for _, a in real] == ["renamed", "renamed"]
