# DiscogsClient
<!-- agent-hint
covers: discs, tapes and labels from the Discogs API
source: metadatarr/client.py, metadatarr/models.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: ../getting-started.md
-->

`DiscogsClient` reads the [Discogs API](https://www.discogs.com/developers/). It
holds releases on vinyl, CD, cassette, Blu-ray, DVD, VHS and LaserDisc, with
label and catalogue number. It is strong for music, concert films and music
videos, and weak for feature films. You are responsible for the terms of the
site.

```py
from metadatarr.client import DiscogsClient

client = DiscogsClient()  # or DiscogsClient(token="...", timeout=15)
hits = client.search_video("Live at Pompeii", fmt="Laserdisc")
if hits:
    release = client.get_release(hits[0].id)
    if release:
        print(release.title, release.label_names, release.format_names)
```

The token is optional. The client reads `DISCOGS_TOKEN` when you give none. It
spaces its requests to `api.discogs.com` by 2.5 seconds without a token and by
1 second with one.

## Methods

| Method | Returns |
|---|---|
| `search(title, *, fmt="Blu-ray", media_type="release", genre=..., per_page=10)` | `list[DiscogsSearchHit]` |
| `search_video(title, *, fmt="Laserdisc", per_page=10)` | `list[DiscogsSearchHit]` |
| `search_film(...)` | deprecated name of `search_video` |
| `get_release(release_id)` | `DiscogsRelease` or `None` |
| `get_master(master_id)` | the reply as a `dict`, or `None` |
| `get_master_versions(master_id, *, per_page=50)` | the first page of pressings, as a list of `dict` |

`media_type` is `release` or `master`. Without a `genre` argument, `search` uses
`Non-Music` for the video formats and no filter for the others. `genre=None`
sends no filter. `per_page` has a maximum of 100.

The `id` of a `master` hit goes to `get_master`. `get_release` with that id asks
for another record.

`search_video` removes results that have a music genre. When none stays, it asks
again with `Stage & Screen`.

## Failures

`search` and `search_video` **raise** on a network error or HTTP error status,
including `429`. On these errors `get_release` and `get_master` return `None`,
and `get_master_versions` returns `[]`.

## Models

`DiscogsSearchHit`: `id`, `title`, `url`, `cover_image`, `year`, `format`,
`label`, `country`, `catno`, `genre`, `style`, `master_id`.

`DiscogsRelease`:

- `id`, `title`, `uri`, `year`, `released`, `released_formatted`, `country`,
  `notes`, `status`, `data_quality`, `master_id`, `master_url`.
- `formats`, `format_details`, `format_quantity`, `labels`, `artists`,
  `extraartists`, `companies`, `series`, `genres`, `styles`.
- `images`, `identifiers`, `tracklist`, `videos`, `community`, `num_for_sale`,
  `lowest_price`, `estimated_weight`.

Its properties are `label_names`, `format_names`, `artist_names`,
`company_names`, `barcode`, `primary_image_url` and `thumbnail_url`.

The resolver provider `discogs` puts `discogs_label`, `discogs_catno`,
`discogs_cover` and `discogs_url` into `ExternalIds.extra`.

---
[← Prev](dvdcompare.md) · [Home](../index.md) · [Next →](../physical-disc.md)
