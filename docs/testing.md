# Testing providers
<!-- agent-hint
covers: offline tests for a provider, the smoke test
source: tests/test_providers_smoke.py, tests/test_tmdb_cassette.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: add-provider.md
-->

Provider tests must be **offline and deterministic**: no live network in the
suite. The whole resolver is silent-failure, so a test that quietly hits the
network would pass even when the provider is broken. Patch the transport and
feed it a known payload.

## Running the suite

```bash
uv venv
source .venv/bin/activate
uv pip install --prerelease=allow -e '.[test,server,tag]'
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q
```

`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` stops the load of pytest plugins from other
packages.

## Two offline patterns

### 1. Mock the HTTP session (JSON APIs)

Patch the provider's HTTP entry point and return a fake response. This is the
TMDB/TVDB cassette style: see [`tests/test_tmdb_cassette.py`](../tests/test_tmdb_cassette.py).

```python
import os
from unittest.mock import MagicMock, patch
from mediavocab.models.signals import Signals
from metadatarr.resolve.providers.tmdb import TMDBProvider


def _response(payload, status=200):
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = payload
    resp.raise_for_status = MagicMock()
    return resp


def test_movie_match():
    p = TMDBProvider()
    payload = {"results": [{"id": 27205, "title": "Inception",
                            "release_date": "2010-07-16"}]}
    sess = MagicMock()
    sess.get.return_value = _response(payload)
    with patch.dict(os.environ, {"TMDB_API_KEY": "fake-key"}):
        with patch("metadatarr.resolve.providers.tmdb._http", return_value=sess):
            m = p.lookup(Signals(title="Inception", year=2010))
    assert m.external_ids.tmdb_movie == 27205
```

Always patch at the seam the provider actually calls (its `_http` factory, or
the upstream client method): patch what the *provider* imports, not where the
symbol is defined.

### 2. Committed response fixtures (HTML scrapers)

For HTML scrapers, capture a real page once, commit it under
`tests/fixtures/<area>/`, and serve it from disk. See
[`tests/test_physical_clients.py`](../tests/test_physical_clients.py) and
`tests/fixtures/physical/`.

```py
from pathlib import Path
FIXTURES = Path(__file__).parent / "fixtures" / "physical"

def test_bluray_parse():
    html = (FIXTURES / "bluray_com_moon_17549.html").read_text(encoding="utf-8")
    # patch the client's fetch to return `html`, then assert on the parse
```

## The per-provider smoke contract

`tests/test_providers_smoke.py` runs each registered provider with an empty
`Signals` bag and no network:

- `is_available()` returns a `bool`.
- `lookup(signals)` returns `ProviderMatch` or `None`.
- `lookup_candidates(signals)` returns a list.

An empty bag stops a provider before its first request. Thus this test does not
cover a transport error: add that case to the tests of your provider.

The test reads the live registry. Thus a new provider is in the test without
more work, and a provider that returns the wrong type fails it.

## Tips

- Test the **unavailable** path too (missing key/dep → `is_available()` is
  `False`), the **no-results** path (`lookup` → `None`), and the **error** path
  (transport raises → `lookup` → `None`, with a warning logged).
- Use `match_quality` in assertions sparingly, prefer asserting on the emitted
  `external_ids` / `signals` fields, which are the contract callers depend on.
- Genre/field emission is guarded centrally
  (`tests/test_provider_genre_emission.py`), if your provider emits
  `content_genres`, make sure they come from `GENRE_*` constants.

---
[← Prev](add-provider.md) · [Home](index.md)
