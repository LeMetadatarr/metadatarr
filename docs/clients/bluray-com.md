# BlurayComClient
<!-- agent-hint
covers: disc specifications from blu-ray.com
source: metadatarr/client.py, metadatarr/models.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: ../getting-started.md
-->

`BlurayComClient` reads the HTML pages of [blu-ray.com](https://www.blu-ray.com):
codec, resolution, HDR, audio tracks, region. You are responsible for the terms
of the site. Keep a pause between calls in a batch.

```py
from metadatarr.client import BlurayComClient

client = BlurayComClient(timeout=15)
edition = client.get_edition(149811)
if edition:
    print(edition.title, edition.resolution, edition.video_codec, edition.hdr)
    for track in edition.audio_tracks:
        print(track.language, track.codec, track.channels)
```

## Methods

| Method | Returns |
|---|---|
| `search(title)` | `list[BlurayComSearchHit]` |
| `get_edition(bluray_com_id)` | `BlurayComEdition` or `None` |
| `get_edition_by_url(url)` | `BlurayComEdition` or `None` |

`search` reads static HTML, and the site builds its results with JavaScript. Thus
it can return `[]` for a disc that exists. Use a known id or URL.

The get methods return `None` when the page has no film. A network error or HTTP
error status **raises** a `requests` exception in all three methods.

## Models

`BlurayComSearchHit`: `bluray_com_id`, `title`, `year`, `url`, `cover_url`,
`rating`.

`BlurayComEdition` has these fields. Each one except the id and the title can be
`None` or empty.

- Identity: `bluray_com_id`, `title`, `year`, `url`, `cover_url`, `imdb_id`.
- Disc: `disc_format`, `disc_count`, `disc_type`, `region`, `bd_live`,
  `packaging`, `has_slipcover`, `studio`, `label`, `release_date`.
- Picture and sound: `resolution`, `aspect_ratio`, `original_aspect_ratio`,
  `video_codec`, `video_bitrate_kbps`, `hdr`, `audio_tracks`, `subtitles`.
- Film: `runtime_minutes`, `genres`, `extras`.
- Ratings: `rating`, `popularity_pct`, `collections_count`, `fans_count`,
  `user_rating_video`, `user_rating_audio`, `user_rating_extras`,
  `user_rating_overall`.

`BlurayComAudioTrack`: `language`, `codec`, `channels`, `sample_rate_khz`,
`bit_depth`, `bitrate_kbps`, `is_descriptive`.

The parser depends on the layout of the site. After a change of the layout, a
field can be empty without an error.

---
[← Prev](annas-archive.md) · [Home](../index.md) · [Next →](dvdcompare.md)
