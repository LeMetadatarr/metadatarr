# Deploying (Docker)
<!-- agent-hint
covers: Docker, environment variables, HTTP API, access control
source: deploy/, metadatarr/server/
generated: no
verify: python ../.github/scripts/check_examples.py
see: webui.md, catalog.md
-->

Homelab-oriented: a single container, open by default, with optional API
keys and rate limiting for an instance reachable from outside the LAN.

```bash
cd deploy
docker compose up -d --build
curl http://localhost:8000/healthz
```

Open `http://localhost:8000/` for the WebUI. See [webui.md](webui.md) for a
tour of the pages.

The image installs from source (`pip install ".[server]"` against the repo
checkout). Every dependency comes from PyPI.

## Environment variables

All are optional. The providers that need no key work without them.

| Variable | Purpose |
| --- | --- |
| `TMDB_API_KEY` | enables the TMDB provider. A v3 key or a v4 token (the token goes in the `Authorization` header. A v3 key goes in the query and the debug log shows it as `***`) |
| `TVDB_API_KEY` | enables the TheTVDB provider |
| `DISCOGS_TOKEN` | raises the request limit of the Discogs provider |
| `METADATARR_HTTP_CACHE` | directory for the on-disk HTTP response cache (default: unset = no cache) |
| `METADATARR_HTTP_CACHE_TTL` | cache TTL in seconds (default 86400. `0` = no expiry). Also the `max-age` the API sends |
| `METADATARR_ROOT_PATH` | the path under which a reverse proxy publishes the server, such as `/metadatarr` (see [Subpath](#subpath)). Unset = the domain root |
| `METADATARR_API_KEYS` | comma-separated API keys. Unset = no authentication |
| `METADATARR_AUTH_EXEMPT` | comma-separated CIDRs that need no key and are not rate limited. `private` = loopback, RFC 1918, 100.64.0.0/10 (Tailscale), IPv6 ULA and link-local |
| `METADATARR_RATE_LIMIT` | requests per minute per API key (per client address when keys are off). Unset or `0` = no limit |
| `METADATARR_RATE_LIMIT_BURST` | requests allowed at once before the limit applies (default: the per-minute rate) |
| `METADATARR_AUDIO_ROOTS` | directories (separated by `:`) that `/api/v1/identify/audio?path=` may read. Unset = uploads only |
| `METADATARR_MAX_UPLOAD_BYTES` | largest audio upload or path-read file accepted (default 50 MiB) |
| `METADATARR_MAX_BODY_BYTES` | largest body of each other `POST` request (default 4 MiB) |
| `METADATARR_CATALOG_CACHE_TTL` | seconds the lookup, credits, person, extras and variants answers are kept in memory (default 3600). Also their `max-age` |
| `METADATARR_CATALOG_CACHE_SIZE` | most answers kept in that cache (default 1000. `0` = no cache) |
| `METADATARR_CATALOG_TIMEOUT` | seconds each provider gets to answer a lookup, credits, person, extras or variants question (default 10) |
| `METADATARR_OFFLINE_DIR` | directory of the SQLite files the [offline layer](offline.md) reads. Unset = layer off |
| `METADATARR_OFFLINE_MAX_AGE` | seconds after which an offline set counts as stale and live providers are asked (default 2592000. `0` = never) |

A malformed `METADATARR_AUTH_EXEMPT`, `METADATARR_RATE_LIMIT`, `METADATARR_RATE_LIMIT_BURST`, `METADATARR_MAX_UPLOAD_BYTES` or `METADATARR_MAX_BODY_BYTES` stops the server at start-up with a message that names the variable. A burst or a size cap of 0 or below is refused too, and so is a `METADATARR_ROOT_PATH` that does not start with `/` or is not ASCII.

A malformed `METADATARR_HTTP_CACHE_TTL` or `METADATARR_CATALOG_*` value logs a warning, and the default applies. A `METADATARR_OFFLINE_MAX_AGE`, `METADATARR_OFFLINE_GAP` or `METADATARR_OFFLINE_MIN_FREE` value that cannot be used logs a warning, and the default applies.

The [offline layer](offline.md#settings) has more variables.

Set them in `deploy/docker-compose.yml` (commented placeholders are there)
or via `docker run -e ...`.

## Volumes

- `/data`: HTTP cache (`METADATARR_HTTP_CACHE=/data/http-cache`).

- `/config`: `XDG_CONFIG_HOME`, so your mappings overlay lives at
  `/config/metadatarr/mappings.toml` inside the container. Mount a host file
  there to add cross-platform identity assertions without rebuilding the
  image.

## HTTP API

Every route is under `/api/v1`. The interactive schema is at `/docs` and
`/openapi.json` (its version is the package version). The routes that
predate versioning (`/resolve`, `/candidates`, `/enrich`, `/providers`,
`/healthz`, `/stats`, `/identify/audio`) also answer at their unversioned
paths.

Each `GET` route also answers `HEAD`, with the status and the headers of `GET`
and no body. This includes `304` for a matching `If-None-Match`, on the
routes that send an `ETag`. A `HEAD` request does the same work as `GET`, so a
client that wants the answer sends one `GET` with `If-None-Match`.

`HEAD` follows the API key and the rate limit of its `GET` route. For an uptime
monitor, use `/healthz`: it needs no key and has no rate limit.

| Route | Purpose |
| --- | --- |
| `GET /api/v1/extras`, `GET /api/v1/variants` | the videos and the fan edits of an item (see [extras-and-variants.md](extras-and-variants.md)) |
| `GET /api/v1/providers`, `GET /api/v1/stats`, `GET /api/v1/healthz` | the providers and their capabilities, counters, health |
| `POST /api/v1/resolve` | resolve one `Signals` bag. Also takes `ids` (scheme to value) and `kind`, narrows a title resolve by them, and resolves by ids alone (see [catalog.md](catalog.md#resolving-with-ids)) |
| `GET /api/v1/lookup?scheme=…&value=…&kind=…` | an item's details with its children one level down |
| `GET /api/v1/credits?scheme=…&value=…&kind=…` | the people credited on an item, with roles from a fixed vocabulary |
| `GET /api/v1/person?scheme=…&value=…` | a person and their filmography |
| `GET /api/v1/resolve?title=…&year=…&medium=…` | the same from query parameters named after `Signals` fields. Answers `304` to a matching `If-None-Match` |
| `POST /api/v1/resolve/batch` | `{"items": [Signals, …]}`, at most 100. Results come back in request order, each `{"index", "ok": true, "result": {…}, "error": null}` or `{"index", "ok": false, "result": null, "error": "…"}`. Costs one rate-limit token per item |
| `POST /api/v1/candidates` | every provider's match, ranked, without consolidation. Takes a `kind` (see [Searching by kind](#searching-by-kind)) |
| `POST /api/v1/enrich` | derive more ids from the ids given |
| `POST /api/v1/identify/video` | `{"filename", "duration"?, "size"?, "hints"?}`: parse the file name as a library scan would (only its last path component. The server opens nothing), fill `runtime` from `duration` (seconds), apply `hints` (`Signals` fields), then resolve |
| `POST /api/v1/identify/audio` | audio fingerprint, then resolve: a multipart `file` upload, or `?path=` naming a file under `METADATARR_AUDIO_ROOTS` (any other path is refused with `403`. Either source above `METADATARR_MAX_UPLOAD_BYTES` gets `413`) |

### Searching by kind

`POST /api/v1/candidates` takes an optional `kind` beside the `Signals`
fields. A media kind (`movie`, `collection`, `series`, `season`, `episode`,
`artist`, `album`, `track`, `author`, `book`, `show`, `audiobook`,
`chapter`) runs the usual title search with that kind's medium, unless the
request names a `medium`. Any other kind, such as `performer`, `studio` or
`scene`, asks only the providers whose `search_kinds` capability lists it,
with `title` as the name to search. A kind no provider lists answers `[]`.
Providers gated on a content genre answer only when `content_genres` carries
that genre.

```json
{"title": "Some Name", "kind": "performer", "content_genres": ["…"]}
```

Every row of a request with a `kind` carries the search-candidate fields:

```json
[{"provider": "…", "confidence": 0.85, "kind": "performer", "title": "Some Name",
  "year": null, "ids": {"<scheme>": "<value>"}, "poster": "https://…",
  "overview": null, "aliases": ["S. Name"], "medium": "…",
  "attributes": {"gender": "…"}}]
```

For a media kind the rows are the providers' matches (`signals`,
`external_ids`, `relations`, `variants`) with those fields added. `ids`
flattens `external_ids` and each scalar `extra` entry, except blanks and
booleans. An `extra` entry under a typed id field must also fit that field. A request without `kind`
answers exactly as before. Rows are ranked by `confidence`.

Lookup responses carry an `ETag` and `Cache-Control: max-age` equal to the
provider cache TTL (`private` when API keys are on). A result produced while
a provider failed is sent with `no-cache`. Add `?refresh=1` to skip the
provider and HTTP caches for one request. The fresh result replaces the
cached one. The bodies of `/enrich` and `/candidates` have no field for failures. These routes name the providers that failed in the `X-Metadatarr-Provider-Errors` header: one `provider:stage:type` for each, comma-separated, without control characters, percent-encoded where it is not ASCII, and cut at 2000 characters with a count of the rest. Such an answer is not cacheable. The lookup, credits and person routes have their own in-memory
cache and error codes, described in [catalog.md](catalog.md).

### Refused requests

A request that does not fit the fields of a route gets `422`. `detail` is
mostly a list, and each entry has `type`, `loc` (where the value is) and `msg`.
The list does not repeat a value that you sent, but `loc` names an unknown key.
It has at most 20 entries, and `errors_omitted` then says how many more there
are. A list field stops at its first wrong element, so it gives one entry. So
does an object with more than 1000 unknown keys, and an `ids` object with more
than 20 entries.

Some checks give `detail` as one string, for example a wrong hint in
`/identify/video`, a wrong medium in `/enrich` and a wrong value on
`GET /api/v1/resolve`. The string can name an unknown hint, and it repeats a
wrong medium of `/enrich`. A string of validation errors names at most 20 and
ends with the number of the others, and so does the `error` of a batch item.
The list of unknown hint names is cut at 200 characters and does not give the
number of the others.

A `msg`, a `message` or a part of `loc` longer than 200 characters is cut. The
text that lists the valid values of a field, such as `medium`, is not cut.

## Access control

The server is open unless `METADATARR_API_KEYS` is set. With keys, every
route except `/healthz`, `/api/v1/healthz` and `/static/` needs an
`X-Api-Key` header or an `apikey` query parameter, and answers `401`
without one. Clients in `METADATARR_AUTH_EXEMPT` need no key.

`METADATARR_RATE_LIMIT` enables a token bucket per key (per client address
when keys are off). A client over its limit gets `429` with `Retry-After`
in seconds. A batch costs one token per item: a batch the bucket cannot
cover is refused with `429` and `Retry-After` (the request's own token is still
spent, so refused batches are not free), and a batch with more items
than the burst can never be covered, so it is refused at once with a message
naming the burst. Set the burst to at least the largest batch you send.
Uploads to `/identify/audio` larger than `METADATARR_MAX_UPLOAD_BYTES` get
`413`. The server checks `Content-Length` first and otherwise stops reading
once the body passes the limit.

Each other `POST` request, the JSON routes and `/ui/resolve` included, gets
`413` when its body is larger than `METADATARR_MAX_BODY_BYTES`. A batch of 100
tracks is about 16 kB. A script that sends larger batches can raise the
variable. A `POST` that declares such a length gets `413` also where a shorter
one would get `404` (an unknown path) or `405` (a `GET` route such as
`/healthz`).

The client address is the TCP peer. `metadatarr serve` starts uvicorn with proxy headers off, so a client cannot
claim an exempt address with `X-Forwarded-For`. If you embed `create_app()`
in your own uvicorn, pass `**UVICORN_OPTIONS` (from
`metadatarr.server.app`) too. When uvicorn's default proxy-header handling is
on anyway, the server cannot tell the real peer from a forged one, so any
request carrying `X-Forwarded-For`, `Forwarded` or `X-Real-IP` gets no
exemption and shares one rate-limit bucket (it can still use an API key).
Behind a reverse proxy every request has the proxy's address, so the
proxy's address must not be exempt (an exempt network that contains it
exempts everyone), and an address-keyed limit is shared by all clients: use
API keys there. The same holds for Docker's published ports, where the peer is the
bridge gateway.

## Subpath

To publish the server under a path such as `example.com/metadatarr/`, set
`METADATARR_ROOT_PATH=/metadatarr`. The proxy must strip that prefix before it
forwards a request, as Caddy's `handle_path /metadatarr/*` does. `metadatarr serve`
gives the path to uvicorn. With your own uvicorn, use `--root-path`.
`/healthz` and `/static/` need no key under the path too.

---
[← Prev](webui.md) · [Home](index.md) · [Next →](transport.md)
