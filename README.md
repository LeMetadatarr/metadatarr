# metadatarr
<!-- agent-hint
covers: what metadatarr does, install, first resolve call, server, library tagging, links
source: metadatarr/__init__.py, metadatarr/cli.py, pyproject.toml
generated: no
verify: python -m pytest tests/test_docs_claims.py
see: docs/index.md
-->

[![PyPI](https://img.shields.io/pypi/v/metadatarr)](https://pypi.org/project/metadatarr/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache_2.0-blue.svg)](LICENSE)
[![Build](https://github.com/LeMetadatarr/metadatarr/actions/workflows/build-tests.yml/badge.svg)](https://github.com/LeMetadatarr/metadatarr/actions/workflows/build-tests.yml)

metadatarr is a set of Python clients for public media metadata catalogues and a
resolver that joins their answers. The resolver gives one set of external ids for
a film, series, album, book or podcast. You can use it as a library, as a command
line tool, or as an HTTP server with a web interface.

## Install

The package needs Python 3.11 or later.

```bash
uv venv
source .venv/bin/activate
uv pip install --prerelease=allow metadatarr
```

Give `--prerelease=allow`: without it you get 0.1.0, which is older than these
pages.

## Resolve a work

```py
from mediavocab import MediaType, Signals
from metadatarr.resolve import resolve

result = resolve(Signals(title="Inception", year=2010, medium=MediaType.MOVIE))
ids = result.external_ids
print(ids.tmdb_movie, ids.imdb, ids.wikidata)
```

This call sends live requests to each available provider for films: a Servarr
proxy, Wikidata, YouTube, blu-ray.com and dvdcompare.net. With `TMDB_API_KEY`
set, it asks TMDB too. You are responsible for the terms of these sites. Most
providers need no API key.

## Run the server

```bash
uv pip install --prerelease=allow "metadatarr[server]"
metadatarr serve
```

Open `http://localhost:8000/`. The server listens on `127.0.0.1`; for other
machines, give `--host 0.0.0.0`. It is open to all clients that reach it until
you set an API key. See [deploy.md](docs/deploy.md#access-control).

![Resolver Playground](docs/img/resolver-playground.png)

## Tag a media library

```bash
uv pip install --prerelease=allow "metadatarr[tag]"
metadatarr tag-library --path /media/Movies --dry-run
```

`--dry-run` writes nothing. Without it, the command writes a `.nfo` file beside
each media file and overwrites a `.nfo` file that is there. Read
[library.md](docs/library.md) before you use `--rename` or `--write-tags`.

## Documentation

Start at the [documentation index](docs/index.md). See
[CONTRIBUTING.md](CONTRIBUTING.md) to change the code.

## License

Apache-2.0: see [LICENSE](LICENSE).
