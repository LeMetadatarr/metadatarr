"""pymal manga provider — direct MyAnimeList scraper.

Provides title search for manga returning ``mal_id``,
and ``enrich_full()`` fetching the full detail page with entity relations
populated (``mal_person_id`` for authors). The ids of other sites are not
available: the ARM service maps anime only, and MyAnimeList numbers anime and
manga separately.
"""
from __future__ import annotations

from typing import List, Optional

from mediavocab import MediaType, PlaybackType
from mediavocab.models import ExternalIds
from mediavocab.models.signals import Signals
from mediavocab.taxonomy import GENRE_MANGA
from metadatarr.resolve.base import ProviderMatch, ScraperBackedProvider, register
from metadatarr.resolve.providers._pymal_common import (
    LOG,
    _pymal_client_factory,
    _manga_card_to_match,
    _relations_from_manga,
)
from metadatarr.transport import report_failure


class PymalMangaProvider(ScraperBackedProvider):
    name = "pymal_manga"
    media = {MediaType.COMIC}
    playback_type = {PlaybackType.PAGED}
    genre_filter = {GENRE_MANGA}
    client_factory = staticmethod(_pymal_client_factory)

    def _lookup(self, signals: Signals) -> Optional[ProviderMatch]:
        if not signals.title or not self.matches(signals):
            return None
        try:
            results = self._client.search_manga(signals.title)
        except Exception as exc:
            report_failure(exc)
            LOG.warning("pymal_manga search failed: %s", exc)
            return None
        if not results:
            return None
        return _manga_card_to_match(results[0])

    def lookup_candidates(self, signals: Signals) -> List[ProviderMatch]:
        if not signals.title or not self.matches(signals):
            return []
        import pymal as _pymal
        results = _pymal.search_manga(signals.title)
        top = sorted(results[:10], key=lambda c: c.members or 0, reverse=True)[:5]
        return [_manga_card_to_match(c) for c in top]

    def enrich_full(self, mal_id: int) -> Optional[ProviderMatch]:
        try:
            import pymal as _pymal
            manga = _pymal.get_manga(mal_id)
        except Exception as exc:
            report_failure(exc)
            LOG.warning("pymal_manga enrich_full failed: %s", exc)
            return None

        extra: dict = {}
        if manga.english_title:
            extra["title_english"] = manga.english_title
        if manga.japanese_title:
            extra["title_japanese"] = manga.japanese_title

        base_ids = ExternalIds(mal_id=mal_id, extra=extra)

        return ProviderMatch(
            provider=self.name,
            confidence=0.95,
            signals=Signals(
                title=manga.title,
                medium=MediaType.COMIC,
                content_genres=[GENRE_MANGA],
            ),
            external_ids=base_ids,
            relations=_relations_from_manga(manga),
        )


register(PymalMangaProvider())
