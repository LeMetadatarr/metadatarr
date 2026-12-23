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

`DVDCompareRelease` is one regional release: `release_id`, `disc_format`,
`region`, `country`, `distributor`, `edition_name`, `aspect_ratio`,
`picture_format`, `case_type`, `soundtrack`, `subtitles`, `extras`, `notes`.

`CutRuntime`: `cut`, `runtime_seconds`, and the property `runtime_minutes`.

## Cut and `VariantKind`

The resolver provider `dvdcompare` reads `version`. The first word of this table
that the text holds sets the variant.

| `version` holds | `VariantKind` |
|---|---|
| `director` | `DIRECTORS` |
| `theatrical` | `THEATRICAL` |
| `extended` | `EXTENDED` |
| `remaster` | `REMASTERED` |

A film with a theatrical and a director's cut thus gets `DIRECTORS`. With no
match, the variant stays unset.

---
[← Prev](bluray-com.md) · [Home](../index.md) · [Next →](discogs.md)
