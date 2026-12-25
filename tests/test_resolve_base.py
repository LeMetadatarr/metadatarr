"""Resolver registry and consolidation."""
import runpy
from pathlib import Path
from typing import Optional

import pytest

from metadatarr.resolve import (
    ExternalIds,
    MediaType,
    MetadataProvider,
    ProviderMatch,
    Signals,
    active_providers,
    all_providers,
    consolidate,
    register,
)
from metadatarr.resolve import ResolutionConflict  # noqa: F401


class _StubProvider(MetadataProvider):
    name = "stub_movie"
    media = {MediaType.MOVIE}

    def __init__(self, available: bool = True, match: Optional[ProviderMatch] = None):
        self._available = available
        self._match = match

    def is_available(self) -> bool:
        return self._available

    def lookup(self, signals: Signals) -> Optional[ProviderMatch]:
        return self._match


def test_register_and_query():
    p = _StubProvider()
    register(p)
    assert "stub_movie" in all_providers()
    assert any(x.name == "stub_movie" for x in active_providers(medium=MediaType.MOVIE))


def test_unavailable_provider_filtered_out():
    register(_StubProvider(available=False))
    assert all(x.is_available() for x in active_providers())


def test_consolidate_accepts_matching():
    local = Signals(title="Inception", year=2010, medium=MediaType.MOVIE)
    match = ProviderMatch(
        provider="stub",
        confidence=0.9,
        signals=Signals(title="Inception", year=2010, medium=MediaType.MOVIE),
        external_ids=ExternalIds(tmdb_movie=27205),
    )
    result = consolidate([match], local=local)
    assert result.accepted == [match]
    assert result.dropped == []
    assert result.external_ids.tmdb_movie == 27205


def test_consolidate_anchors_on_highest_confidence():
    """Stronger match wins regardless of input order."""
    local = Signals(title="The Matrix", medium=MediaType.MOVIE)
    weak = ProviderMatch(
        provider="weak",
        confidence=0.3,
        signals=Signals(title="The Matrix", year=2003, medium=MediaType.MOVIE),
        external_ids=ExternalIds(tmdb_movie=999),
    )
    strong = ProviderMatch(
        provider="strong",
        confidence=0.95,
        signals=Signals(title="The Matrix", year=1999, medium=MediaType.MOVIE),
        external_ids=ExternalIds(tmdb_movie=603),
    )
    # Pass weak first; consolidate should still pick strong as the anchor.
    result = consolidate([weak, strong], local=local)
    assert strong in result.accepted
    assert weak in result.dropped
    # Strong's external ids — not weak's — populate the merged result.
    assert result.external_ids.tmdb_movie == 603


def test_consolidate_emits_conflict_diagnostics_local():
    local = Signals(title="Inception", year=2010, medium=MediaType.MOVIE)
    bad = ProviderMatch(
        provider="prov_b",
        confidence=0.5,
        signals=Signals(title="Inception", year=2020, medium=MediaType.MOVIE),
    )
    result = consolidate([bad], local=local)
    assert len(result.conflicts) == 1
    c = result.conflicts[0]
    assert c.provider == "prov_b"
    assert c.against == "local"
    assert any(f.signal == "year" for f in c.fields)


def test_consolidate_emits_conflict_diagnostics_against_anchor():
    """When conflict surfaces only after an anchor was accepted, the
    diagnostic names that anchor instead of "local"."""
    local = Signals(title="Inception", medium=MediaType.MOVIE)
    anchor = ProviderMatch(
        provider="prov_a",
        confidence=0.9,
        signals=Signals(title="Inception", year=2010, medium=MediaType.MOVIE),
    )
    later = ProviderMatch(
        provider="prov_b",
        confidence=0.5,
        signals=Signals(title="Inception", year=2020, medium=MediaType.MOVIE),
    )
    result = consolidate([anchor, later], local=local)
    drop_diag = [c for c in result.conflicts if c.provider == "prov_b"]
    assert drop_diag and drop_diag[0].against == "prov_a"


def _vote(provider, confidence, imdb, **extra):
    return ProviderMatch(
        provider=provider,
        confidence=confidence,
        signals=Signals(title="Inception", year=2010, medium=MediaType.MOVIE),
        external_ids=ExternalIds(imdb=imdb, extra=extra),
    )


