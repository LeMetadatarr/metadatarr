# Models reference
<!-- agent-hint
covers: the Pydantic models of the direct clients
source: metadatarr/models.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: getting-started.md
-->

All models live in `metadatarr.models` and are Pydantic V2 `BaseModel`s. Every
model uses `model_config = ConfigDict(populate_by_name=True)` so you can
construct them either by alias (the upstream JSON shape) or by canonical
Python name.

## Servarr (TV / movies / music)

### `BaseMetadata`

Shared parent for the *arr models. You won't construct this directly.

| Field | Aliases | Notes |
|---|---|---|
| `title` | `title`, `Title`, `artistName`, `ArtistName`, `artistname`, `name` | Canonical display name |
| `overview` | nested `Artist.Overview` / `Artist.Description`, `overview`, `Overview`, `Description` | Long description |

### `SonarrSeries(BaseMetadata)`

| Field | Type | Source |
|---|---|---|
| `tvdb_id` | `int` | `tvdbId` |
| `year` | `Optional[int]` | `year` |

### `RadarrMovie(BaseMetadata)`

| Field | Type | Source |
|---|---|---|
| `tmdb_id` | `int` | `tmdbId`, `TmdbId` |
| `year` | `Optional[int]` | `year`, `Year` |
| `imdb_id` | `Optional[str]` | `imdbId`, `ImdbId`. A value that is not `tt` and digits gives `None`. |

### `LidarrArtist(BaseMetadata)`

| Field | Type | Source |
|---|---|---|
| `id` | `str` | `Artist.Id`, `id`, `artistId`, `Id` |
| `name` | `str` | `Artist.ArtistName`, `artistName`, etc. |
| `overview` | `Optional[str]` | nested or flat |

`id` is a MusicBrainz UUID string (e.g. `"056e4f3e-d505-4dad-8ec1-d04f521cbb56"`).

## BookInfo

Used by `BookInfoClient` (rreading-glasses).

### `BookInfoSearchHit`

| Field | Type | Source |
|---|---|---|
| `book_id` | `int` | `bookId`, `BookId` |
| `work_id` | `int` | `workId`, `WorkId` |
| `author_id` | `Optional[int]` | nested `author.id` / `Author.Id` |

### `BookInfoBook` (an edition / printing)

| Field | Type | Notes |
|---|---|---|
| `foreign_id` | `int` | The edition's own ID |
| `asin` | `Optional[str]` | Amazon ASIN |
| `isbn13` | `Optional[str]` | |
| `title` | `Optional[str]` | Edition-level title (often = work title) |

| Field | Type | Notes |
|---|---|---|
| `description` | `Optional[str]` | Per-edition blurb |
| `publisher` | `Optional[str]` | |
| `release_date` | `Optional[str]` | ISO-ish, format varies |
| `image_url` | `Optional[str]` | Cover URL |

| Field | Type | Notes |
|---|---|---|
| `url` | `Optional[str]` | Upstream page |
| `format` | `Optional[str]` | `"Hardcover"`, `"Paperback"`, `"ebook"`, etc. |
| `language` | `Optional[str]` | |
| `num_pages` | `Optional[int]` | |

### `BookInfoWork`

| Field | Type | Notes |
|---|---|---|
| `foreign_id` | `int` | The work ID |
| `title` | `str` | Canonical title |
| `full_title` | `Optional[str]` | Including subtitle / series number |
| `short_title` | `Optional[str]` | Stripped form |

| Field | Type | Notes |
|---|---|---|
| `url` | `Optional[str]` | Upstream page (Goodreads or Hardcover) |
| `release_date` | `Optional[str]` | First-published, formatted |
| `release_date_raw` | `Optional[str]` | First-published, raw `YYYY-MM-DD` |
| `genres` | `list[str]` | Flat list |

| Field | Type | Notes |
|---|---|---|
| `books` | `list[BookInfoBook]` | All known editions |
| `related_works` | `list[int]` | IDs of related works (other in series, etc.) |

### `BookInfoAuthor`

| Field | Type | Notes |
|---|---|---|
| `foreign_id` | `int` | |
| `name` | `str` | |
| `description` | `Optional[str]` | Bio |
| `url` | `Optional[str]` | |

