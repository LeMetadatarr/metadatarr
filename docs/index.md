# metadatarr documentation
<!-- agent-hint
covers: the pages of the documentation, the direct clients, the design rules
source: metadatarr/__init__.py, metadatarr/client.py, metadatarr/transport.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: getting-started.md
-->

metadatarr has two layers:

- **Direct clients** (`metadatarr`, `metadatarr.client`): one class for each
  source. Each class returns Pydantic models.
- **Resolver** (`metadatarr.resolve`): providers that answer to a `Signals` bag.
  The resolver joins their answers into one set of `ExternalIds`.

## Direct clients

| Class | Data | Source |
|---|---|---|
| `ArrMetadataClient` | TV series, films, music artists | `skyhook.sonarr.tv`, `radarrapi.servarr.com`, `api.lidarr.audio` |
| `BookInfoClient` | books | `api.bookinfo.pro`, `hardcover.bookinfo.pro` |
| `OpenLibraryClient` | works, editions, authors | `openlibrary.org` |
| `AnnasArchiveClient` | book search, HTML | Anna's Archive mirrors |

| Class | Data | Source |
|---|---|---|
| `BlurayComClient` | Blu-ray and 4K disc data, HTML | `www.blu-ray.com` |
| `DVDCompareClient` | disc versions and cuts, HTML | `www.dvdcompare.net` |
| `DiscogsClient` | discs, tapes, labels, catalogue numbers | `api.discogs.com` |

## Pages

First steps:

1. [Getting started](getting-started.md): install, the first call, failures.
2. [Tag a media library](library.md): `.nfo` files, rename, audio identification.

Direct clients:

- [ArrMetadataClient](clients/arr-metadata.md)
- [BookInfoClient](clients/bookinfo.md)
- [OpenLibraryClient](clients/openlibrary.md)
- [AnnasArchiveClient](clients/annas-archive.md)
- [BlurayComClient](clients/bluray-com.md)
- [DVDCompareClient](clients/dvdcompare.md)
- [DiscogsClient](clients/discogs.md)
- [Physical disc guide](physical-disc.md): the three disc sources together.

Resolver and catalogue:

- [Entity resolution](resolve.md): `Signals`, `ExternalIds`, conflicts, identity
  mappings, custom providers.
- [Providers](providers.md): each built-in provider and its limits.
- [Lookup by identifier](catalog.md): an item, its children, its credits, a person.
- [Extras and variants](extras-and-variants.md): trailers, featurettes, fan edits.
- [Offline layer](offline.md): answers from local SQLite files.
- [Models](models.md): the Pydantic models.
- [Recipes](recipes.md): tasks that use more than one source.

Operation:

- [Web interface](webui.md) and [deployment](deploy.md), with the HTTP API.
- [HTTP transport](transport.md): rate limits and the disk cache.
- [Troubleshooting](troubleshooting.md)

Change the code:

- [Add a provider](add-provider.md)
- [Test a provider](testing.md)
- [Contributing](../CONTRIBUTING.md)

The [examples](../examples/) directory has one script for each use case.

## Design rules

- A failed request to a JSON source usually gives an empty answer, not an
  exception. The disc scrapers and `DiscogsClient.search` raise. See
  [Failures](getting-started.md#failures).
- Field names are the same for all sources: you read `result.title` also where
  the source sends `Title`.
- The clients are synchronous. See [recipes](recipes.md#async-wrapper) to call
  them from async code.

## Related libraries

The package installs these libraries of the same project:
[pymetal](https://github.com/LeMetadatarr/pymetal),
[tutubo](https://github.com/LeMetadatarr/tutubo),
[py_bandcamp](https://github.com/LeMetadatarr/py_bandcamp),
[nuvem_de_som](https://github.com/LeMetadatarr/nuvem_de_som),
[pyfanedit](https://github.com/LeMetadatarr/pyfanedit) and
[unblock_requests](https://github.com/LeMetadatarr/unblock_requests). The types
`Signals`, `MediaType` and `ExternalIds` come from
[mediavocab](https://github.com/TigreGotico/mediavocab).
