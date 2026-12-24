"""The ids of the pymal package reach the resolver as mediavocab ids. The stand-in
for the package answers with its own dataclass, as pymal does."""
import sys
from dataclasses import dataclass, field
from types import ModuleType, SimpleNamespace
from typing import Dict, Optional

import pytest
from mediavocab import MediaType, Signals
from mediavocab.models import ExternalIds
from mediavocab.taxonomy import GENRE_ANIME, GENRE_MANGA

from metadatarr.resolve.providers.pymal_anime import PymalAnimeProvider
from metadatarr.resolve.providers.pymal_manga import PymalMangaProvider


@dataclass
class PymalIds:
    """The fields of ``pymal.models.ExternalIds``."""

    mal_id: Optional[int] = None
    anilist_id: Optional[int] = None
    anidb_id: Optional[int] = None
    imdb: Optional[str] = None
    tmdb_tv: Optional[int] = None
    tvdb: Optional[int] = None
    extra: Dict[str, str] = field(default_factory=dict)


# the ARM service maps anime: its MyAnimeList id 1 is the anime Cowboy Bebop
BEBOP = dict(mal_id=1, anilist_id=1, anidb_id=23, imdb="tt0213338", tmdb_tv=30991,
             tvdb=76885, extra={"kitsu": "1"})


@pytest.fixture(autouse=True)
def pymal(monkeypatch):
    package, arm = ModuleType("pymal"), ModuleType("pymal.arm")
    arm.get_ids = lambda mal_id: {"myanimelist": mal_id}
    arm.enrich_external_ids = lambda ids: {"myanimelist": 1}
    arm.to_external_ids = lambda data: PymalIds(**BEBOP) if data else PymalIds()
    package.arm = arm
    package.search_anime = lambda title: [SimpleNamespace(mal_id=1, title="Cowboy Bebop", members=None)]
    package.search_manga = lambda title: [SimpleNamespace(mal_id=1, title="Monster", members=None)]
    monkeypatch.setitem(sys.modules, "pymal", package)
    monkeypatch.setitem(sys.modules, "pymal.arm", arm)
    return package


@pytest.mark.xfail(strict=True, raises=AttributeError, reason="metadatarr#182")
def test_an_anime_match_has_the_ids_of_arm():
    signals = Signals(title="Cowboy Bebop", medium=MediaType.EPISODIC_SERIES, content_genres=[GENRE_ANIME])
    [match] = PymalAnimeProvider().lookup_candidates(signals)
    assert match.external_ids == ExternalIds(**BEBOP)


@pytest.mark.xfail(strict=True, raises=AttributeError, reason="metadatarr#182")
def test_anime_enrich_adds_the_ids_of_arm_to_the_given_ids():
    ids = PymalAnimeProvider().enrich(ExternalIds(mal_id=1, wikidata="Q1"))
    assert ids == ExternalIds(**BEBOP, wikidata="Q1")


@pytest.mark.xfail(strict=True, raises=AttributeError, reason="metadatarr#182")
def test_a_manga_match_does_not_take_the_ids_of_an_anime():
    signals = Signals(title="Monster", medium=MediaType.COMIC, content_genres=[GENRE_MANGA])
    [match] = PymalMangaProvider().lookup_candidates(signals)
    assert match.external_ids == ExternalIds(mal_id=1)


@pytest.mark.xfail(strict=True, raises=AttributeError, reason="metadatarr#182")
def test_manga_enrich_does_not_take_the_ids_of_an_anime():
    assert PymalMangaProvider().enrich(ExternalIds(mal_id=1)) is None