| Field | Type | Notes |
|---|---|---|
| `image_url` | `Optional[str]` | Author photo |
| `works` | `list[BookInfoWork]` | All works by author (may be partial) |
| `series` | `list[dict]` | Raw: series metadata schema is unstable, kept as `dict` |

## OpenLibrary

Used by `OpenLibraryClient`. All `key` fields are bare OLIDs: leading
`/works/`, `/authors/`, `/books/`, `/languages/` prefixes are stripped.

### `OpenLibrarySearchHit`

| Field | Type | Source |
|---|---|---|
| `work_key` | `Optional[str]` | `key` (full path, bare ID via `.work_id` property) |
| `title` | `Optional[str]` | |
| `author_names` | `list[str]` | `author_name` |
| `author_keys` | `list[str]` | `author_key` (bare OLIDs) |

| Field | Type | Source |
|---|---|---|
| `first_publish_year` | `Optional[int]` | |
| `edition_count` | `Optional[int]` | |
| `cover_id` | `Optional[int]` | `cover_i`: feed to `cover_url()` |
| `cover_edition_key` | `Optional[str]` | The OLID of the edition that has the cover |

| Field | Type | Source |
|---|---|---|
| `isbn` | `list[str]` | All ISBNs across all known editions |
| `language` | `list[str]` | |

`hit.work_id` is a derived property: returns the bare OLID without the
`/works/` prefix.

### `OpenLibraryWork`

| Field | Type | Notes |
|---|---|---|
| `key` | `str` | Bare `OL…W` |
| `title` | `str` | |
| `description` | `Optional[str]` | Flattened from `str` or `{type, value}` |
| `subjects` | `list[str]` | Free-form tags |

| Field | Type | Notes |
|---|---|---|
| `covers` | `list[int]` | Cover IDs in priority order |
| `first_publish_date` | `Optional[str]` | |
| `author_keys` | `list[str]` | Bare `OL…A` IDs |

> Note: the author entries on a work are nested: each item is
> `{"author": {"key": "/authors/OL…A"}, "type": {...}}`. The `from_api()`
> classmethod walks that structure for you.

### `OpenLibraryEdition`

| Field | Type | Notes |
|---|---|---|
| `key` | `str` | Bare `OL…M` |
| `title` | `str` | |
| `subtitle` | `Optional[str]` | |
| `isbn_10` | `list[str]` | |

| Field | Type | Notes |
|---|---|---|
| `isbn_13` | `list[str]` | |
| `publishers` | `list[str]` | |
| `publish_date` | `Optional[str]` | |
| `number_of_pages` | `Optional[int]` | |

| Field | Type | Notes |
|---|---|---|
| `languages` | `list[str]` | Bare codes (`"eng"`, not `"/languages/eng"`) |
| `covers` | `list[int]` | |
| `work_keys` | `list[str]` | Parent works (almost always 1) |

### `OpenLibraryAuthor`

| Field | Type | Notes |
|---|---|---|
| `key` | `str` | Bare `OL…A` |
| `name` | `str` | Falls back to `personal_name` if `name` missing |
| `personal_name` | `Optional[str]` | |
| `bio` | `Optional[str]` | Flattened from `str` or `{type, value}` |

| Field | Type | Notes |
|---|---|---|
| `birth_date` | `Optional[str]` | Free-form (`"31 July 1965"`, `"1920"`, …) |
| `death_date` | `Optional[str]` | |
| `photos` | `list[int]` | Photo IDs (negatives filtered out: OL uses `-1` as a sentinel) |

## Anna's Archive

### `AnnasArchiveBook`

| Field | Type | Notes |
|---|---|---|
| `title` | `str` | |
| `author` | `str` | |
| `formats` | `Optional[str]` | Uppercased |
| `md5` | `str` | The durable identifier |

| Field | Type | Notes |
|---|---|---|
| `cover_url` | `Optional[str]` | May be relative |
| `language` | `Optional[str]` | |
| `size` | `Optional[str]` | Human readable |

## Physical disc

`BlurayComClient`, `DVDCompareClient` and `DiscogsClient` return these models.
All live in `metadatarr.models`.

