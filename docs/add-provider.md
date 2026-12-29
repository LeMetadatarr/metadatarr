# Adding a provider
<!-- agent-hint
covers: the steps to write and ship a resolver provider
source: metadatarr/resolve/base.py, metadatarr/resolve/providers/
generated: no
verify: python ../.github/scripts/check_examples.py
see: providers.md, testing.md
-->

A *provider* is a small adapter that, given a [`Signals`](resolve.md) bag,
returns a `ProviderMatch` with whatever cross-references it could resolve from
one upstream catalogue. Providers self-register on import, the resolver fans out
to every registered, available provider that matches the request's three routing
axes.

This page is the end-to-end checklist for writing one. For the runnable version
see [`examples/learn/08_writing_a_provider.py`](../examples/learn/08_writing_a_provider.py)
and [`examples/variant_custom_provider.py`](../examples/variant_custom_provider.py).

## The shape

Subclass `MetadataProvider`, fill in the class attributes, implement
`lookup()`, then `register()` an instance. A provider that wraps an optional
third-party client subclasses `ScraperBackedProvider` instead: the base owns
the import guard, `is_available()`, the availability check and the medium
check, and you implement only `_lookup()`. See
[Optional-client providers](#optional-client-providers-scraperbackedprovider).

```python
import requests
from typing import ClassVar, Optional, Set

from mediavocab import MediaType, PlaybackType, Signals, ExternalIds
from mediavocab.models.signals import match_quality
from mediavocab.taxonomy import GENRE_ANIME
from metadatarr.resolve.base import MetadataProvider, ProviderMatch, register
from metadatarr.transport import report_failure

import logging
LOG = logging.getLogger("metadatarr.resolve.providers.mycat")


class MyCatalogueProvider(MetadataProvider):
    name: ClassVar[str] = "mycat"                      # unique registry key
    media: ClassVar[Set[MediaType]] = {MediaType.MOVIE}
    playback_type: ClassVar[Set[PlaybackType]] = {PlaybackType.VIDEO}
    genre_filter: ClassVar[Set[str]] = set()          # e.g. {GENRE_ANIME}

    def lookup(self, signals: Signals) -> Optional[ProviderMatch]:
        if not signals.title:
            return None
        if signals.medium and signals.medium not in self.media:
            return None
        try:
            hit = _search_upstream(signals.title)        # your HTTP call
        except requests.RequestException as exc:
            report_failure(exc)
            LOG.warning("mycat lookup failed query=%r: %s", signals.title, exc)
            return None
        except Exception as exc:
            report_failure(exc)
            LOG.exception("mycat lookup unexpected error query=%r", signals.title)
            return None
        if hit is None:
            return None
        cand = Signals(title=hit.title, year=hit.year, medium=MediaType.MOVIE)
        return ProviderMatch(
            provider=self.name,
            confidence=0.8 * match_quality(signals, cand),
            signals=cand,
            external_ids=ExternalIds(imdb=hit.imdb, tmdb_movie=hit.tmdb_id),
        )


register(MyCatalogueProvider())
```

## Optional-client providers (`ScraperBackedProvider`)

A provider that wraps an optional third-party client subclasses
`ScraperBackedProvider` (in `metadatarr.resolve.base`) instead of
`MetadataProvider`. The base owns the optional-import guard, `is_available()`,
and the availability and medium checks in `lookup()`. You set `client_factory` and
implement `_lookup()`:

```py
from metadatarr.resolve import ScraperBackedProvider


class MyCatalogueProvider(ScraperBackedProvider):
    name: ClassVar[str] = "mycat"
    media: ClassVar[Set[MediaType]] = {MediaType.MOVIE}

    @staticmethod
    def _make_client():
        from some_optional_dep import Client      # the import happens in here
        return Client(token=os.environ["MYCAT_TOKEN"])

    client_factory = _make_client

    def _lookup(self, signals: Signals) -> Optional[ProviderMatch]:
        if not signals.title:
            return None
        hit = self._client.search(signals.title)  # the client is ready here
        ...
```

- `client_factory` performs the import inside itself. An `ImportError` marks
  the provider unavailable: a missing package logs at `DEBUG`, and an installed
  package that fails to import logs a `WARNING`. Any other exception logs a
  warning and marks it unavailable.
- The base `lookup()` returns `None` without calling `_lookup()` when the
  provider is unavailable, so `_lookup()` uses `self._client` directly.
- The base `lookup()` also returns `None` when `signals.medium` is set and is
  not in `media`. An empty `media` accepts every medium.
- Tests inject fakes as before: set `provider._client` and
  `provider._available` directly. Both are plain attributes.
- A provider that needs extra init state overrides `__init__` and calls
  `super().__init__()` first.
- Pure-HTTP providers with no optional dependency stay direct
  `MetadataProvider` subclasses. Do not force-fit them onto the base.

## Checklist

### 1. Declare identity and the three routing axes

| Attribute | Required | Purpose |
|---|---|---|
| `name` | **yes** | Unique key in the registry. `register()` raises if empty. |
| `media` | no | Which `MediaType` values you serve. Empty set = no restriction. |
| `playback_type` | no | Which `PlaybackType` values (`AUDIO`/`VIDEO`/`PAGED`/`INTERACTIVE`/`UNKNOWN`). Lets a `MediaType.GENERIC` query route to you by modality. |
| `genre_filter` | no | Genre tags (from `mediavocab.taxonomy`). Anime/manga gating uses this, **not** a fake `MediaType.ANIME`. |

A provider matches a request when **all three** gates pass. An empty set is no
gate. A provider with a `genre_filter` passes only when the request has one of
its genres. See `MetadataProvider.matches()` in
[`resolve/base.py`](../metadatarr/resolve/base.py).

### 2. `is_available()` → `bool`

Return `False` when the provider can't run: a missing optional dependency, an
unset API key/env var, or an unreachable required service. The resolver skips
unavailable providers silently: never raise here. The default implementation
returns `True`, so a provider with no custom availability needs no override.

```python
def is_available(self) -> bool:
    try:
        import some_optional_dep  # noqa: F401
    except ImportError:
        return False
    return bool(os.environ.get("MYCAT_TOKEN"))
```

`ScraperBackedProvider` subclasses do not implement this method: the base
class owns it (see
[Optional-client providers](#optional-client-providers-scraperbackedprovider)).

### 3. `lookup(signals)` → `ProviderMatch | None`, **never raises**

This is the error contract: the whole resolver is silent-failure by design:

- Return `None` when you have nothing (no title, no match).
- Return `None` for a medium that you do not serve. The resolver filters with
  `matches()`, but other consumers call `lookup()` directly.
  `ScraperBackedProvider` does this check for its subclasses.
- **Swallow, log, return `None`** on any error. Catch `requests.RequestException`
  with a `LOG.warning(... query=...)`, catch unexpected `Exception` with a final
  `LOG.exception(...)`, return `None` either way.
- In each of those `except` blocks, call
  `metadatarr.transport.report_failure(exc)`. The resolver then keeps the empty
  answer for 60 seconds only and lists the failure in `provider_errors`. A 404
  is an answer, and `report_failure` ignores it. If a 404 of your API is not an
  answer, pass an exception of your own that has no `response` and whose text
  does not start with `HTTP 404`.
- Report failures in the same way in `enrich()`.
- Never let an exception escape from `lookup()`: a direct caller may not catch
  it. `lookup_candidates()` can raise (section 6).

### 4. Confidence scale: 0.5 to 0.95

`ProviderMatch.confidence` ranks candidates and anchors consolidation
(strongest first). Use the band consistently:

| Range | When |
|---|---|
| **0.9 to 0.95** | Exact authoritative-ID hit, or a local/curated catalogue. |
| **0.7 to 0.85** | Strong-signal search (title + year/artist agree). |
| **0.5 to 0.6** | Fuzzy search, or an inherently noisy/unreliable source. |

Multiply your base confidence by `match_quality(signals, candidate_signals)` so
weak title/year/artist agreement scales the score down automatically.

### 5. Emit only canonical mediavocab values

Anything you put on `Signals` or `ExternalIds` must be a canonical mediavocab
value, never an ad-hoc string:

- `content_genres` ⊆ `mediavocab.taxonomy.KNOWN_GENRES`: use the `GENRE_*`
  constants (`GENRE_ANIME`, not `"anime"`).
- `picture_format` → `PictureFormat`, `programme_format` → `ProgrammeFormat`
  (news/documentary/talk-show/sports are **ProgrammeFormat**, not genres)
  `accessibility` → `AccessibilityKind`, `structure` → `Structure`.
- `source_format` is for distribution/container only (vinyl, blu-ray, vhs, …).

A guard test (`tests/test_provider_genre_emission.py`) asserts no provider emits
a non-`KNOWN_GENRES` genre string, so a stray literal fails CI.

### 6. Optional overrides

- `lookup_candidates(signals) -> List[ProviderMatch]`: override when the
  upstream API can cheaply rank multiple candidates and you want `consolidate()`
  to pick across providers (namesake bands, ambiguous people). Default wraps
  `lookup()`. Let a failed search raise here. If a 404 of the search means "no
  match", return `[]` for it. When a later request fails, pass the exception to
  `report_failure()` and return the other candidates. The resolver records both
  in `provider_errors`. It asks again on the next call after a raise, and after
  60 seconds for a reported failure.
- `list_variants(external_ids, signals) -> List[ProviderEntity]`: return
  release/cut/edition entities when `signals.include_variants=True`. Default
  `[]`.
- `enrich(external_ids) -> ExternalIds | None`: given IDs, derive *more* IDs
  without a free-text search (ID-keyed lookups). Return only the enrichment
  the framework merges it first-writer-wins. Default `None`.
- `search_kinds` and `search(kind, signals) -> List[SearchCandidate]`: answer
  searches by name for kinds outside the media kinds, such as `performer`,
  `studio` or `scene`. A candidates request with such a `kind` reaches only
  the providers that list it in `search_kinds`, and only those whose routing
  axes pass (a provider with a `genre_filter` answers only when the caller
  sends that genre). `signals.title` is the name to search. Each
  `SearchCandidate` carries `kind` (the kind asked for), `title`, `year`
  (`None` for people and companies), `ids` (`{scheme: value}` in the
  provider's own scheme names), `poster`, `overview`, `aliases`, `medium` and
  `attributes` when known. The default `search` returns `lookup_candidates` as search
  candidates, which is enough when the provider's title search already
  returns that kind; override it for anything else.

A relation entity (`ProviderEntity`) and a `SearchCandidate` both take
`attributes`: what the source states about the entity, keyed by attribute name
(`gender`, `ethnicity`, `orientation`, ...), values lower-case with
underscores. Leave out what the source does not state. When two providers name
the same entity, consolidation keeps the first provider's value for each key
and adds the keys only the second one states.

A failure that you catch in an override goes to `report_failure()`, as in
`lookup()`.

### 7. `register()`

Call `register(MyCatalogueProvider())` at module bottom. Built-in providers are
imported (and thus registered) by `metadatarr/resolve/providers/__init__.py`.
For an out-of-tree provider, either import your module before calling
`resolve()` or ship it as a plugin package (next section).

## Shipping a provider as a separate package

A provider can live in its own distribution and be discovered automatically.
Declare an entry point in the `metadatarr.providers` group. The entry point
names either a module or a callable that takes no arguments:

```toml
[project]
name = "metadatarr-example"
version = "0.1.0"
dependencies = ["metadatarr>=1.0.9a1"]

[project.entry-points."metadatarr.providers"]
example = "metadatarr_example.provider"          # a module, or
# example = "metadatarr_example:setup"           # a no-argument callable
```

```python
# metadatarr_example/provider.py
from metadatarr.resolve import MetadataProvider, register

class ExampleProvider(MetadataProvider):
    name = "example"
    def is_available(self): return True
    def lookup(self, signals): ...

register(ExampleProvider())
```

A plugin imports from `metadatarr.resolve` (`from metadatarr.resolve import
MetadataProvider, register`), never from the top-level `metadatarr` package.
Plugins load while `import metadatarr` is still running, so a top-level import
such as `from metadatarr import Signals` fails with a circular-import error and
the plugin is skipped.

metadatarr loads plugins once, after the built-in providers, when
`metadatarr.resolve.providers` is first imported. The loader imports the
module, or calls the callable, and expects it to call `register()` for each
provider it ships. Plugin providers use the same routing (`media`, `playback_type`,
`genre_filter`), availability checks and error contract as built-ins.

A plugin that fails to import or raises (including `SystemExit`) is logged at
ERROR level and skipped, and any provider it registered before failing is
removed; resolution continues without it. A plugin that registers a name that
is already taken does not replace the existing provider; the loader logs a
WARNING naming both and keeps the first. A built-in that a plugin removes
from the registry is restored with a WARNING. A plugin that registers
nothing, or only names that are already taken, is listed with an error. A provider whose `is_available()`
raises is logged once and treated as unavailable. `GET /providers` (and the Providers page of
the web UI) lists every plugin with its distribution, version and, if it
failed or registered nothing, the error. Set `METADATARR_DISABLE_PLUGINS=1` to skip plugin loading
entirely.

## Testing your provider

See [testing.md](testing.md) for the offline-fixture / mocked-HTTP pattern and
the parametrized per-provider smoke test every provider must pass.

---
[← Prev](troubleshooting.md) · [Home](index.md) · [Next →](testing.md)
