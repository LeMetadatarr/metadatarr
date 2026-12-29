# HTTP transport
<!-- agent-hint
covers: the shared session, rate limits and disk cache
source: metadatarr/transport.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: recipes.md
-->

The clients and the providers in this package use sessions built by
`metadatarr.transport.make_session`. The session mounts one adapter that adds
two behaviours on top of plain `requests`:

- **Per-host rate limiting**: requests to throttled hosts are spaced by a
  minimum interval, coordinated process-wide so the concurrent resolver
  fan-out cannot burst a single host through several providers that share it.

- **Opt-in disk caching**: GET/HEAD responses with status `200` are stored on
  disk when `METADATARR_HTTP_CACHE` is set, using the standard library only.

```py
from metadatarr.transport import make_session

session = make_session()
resp = session.get("https://example.com/api")
```

## Scope

Rate limiting and disk caching apply to HTTP that this package issues directly:
the typed clients in `metadatarr.client` and the in-tree providers under
`metadatarr/resolve/providers/`. Providers whose network access happens inside
sibling libraries reach the network through those libraries' own sessions and
are not covered by this transport.
`metadatarr-sync` downloads with plain `requests`, without this transport.

## Per-host rate limits

Intervals are minimum seconds between requests to a host, keyed by
`urlsplit(url).netloc.lower()`.

| Host | Interval | Source |
|---|---|---|
| `musicbrainz.org` | 1.0 s | [MusicBrainz API rate limiting](https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting) (1 request each second) |
| `api.discogs.com` | 1.0 s | [Discogs API](https://www.discogs.com/developers) (60 requests each minute with a token) |
| `www.wikidata.org` | 0.5 s | [Wikidata data access](https://www.wikidata.org/wiki/Wikidata:Data_access) (2 requests each second) |

Other hosts have no limit, with two exceptions. The catalogue and the `anilist`
provider set `graphql.anilist.co` to 2 seconds. `DiscogsClient` without a token
sets `api.discogs.com` to 2.5 seconds for the whole process.

A caller can register a host or tighten its interval:

```py
session = make_session(rate_limits={"api.discogs.com": 2.5})
```

The limiter is shared across sessions, and the longest interval any caller gave
applies to all of them. A lower value changes nothing and logs a warning.

A caller whose key has its own limit gives `allowances=`, which holds for that
session alone:

```py
session = make_session(allowances={"api.discogs.com": 1.0})
```

`DiscogsClient` and the catalogue do this for a request with a Discogs token.

## Disk cache

A cached answer does not wait for the rate limit.

Set `METADATARR_HTTP_CACHE` to enable caching. GET and HEAD responses with
status `200` are stored. Other methods and non-200 responses pass through.

| Variable | Meaning |
|---|---|
| `METADATARR_HTTP_CACHE` | `1` (or any non-empty value) enables caching. A path value (e.g. `/tmp/my_cache`) sets the cache directory. Otherwise `~/.cache/metadatarr/http` is used. |
| `METADATARR_HTTP_CACHE_TTL` | Entry lifetime in seconds. Defaults to `86400` (24 h). `0` caches indefinitely. |

```bash
METADATARR_HTTP_CACHE=1 python examples/resolve_movie.py
METADATARR_HTTP_CACHE=/tmp/my_cache METADATARR_HTTP_CACHE_TTL=3600 python examples/resolve_movie.py
```

Maintenance helpers:

```python
from metadatarr import transport

transport.info()   # {'enabled', 'path', 'ttl', 'entries', 'size_bytes'}
transport.clear()  # delete cached response files, return the count removed
```

## Limits

The adapter is synchronous. It does not try a request again and does not read
`Retry-After`.

---
[← Prev](deploy.md) · [Home](index.md) · [Next →](troubleshooting.md)
