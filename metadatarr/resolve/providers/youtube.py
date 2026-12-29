"""YouTube (regular, non-music) metadata provider via :mod:`tutubo`.

**Conceptual scope.** YouTube is a hosting platform, not a metadata
catalog. A YouTube ``video_id`` identifies *one upload*, not a song / film
/ show — the same work has thousands of uploads, none authoritative.
Treating ``video_id`` as a music-track id would be a category error.

This provider is therefore intentionally narrow:

- It only emits :class:`MediaType`-aware matches for content that's
  **original to YouTube** — channels, vlogs, video essays, original-to-YT
  podcasts, etc. — and even then it never claims ``MediaType.MUSIC``.
- It surfaces ``youtube_video_id`` (the upload) and
  ``youtube_channel_id`` (the channel that uploaded it).
- It emits :class:`EntityRole.CHANNEL` relations, never ``ARTIST`` or
  ``ALBUM``. A channel is not an artist.

For music — including matches that *happen* to live on YouTube — use the
separate ``youtube_music`` provider, which keys off YT Music's proper
artist / album ``browseId`` entity records.
"""
from __future__ import annotations

import logging
import re
from typing import Optional

from tutubo import Category, classify_video, search_yt

from metadatarr.resolve.base import MetadataProvider, ProviderMatch, register
from metadatarr.resolve.entities import EntityRole, ProviderEntity
from mediavocab.models import ExternalIds
from mediavocab import MediaType
from mediavocab.models.signals import Signals
from metadatarr.transport import report_failure

LOG = logging.getLogger("metadatarr.resolve.providers.youtube")

# classify_video gives 0.6 or less to a kind that it guesses from the duration
# alone or by default, and more to one that the text of the video states.
_STATED_KIND = 0.65
_NOT_A_FILM = re.compile(r"\b(compilation|trailer|teaser)\b", re.I)

_MUSIC_CATEGORIES = {Category.MUSIC_AUDIO, Category.MUSIC_VIDEO, Category.CONCERT}


class YouTubeProvider(MetadataProvider):
    """Regular YouTube — channel + upload identifiers only.

    Skips ``MediaType.MUSIC`` lookups entirely; those go through the
    ``youtube_music`` provider.
    """

    name = "youtube"
    media = {MediaType.MOVIE, MediaType.EPISODIC_SERIES, MediaType.PODCAST, MediaType.GENERIC}
    # YouTube hosts both video and audio (podcast) content. Universal modality.
    playback_type: set = set()
    weak_evidence = True
    timeout = 5.0

    def lookup(self, signals: Signals) -> Optional[ProviderMatch]:
        if not signals.title:
            return None
        if signals.medium and signals.medium not in self.media:
            return None

        try:
            # Search also yields channels and suggestions; take the first video.
            results = search_yt(signals.title, as_dict=True, max_res=3)
            top = next((r for r in results if "videoId" in r), None)
        except Exception as exc:
            report_failure(exc)
            LOG.warning("youtube search failed: %s", exc)
            return None

        if top is None:
            return None

        title = top["title"] or signals.title
        video_id = top["videoId"]
        channel_name = top["author"]
        channel_id = top["channelId"]
        runtime = float(top["length"]) or None  # 0 for a live stream
        category = top["content_type"]

        # Skip music content — let youtube_music provider handle it.
        if category in _MUSIC_CATEGORIES:
            return None

        extra = {}
        if video_id:
            extra["youtube_video_id"] = str(video_id)
        if channel_id:
            extra["youtube_channel_id"] = str(channel_id)
        extra["youtube_content_type"] = category.value

        relations: dict = {}
        if channel_name:
            channel_extra: dict = {}
            if channel_id:
                channel_extra["youtube_channel_id"] = str(channel_id)
            relations[EntityRole.CHANNEL] = [ProviderEntity(
        role=EntityRole.CHANNEL,
                name=str(channel_name),
                external_ids=ExternalIds(extra=channel_extra),
            )]

        kind = classify_video(
            title, description=top["description"], length=top["length"],
            is_live=top["is_live"], is_upcoming=top["is_upcoming"],
            is_official_artist=top["is_official_artist"],
        )
        medium = kind.media_type if kind.confidence >= _STATED_KIND else None
        if medium in (MediaType.MOVIE, MediaType.SHORT_FILM) and _NOT_A_FILM.search(title):
            medium = None
        medium = medium or MediaType.GENERIC

        return ProviderMatch(
            provider=self.name,
            confidence=0.5,
            signals=Signals(
                title=title,
                runtime=runtime,
                medium=medium,
            ),
            external_ids=ExternalIds(extra=extra),
            relations=relations,
        )


register(YouTubeProvider())