def test_consolidate_reports_an_id_that_two_providers_give_differently():
    local = Signals(title="Inception", medium=MediaType.MOVIE)
    result = consolidate([
        _vote("prov_a", 0.9, "tt0000001", bandcamp_album_id="1", title_native="A"),
        _vote("prov_b", 0.5, "tt0000002", bandcamp_album_id="2", title_native="B"),
    ], local=local)
    assert result.external_ids.imdb == "tt0000001"
    assert result.external_ids.extra["bandcamp_album_id"] == "1"
    assert result.signals is not None and not result.dropped
    assert [m.provider for m in result.accepted] == ["prov_a", "prov_b"]
    [diag] = result.conflicts
    assert (diag.provider, diag.against) == ("prov_b", "prov_a")
    assert {(f.signal, f.ours, f.theirs) for f in diag.fields} == {
        ("external_ids[imdb]", "tt0000001", "tt0000002"),
        ("external_ids[bandcamp_album_id]", "1", "2"),
    }


def test_consolidate_reports_no_id_conflict_within_one_provider():
    local = Signals(title="Inception", medium=MediaType.MOVIE)
    result = consolidate([
        _vote("prov_a", 0.9, "tt0000001"),
        _vote("prov_b", 0.8, "tt0000001"),
        _vote("prov_a", 0.5, "tt0000002"),
        _vote("prov_b", 0.4, "tt0000003"),
    ], local=local)
    assert result.conflicts == []


def test_external_ids_merge_first_writer_wins_extra():
    """`extra` keys from the higher-precedence source survive a later merge."""
    strong = ExternalIds(extra={"k": "from-strong"})
    weak = ExternalIds(extra={"k": "from-weak", "other": "v"})
    out = strong.merge(weak)
    assert out.extra["k"] == "from-strong"
    assert out.extra["other"] == "v"


def test_consolidate_drops_conflict_with_local():
    local = Signals(title="Inception", year=2010, medium=MediaType.MOVIE)
    bad = ProviderMatch(
        provider="stub",
        confidence=0.9,
        signals=Signals(title="Interstellar", year=2014, medium=MediaType.MOVIE),
        external_ids=ExternalIds(tmdb_movie=157336),
    )
    result = consolidate([bad], local=local)
    assert result.accepted == []
    assert result.dropped == [bad]
    assert result.external_ids.tmdb_movie is None


def _id_votes(*external_ids):
    """One movie match for each ``ExternalIds``, the first with the most confidence."""
    matches = [ProviderMatch(provider=f"prov_{name}", confidence=0.9 - 0.1 * i,
                             signals=Signals(title="Inception", medium=MediaType.MOVIE),
                             external_ids=ids)
               for i, (name, ids) in enumerate(zip("abc", external_ids))]
    return consolidate(matches, local=Signals(title="Inception", medium=MediaType.MOVIE))


def _id_entries(result):
    return [(c.provider, c.against, f.signal, f.ours, f.theirs)
            for c in result.conflicts for f in c.fields]


@pytest.mark.parametrize("first, second", [("tt0000001", "n/a"), ("n/a", "tt0000001")])
def test_a_placeholder_in_a_typed_field_is_no_id(first, second):
    result = _id_votes(ExternalIds(imdb=first), ExternalIds(imdb=second))

    assert result.external_ids.imdb == first
    assert _id_entries(result) == []


@pytest.mark.parametrize("first, second", [
    (ExternalIds(imdb="tt0000001"), ExternalIds(imdb=" TT0000001 ")),
    (ExternalIds(wikidata="Q1"), ExternalIds(wikidata="q1")),
    (ExternalIds(extra={"bandcamp_album_id": "Ab"}), ExternalIds(extra={"bandcamp_album_id": " Ab "})),
])
def test_case_and_outer_spaces_make_no_id_conflict(first, second):
    assert _id_entries(_id_votes(first, second)) == []


@pytest.mark.parametrize("extra, typed, entries", [
    ("5", 5, []),
    ("6", 5, [("prov_b", "prov_a", "external_ids[tvdb]", "6", "5")]),
])
def test_tvdb_id_and_tvdb_are_one_kind(extra, typed, entries):
    result = _id_votes(ExternalIds(extra={"tvdb_id": extra}), ExternalIds(tvdb=typed))
    # the typed field holds what the result holds
    held = str(result.external_ids.tvdb)

    assert _id_entries(result) == ([] if not entries else
                                   [("prov_a", "prov_b", "external_ids[tvdb]", held, extra)])


