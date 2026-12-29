"""Step 8 — write your own provider.

A provider that wraps an optional third-party client subclasses
``ScraperBackedProvider``: set ``client_factory``, implement ``_lookup``,
declare your three routing axes (``media``, ``playback_type``,
``genre_filter``), and call ``register()``. The base class owns the import
guard, ``is_available``, the availability check and the medium check, so you
write only the lookup itself. The resolver picks the provider up on the next call.

The appendix at the bottom shows the fully manual form (raw
``MetadataProvider``), which stays supported for providers without an
optional client.
"""
from typing import ClassVar, Optional, Set

from mediavocab import (
    MediaType, PlaybackType, Signals, ExternalIds,
)
from metadatarr.resolve import resolve
from metadatarr.resolve.base import (
    MetadataProvider, ProviderMatch, ScraperBackedProvider, register,
)


class _CatalogueClient:
    """Stands in for an optional third-party client library.

    A real client would hit an HTTP API and parse the response; this one
    reads an in-memory table. The provider code stays the same.
    """

    _CATALOGUE = {
        "inception":    {"imdb": "tt1375666", "tmdb_movie": 27205, "year": 2010},
        "blade runner": {"imdb": "tt0083658", "tmdb_movie": 78,    "year": 1982},
    }

    def search(self, title: str) -> Optional[dict]:
        return self._CATALOGUE.get(title.lower())


def _build_match(provider_name: str, signals: Signals, hit: dict) -> ProviderMatch:
    return ProviderMatch(
        provider=provider_name,
        confidence=0.95,                  # local data — high confidence
        signals=Signals(
            title=signals.title,
            year=hit["year"],
            medium=MediaType.MOVIE,
        ),
        external_ids=ExternalIds(
            imdb=hit["imdb"],
            tmdb_movie=hit["tmdb_movie"],
        ),
    )


class _LocalCatalogue(ScraperBackedProvider):
    """Toy scraper-backed provider.

    ``client_factory`` imports and builds the client inside itself, so an
    import error surfaces where the base class can trap it. ``_lookup`` uses
    ``self._client``; the base ``lookup`` never calls it when the client is
    unavailable.
    """

    name: ClassVar[str] = "local_catalogue"
    media: ClassVar[Set[MediaType]] = {MediaType.MOVIE}
    playback_type: ClassVar[Set[PlaybackType]] = {PlaybackType.VIDEO}

    @staticmethod
    def _make_client() -> _CatalogueClient:
        return _CatalogueClient()

    client_factory = _make_client

    def _lookup(self, signals: Signals) -> Optional[ProviderMatch]:
        if not signals.title:
            return None
        hit = self._client.search(signals.title)
        if hit is None:
            return None
        return _build_match(self.name, signals, hit)


class _ManualCatalogue(MetadataProvider):
    """Appendix — the fully manual form, for providers with no optional client.

    Same routing axes and never-raise contract. You own ``is_available`` and
    the availability and medium checks inside ``lookup`` yourself.
    """

    name: ClassVar[str] = "manual_catalogue"
    media: ClassVar[Set[MediaType]] = {MediaType.MOVIE}
    playback_type: ClassVar[Set[PlaybackType]] = {PlaybackType.VIDEO}

    def __init__(self) -> None:
        self._client = _CatalogueClient()

    def is_available(self) -> bool:
        return True

    def lookup(self, signals: Signals) -> Optional[ProviderMatch]:
        if not signals.title or not self.is_available():
            return None
        if signals.medium and signals.medium not in self.media:
            return None
        hit = self._client.search(signals.title)
        if hit is None:
            return None
        return _build_match(self.name, signals, hit)


def main() -> None:
    register(_LocalCatalogue())

    result = resolve(Signals(title="Inception", year=2010,
                             medium=MediaType.MOVIE,
                             playback_type=PlaybackType.VIDEO))

    print("Accepted matches (highest confidence first):")
    for m in result.accepted:
        print(f"  ✓ {m.provider:<18} confidence={m.confidence:.2f}")

    print(f"\nMerged ids:")
    print(f"  imdb       = {result.external_ids.imdb}")
    print(f"  tmdb_movie = {result.external_ids.tmdb_movie}")


if __name__ == "__main__":
    main()
