# AGENTS.md: metadatarr

metadatarr has Pydantic clients for public media metadata sources and a resolver
that joins their answers into one `ExternalIds` set.

## Setup

```bash
uv venv
source .venv/bin/activate
uv pip install --prerelease=allow -e '.[test,server,tag]'
```

## Test and lint

```bash
.venv/bin/python -m pytest
uvx ruff check .
```

CI runs the tests on Python 3.11 to 3.14 with the extras `test`, `server` and
`tag`. The tests make no network request. `tests/test_docs_claims.py` checks the
imports, links and anchors of the Markdown pages.

## Layout

- `metadatarr/client.py`, `models.py`: direct clients and their models.
- `metadatarr/resolve/base.py`: `MetadataProvider`, routing, registry, `resolve`,
  `consolidate`.
- `metadatarr/resolve/providers/`: one module for each source. A provider
  registers itself on import.
- `metadatarr/resolve/mappings.py`, `data/mappings.toml`: identity mappings.
- `metadatarr/resolve/entities.py`: entities, roles and ids for relations.
- `metadatarr/resolve/_cache.py`, `_http_cache.py`: result and HTTP caches.
- `metadatarr/resolve/title_parser.py`, `sidecar.py`: name parsing, sidecars.
- `metadatarr/catalog/`: lookup, credits and person by external id.
- `metadatarr/offline/`: SQLite copy of the LeData datasets, `metadatarr-sync`.
- `metadatarr/server/`: HTTP API and web interface.
- `metadatarr/library.py`, `nfo.py`, `identify.py`: library tagging.
- `metadatarr/transport.py`: shared session, rate limits, disk cache.
- `docs/index.md`: documentation index. `examples/`: one script for each case.

## Rules

- Work on a branch and open a pull request against `dev`.
- Do not edit `metadatarr/version.py`. Use conventional commit prefixes.
- A provider refuses a medium that is not in its `media` set and returns `None`.
- Routing uses `media`, `playback_type` and `genre_filter`.
- `youtube` gives channel ids and refuses `MediaType.MUSIC`. `youtube_music` gives
  `browseId` records for artists and albums.
- Guard an optional import in a provider and report it as unavailable.
- Numeric platform ids go into typed `ExternalIds` fields. URLs go into `extra`
  with a `_url` key.
- `Signals`, `MediaType` and `ExternalIds` come from `mediavocab`.
- `include_variants=True` starts a second pass that calls `list_variants()`.
- Call reusable workflows of `OpenVoiceOS/gh-automations` at `@dev`.
- Docs and code comments hold no history and no dates.
