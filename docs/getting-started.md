# Getting started
<!-- agent-hint
covers: install, first call, choice of client, failures
source: metadatarr/client.py, metadatarr/models.py, pyproject.toml
generated: no
verify: python ../.github/scripts/check_examples.py
see: index.md, library.md
-->

## Install

The package needs Python 3.11 or later.

```bash
uv venv
source .venv/bin/activate
uv pip install --prerelease=allow metadatarr
```

Give `--prerelease=allow`: without it you get 0.1.0, which is older than these
pages. The optional extras are:

| Extra | Gives |
|---|---|
| `server` | `metadatarr serve`, the HTTP API and web interface |
| `tag` | filename and tag parsers for [library tagging](library.md) |
| `identify` | audio identification |
| `offline` | the [offline layer](offline.md) |
| `test` | the test suite |

## The first call

```py
from metadatarr import ArrMetadataClient

client = ArrMetadataClient()
for show in client.search_series("The Expanse")[:3]:
    print(show.tvdb_id, show.title, show.year)
```

This sends one request to `skyhook.sonarr.tv`. Each entry becomes a
`SonarrSeries` model.

## Choose a client

`ArrMetadataClient`, `BookInfoClient`, `OpenLibraryClient` and
`AnnasArchiveClient` come from `metadatarr`. `BlurayComClient`,
`DVDCompareClient` and `DiscogsClient` come from `metadatarr.client`.

| You have | You want | Use |
|---|---|---|
| a series name | TVDB id, year, overview | `ArrMetadataClient.search_series` |
| a film name | TMDB id, year, overview | `ArrMetadataClient.search_movie` |
| an artist name | `id` (MusicBrainz), `name`, `overview` | `ArrMetadataClient.search_artist` |
| a book or author name | Goodreads records | `BookInfoClient.goodreads()` |

| You have | You want | Use |
|---|---|---|
| a book or author name | Hardcover records | `BookInfoClient.hardcover()` |
| an ISBN | publisher, pages, cover | `OpenLibraryClient.get_edition_by_isbn` |
| a book title | copies on a mirror | `AnnasArchiveClient.search` |
| a blu-ray.com id or URL | codec, HDR, audio tracks | `BlurayComClient.get_edition` or `get_edition_by_url` |

| You have | You want | Use |
|---|---|---|
| a disc title | cuts and version differences | `DVDCompareClient.search`, then `get_edition(url)` |
| a concert or music video title | label, catalogue number | `DiscogsClient.search_video`, then `get_release` |

`BlurayComClient.search` reads static HTML, and the site builds its results with
JavaScript. Thus the search can give an empty list for a disc that exists.

The [resolver](resolve.md) asks many sources at the same time. Use it when you
want one identity and not the records of one source.

## Two sources for one title

```py
from metadatarr import BookInfoClient, OpenLibraryClient

bookinfo = BookInfoClient.goodreads()
hits = bookinfo.search("Dune Frank Herbert")
if hits:
    work = bookinfo.get_work(hits[0].work_id)
    if work:
        print(work.title, len(work.books), "editions")

found = OpenLibraryClient().search("Dune Frank Herbert", limit=1)
if found:
    print(found[0].work_id, found[0].first_publish_year)
```

This sends requests to `api.bookinfo.pro` and `openlibrary.org`. You are
responsible for the terms of these sites.

## Failures

| Client | A network error or HTTP error status gives |
|---|---|
| `ArrMetadataClient`, `BookInfoClient`, `OpenLibraryClient` | `[]` from a search, `None` from a get |
| `AnnasArchiveClient.search` | `[]`, after it tries each mirror |
| `DiscogsClient.get_release` | `None` |
| `DiscogsClient.search`, `search_video` | an exception |
| `BlurayComClient`, `DVDCompareClient` | an exception |

A response that does not fit its model can raise `pydantic.ValidationError`.

An empty answer does not tell you if the source failed. To know that, call the
client inside `metadatarr.transport.collect_failures`:

```python
from metadatarr.transport import collect_failures

with collect_failures() as failures:
    pass  # call a client here
print(len(failures))
```

```text
0
```

The list holds the failures that the client turned into an empty answer. A 404
is an answer, not a failure.

The requests have rate limits for some hosts and an optional disk cache: see
[HTTP transport](transport.md).

## Tests

See [Test a provider](testing.md).

---
[← Prev](index.md) · [Home](index.md) · [Next →](library.md)