### `BlurayComAudioTrack`

`language`, `codec`, `channels` (such as `7.1`), `sample_rate_khz`, `bit_depth`,
`bitrate_kbps`, `is_descriptive`.

### `BlurayComSearchHit`

`bluray_com_id`, `title`, `year`, `url`, `cover_url`, `rating`.

### `BlurayComEdition`

Each field except the id and the title can be `None` or empty.

| Group | Fields |
|---|---|
| Identity | `bluray_com_id`, `title`, `year`, `url`, `cover_url`, `imdb_id` |
| Disc | `disc_format`, `disc_count`, `disc_type`, `region`, `bd_live`, `packaging`, `has_slipcover` |
| Release | `studio`, `label`, `release_date`, `runtime_minutes`, `genres`, `extras` |
| Picture, sound | `resolution`, `aspect_ratio`, `original_aspect_ratio`, `video_codec`, `video_bitrate_kbps`, `hdr`, `audio_tracks`, `subtitles` |
| Ratings | `rating`, `popularity_pct`, `collections_count`, `fans_count`, `user_rating_video`, `user_rating_audio`, `user_rating_extras`, `user_rating_overall` |

### `DVDCompareEdition`

One film. A search result has only `dvdcompare_id`, `title` and `url`.

`dvdcompare_id` (the numeric `fid`), `title`, `url`, `director`, `tagline`,
`imdb_id`, `version`, `version_differences`, `cut_runtimes`, `releases`,
`disc_format`, `region`, `country`, `label`, `release_date`, `runtime_minutes`,
`aspect_ratio`.

### `DVDCompareRelease`

One regional release: `release_id`, `disc_format`, `region`, `country`,
`distributor`, `edition_name`, `aspect_ratio`, `picture_format`, `case_type`,
`soundtrack`, `subtitles`, `extras`, `notes`.

### `CutRuntime`

`cut`, `runtime_seconds`, and the property `runtime_minutes`.

### `DiscogsSearchHit`

`id` (for `get_release`), `title`, `url`, `cover_image`, `year`, `format`,
`label`, `country`, `catno`, `genre`, `style`, `master_id`.

### `DiscogsRelease`

| Group | Fields |
|---|---|
| Identity | `id`, `title`, `uri`, `year`, `released`, `released_formatted`, `country`, `master_id`, `master_url` |
| Text | `notes`, `status`, `data_quality`, `genres`, `styles` |
| Format | `formats`, `format_details`, `format_quantity`, `identifiers`, `estimated_weight` |
| People, companies | `labels`, `artists`, `extraartists`, `companies`, `series` |
| Content, market | `images`, `tracklist`, `videos`, `community`, `num_for_sale`, `lowest_price` |

Properties: `label_names`, `format_names`, `artist_names`, `company_names`,
`barcode`, `primary_image_url`, `thumbnail_url`.

The resolver keeps the ids `discogs_release`, `bluray_com_id` and
`dvdcompare_id` in [ExternalIds](resolve.md#externalids).

## Extending models

If you need a field metadatarr doesn't expose, subclass and add it. Pydantic V2
makes this cheap:

```python
from typing import Optional
from pydantic import Field, AliasChoices
from metadatarr.models import SonarrSeries

class FatSonarrSeries(SonarrSeries):
    network: Optional[str] = Field(None, validation_alias=AliasChoices("network", "Network"))
    runtime: Optional[int] = None
```

Then validate manually if you don't want to subclass the client too:

```py
import requests
raw = requests.get("https://skyhook.sonarr.tv/v1/tvdb/search/en/", params={"term": "Severance"}).json()
results = [FatSonarrSeries.model_validate(r) for r in raw]
```

For ergonomic reuse, subclass the client and override the call:

```python
from metadatarr import ArrMetadataClient

class FatArr(ArrMetadataClient):
    def search_series(self, term):
        url = f"{self.endpoints['sonarr']}/tvdb/search/en/"
        data = self._get(url, params={"term": term})
        return [FatSonarrSeries.model_validate(item) for item in data] if isinstance(data, list) else []
```

---
[← Prev](providers.md) · [Home](index.md) · [Next →](recipes.md)
