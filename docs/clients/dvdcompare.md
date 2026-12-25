# DVDCompareClient
<!-- agent-hint
covers: cuts and regional releases from dvdcompare.net
source: metadatarr/client.py, metadatarr/models.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: ../getting-started.md
-->

`DVDCompareClient` reads [dvdcompare.net](https://www.dvdcompare.net). It gives
the cuts of a film and its releases in each region. You are responsible for the
terms of the site. Keep a pause between calls in a batch.

```py
from metadatarr.client import DVDCompareClient

client = DVDCompareClient(timeout=15)
hits = client.search("Blade Runner 2049")
if hits:
    film = client.get_edition(hits[0].url)
    if film:
        print(film.version, film.version_differences)
        for release in film.releases:
            print(release.region, release.country, release.distributor)
```

## Methods

| Method | Request | Returns |
|---|---|---|
| `search(title)` | `POST /comparisons/search.php` | `list[DVDCompareEdition]` |
| `get_edition_by_fid(fid)` | the film page | `DVDCompareEdition` or `None` |
| `get_edition(url)` | the film page | `DVDCompareEdition` or `None` |

A search result has only `dvdcompare_id` (the numeric `fid` of the film page),
`title` and `url`. A network error or HTTP error status **raises** an exception.
`get_edition` takes only an `https://www.dvdcompare.net` URL. Another address
raises `ValueError`.

## Models

`DVDCompareEdition` is one film: `dvdcompare_id`, `title`, `url`, `director`,
`tagline`, `imdb_id`, `version`, `version_differences`, `cut_runtimes`,
`releases`, `disc_format`, `region`, `country`, `label`, `release_date`,
`runtime_minutes`, `aspect_ratio`.

The client leaves `disc_format`, `region`, `country`, `label`, `release_date`,
`runtime_minutes` and `aspect_ratio` empty: read `releases` and `cut_runtimes`.
It cuts `version_differences` at 800 characters.

`DVDCompareRelease` is one regional release: `release_id`, `disc_format`,
`region`, `country`, `distributor`, `edition_name`, `aspect_ratio`,
`picture_format`, `case_type`, `soundtrack`, `subtitles`, `extras`, `notes`.

`CutRuntime`: `cut`, `runtime_seconds`, and the property `runtime_minutes`.

## Cut and `VariantKind`

The resolver provider `dvdcompare` reads `version` and looks for these words.

| `version` holds | `VariantKind` |
|---|---|
| `director` | `DIRECTORS` |
| `theatrical` | `THEATRICAL` |
| `extended` | `EXTENDED` |
| `remaster` | `REMASTERED` |

A cut wins over `remaster`. The variant stays unset when the text names more
than one cut, holds `multiple`, or holds no word of the table.

A search result has no `version`, so the resolver provider `dvdcompare` takes
the cut from the title of the result, when the title states one.

---
[← Prev](bluray-com.md) · [Home](../index.md) · [Next →](discogs.md)
