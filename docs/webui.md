# WebUI
<!-- agent-hint
covers: the web interface and how to run it
source: metadatarr/server/
generated: no
verify: python ../.github/scripts/check_examples.py
see: deploy.md
-->

`metadatarr serve` (it needs the `server` extra) starts a
FastAPI app with:

- A JSON API under `/api/v1` (see [deploy.md](deploy.md#http-api)).

- A server-rendered, build-free WebUI at `/`.

No JavaScript build step is necessary. The UI is Jinja2 templates plus a locally
vendored [htmx](https://htmx.org) (`metadatarr/server/static/htmx.min.js`).
No CDN calls, no bundler.

## Run it

**pip:**

```bash
uv venv
source .venv/bin/activate
uv pip install --prerelease=allow "metadatarr[server]"
metadatarr serve
```

Open `http://localhost:8000/`. The server listens on `127.0.0.1`. For other
machines, give `--host 0.0.0.0`.

**Docker:**

```bash
cd deploy
docker compose up -d --build
```

See [deploy.md](deploy.md) for volumes and environment variables.

## Pages

- **`/` — Resolver Playground.** Fill in the signals you know about a work
  (title, artist, year, medium, season/episode, country, edition) and submit.
  The page fans the query out to every active provider concurrently and shows
  two parts, one above the other. First the **consolidated result**: the merged
  `external_ids`, plus any conflicts, dropped votes and provider errors. Then
  the **ranked candidates**: the vote of each provider, with a confidence bar
  and the external ids and signals that it returned.

  ![Resolver Playground (dark)](img/resolver-playground.png)
  ![Resolver Playground (light)](img/resolver-playground-light.png)

  The layout is responsive down to phone width:

  ![Mobile resolve form](img/mobile.png)

- **`/ui/providers`**: grid of the providers, built-in and plugin:
  availability, media types served, genre filters. The TMDB and TVDB providers need a key
  (`TMDB_API_KEY`, `TVDB_API_KEY`), and the badge shows if the running process
  has it.

  ![Providers grid](img/providers.png)

- **`/ui/mappings`**: read-only view of the merged cross-platform identity
  mappings: the shipped `metadatarr/data/mappings.toml` plus the user
  overlay at `$XDG_CONFIG_HOME/metadatarr/mappings.toml`. Edit the overlay
  file directly and restart the server to apply changes. There is no
  in-browser editor by design.

  ![Mappings page](img/mappings.png)

## Design

Dark-first palette, light via `prefers-color-scheme` (or the theme toggle
in the header). Sidebar navigation, health dot polling `/healthz` every 30s. Same
component set (`.card`, `.btn`, `.badge`, `.bar`/`.bar-fill`, `.table`) used
across the LeMetadatarr WebUI family for a consistent look.

## Environment variables

The HTTP API and the Docker image take the same variables: see the
[table](deploy.md#environment-variables). `DISCOGS_TOKEN` is optional and raises
the request limit of the Discogs provider.

## Access control

The WebUI is open unless `METADATARR_API_KEYS` is set. With keys set, the
pages answer only clients from the networks in `METADATARR_AUTH_EXEMPT`
(the browser sends no key), so set that to your LAN when you enable keys.
See [`docs/deploy.md`](deploy.md#access-control).

## Troubleshooting

- **`Address already in use` / port 8000 taken.** Another process already
  bound the port. Pick a different one: `metadatarr serve --port 8080`
  (or `uvicorn.run(create_app(), port=8080, **UVICORN_OPTIONS)` if you're
  embedding `create_app()` yourself. Import `UVICORN_OPTIONS` from
  `metadatarr.server.app`, it turns off uvicorn's proxy-header handling), or stop whatever is already listening on 8000.

- **A provider shows "unavailable" on `/ui/providers`.** `tmdb` and `tvdb` need
  a key, and the `pymal_*` providers need the `pymal` package. Set the key and
  restart the server.

- **Running behind a reverse-proxy subpath** (such as
  `example.com/metadatarr/`). Set `METADATARR_ROOT_PATH=/metadatarr`, and let the
  proxy strip the prefix before it forwards a request. Without the setting the
  pages use root-relative addresses, which the browser requests at the domain
  root. See [Subpath](deploy.md#subpath), and
  [Access control](deploy.md#access-control) for API keys behind a proxy.

---
[← Prev](offline.md) · [Home](index.md) · [Next →](deploy.md)