def test_an_id_conflict_names_the_value_that_the_typed_field_holds():
    result = _id_votes(ExternalIds(extra={"mal_id": "1"}), ExternalIds(mal_id=2))

    assert result.external_ids.mal_id == 2
    assert _id_entries(result) == [("prov_a", "prov_b", "external_ids[mal_id]", "2", "1")]


def test_an_id_conflict_after_a_blank_value_names_the_blank():
    result = _id_votes(*(ExternalIds(extra={"bandcamp_album_id": v}) for v in ("", "2", "3")))

    assert result.external_ids.extra["bandcamp_album_id"] == ""
    assert _id_entries(result) == [
        ("prov_b", "prov_a", "external_ids[bandcamp_album_id]", "", "2"),
        ("prov_c", "prov_a", "external_ids[bandcamp_album_id]", "", "3"),
    ]


def test_the_merge_example_counts_dropped_matches_and_conflicts_apart(capsys):
    example = Path(__file__).parent.parent / "examples" / "resolve_artist_merge.py"
    show = runpy.run_path(str(example))["_print_merge_attribution"]
    result = _id_votes(ExternalIds(imdb="tt0000001"), ExternalIds(imdb="tt0000002"))

    show([], result)

    out = capsys.readouterr().out
    assert "matches dropped: 0\n" in out and "conflicts: 1\n" in out


def _by_provider(*votes):
    """Entries for ``(provider, ExternalIds)`` votes, the first with the most confidence."""
    matches = [ProviderMatch(provider=name, confidence=0.9 - 0.1 * i,
                             signals=Signals(title="Inception", medium=MediaType.MOVIE),
                             external_ids=ids)
               for i, (name, ids) in enumerate(votes)]
    return _id_entries(consolidate(matches, local=Signals(title="Inception",
                                                          medium=MediaType.MOVIE)))


def test_an_id_of_a_later_candidate_that_stays_is_still_disputed():
    b, c = (ExternalIds(imdb="tt0000002") for _ in "bc")

    entries = _by_provider(("a", ExternalIds()), ("a", ExternalIds(imdb="tt0000001")),
                           ("b", b), ("c", c))

    assert entries == [(p, "a", "external_ids[imdb]", "tt0000001", "tt0000002") for p in "bc"]


def test_a_provider_is_judged_by_its_first_match_that_gives_the_kind():
    entries = _by_provider(("a", ExternalIds(imdb="tt0000001")), ("b", ExternalIds()),
                           ("b", ExternalIds(imdb="tt0000002")), ("b", ExternalIds(imdb="tt0000003")))

    assert entries == [("b", "a", "external_ids[imdb]", "tt0000001", "tt0000002")]


def test_an_id_conflict_names_a_provider_that_gave_the_blank():
    blank = ExternalIds(extra={"bandcamp_album_id": ""})

    entries = _by_provider(("a", ExternalIds()), ("b", blank),
                           ("c", ExternalIds(extra={"bandcamp_album_id": "1"})),
                           ("d", ExternalIds(extra={"bandcamp_album_id": "2"})))

    assert [(p, against) for p, against, *_ in entries] == [("c", "b"), ("d", "b")]


@pytest.mark.parametrize("kind", ["youtube_channel_id", "spotify_album_id", "spotify_uri"])
def test_a_case_that_means_something_makes_an_id_conflict(kind):
    result = _id_votes(ExternalIds(extra={kind: "aB"}), ExternalIds(extra={kind: "Ab"}))

    assert len(_id_entries(result)) == 1


def test_tvmaze_id_and_tvmaze_are_one_kind():
    result = _id_votes(ExternalIds(tvmaze=1), ExternalIds(extra={"tvmaze_id": "2"}))

    assert _id_entries(result) == [("prov_b", "prov_a", "external_ids[tvmaze]", "1", "2")]


def test_a_typed_placeholder_does_not_hide_the_alias_of_the_same_match():
    result = _id_votes(ExternalIds(tvdb=0, extra={"tvdb_id": "5"}), ExternalIds(tvdb=6))

    assert _id_entries(result) == [("prov_b", "prov_a", "external_ids[tvdb]", "5", "6")]
