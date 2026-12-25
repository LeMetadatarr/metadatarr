"""Provider lookup and candidate cache.

Wraps provider calls in a process-wide LRU cache. Hits *and* misses are
cached: a sentinel records "this provider has nothing for this input" so
we don't re-query the network for inputs we've already failed on.

Three key namespaces share one LRU instance:

- ``(provider_name, signals_json)`` for :func:`cached_lookup` single matches;
- ``("cand:" + provider_name, signals_json)`` for :func:`cached_candidates`
  candidate lists, including empty lists;
- ``("enrich:" + provider_name, external_ids_hash)`` for
  :func:`cached_enrich` enrichments.

``signals_json`` is the whole :class:`Signals` bag, not its ``signal_hash``:
providers send the raw title and artist upstream, so "Song" and "Song (Live)"
are different requests.

Entries have no expiry, but an answer with a failed request is kept for
:data:`FAILURE_TTL` seconds only. The others stay until the LRU evicts them,
``clear()`` is called, or a bypassed call replaces them.

The single-lookup and candidate namespaces are distinct, so a direct
:func:`cached_lookup` call and a candidate fan-out may each store their own
result. Inside :func:`metadatarr.transport.bypass_cache` reads are skipped
and the fresh result replaces the cached one.

The cache is opt-in. :func:`metadatarr.resolve.base.resolve` and
:func:`metadatarr.resolve.base.candidates` consult it; direct provider calls
remain uncached so unit tests stay deterministic.
"""
from __future__ import annotations

from collections import OrderedDict
from threading import Lock
from typing import TYPE_CHECKING, Optional, Tuple

import hashlib
import time

from mediavocab.models.signals import Signals

from metadatarr.transport import cache_bypassed, collect_failures, report_failure

if TYPE_CHECKING:
    from metadatarr.resolve.base import MetadataProvider, ProviderMatch
    from mediavocab.models import ExternalIds


# A small sentinel that indicates "we asked, and the provider returned None".
_MISS = object()

_DEFAULT_MAX = 1024

# seconds that an answer with a failed request is kept: our number
FAILURE_TTL = 60.0

_now = time.monotonic


class _LRU:
    """Tiny thread-safe LRU. Avoids functools.lru_cache because we want
    to expose ``clear`` and hit/miss counters to consumers and the keys
    aren't hashable in a way functools likes (Signals isn't hashable on its
    own, and we don't want callers to need to hash it themselves)."""

    def __init__(self, max_entries: int = _DEFAULT_MAX) -> None:
        self._max = max_entries
        self._data: "OrderedDict[Tuple[str, str], object]" = OrderedDict()
        self._lock = Lock()
        self.hits = 0
        self.misses = 0

    def get(self, key: Tuple[str, str]):
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
                self.hits += 1
                return self._data[key]
            self.misses += 1
            return None

    def put(self, key: Tuple[str, str], value) -> None:
        with self._lock:
            self._data[key] = value
            self._data.move_to_end(key)
            while len(self._data) > self._max:
                self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
            self.hits = 0
            self.misses = 0

    def __contains__(self, key) -> bool:
        with self._lock:
            return key in self._data

    def __len__(self) -> int:
        return len(self._data)


_CACHE = _LRU()


def cache() -> _LRU:
    """Return the global provider-lookup cache (for inspection / clear)."""
    return _CACHE


class _Failed:
    """An answer with a failed request, kept until :data:`FAILURE_TTL` ends."""

    def __init__(self, value: object, failures: list) -> None:
        # the name and the text: an exception would keep its frames alive
        self.value = value
        self.failures = [(type(failure).__name__, str(failure)) for failure in failures]
        self.until = _now() + FAILURE_TTL


def _recall(key: Tuple[str, str]):
    """The cached value of *key*, or None. A kept failed answer reports its
    failures again."""
    entry = None if cache_bypassed() else _CACHE.get(key)
    if not isinstance(entry, _Failed):
        return entry
    if _now() >= entry.until:
        return None
    for name, text in entry.failures:
        report_failure(type(name, (Exception,), {})(text))
    return entry.value


def _remember(key: Tuple[str, str], value: object, failures: list) -> None:
    _CACHE.put(key, _Failed(value, failures) if failures else value)


def cached_lookup(provider: "MetadataProvider",
                  signals: Signals) -> Optional["ProviderMatch"]:
    """Look up *signals* via *provider*, memoising both hits and misses."""
    key = (provider.name, signals.model_dump_json())
    hit = _recall(key)
    if hit is _MISS:
        return None
    if hit is not None:
        return hit  # cached ProviderMatch
    with collect_failures() as failed:
        result = provider.lookup(signals)
    # A raising call unwinds before this line: it is never cached.
    _remember(key, result if result is not None else _MISS, failed)
    return result


def cached_candidates(provider: "MetadataProvider",
                      signals: Signals) -> list["ProviderMatch"]:
    """Return *provider*'s candidates for *signals*, memoising hits and misses.

    An empty answer is cached too. Each call returns its own list, so a caller
    that sorts or extends it leaves the cached one alone.
    """
    key = ("cand:" + provider.name, signals.model_dump_json())
    found = _recall(key)
    if found is None:
        # A raising provider unwinds here, so failures are never cached and
        # the caller (the fan-out trap) sees the exception.
        with collect_failures() as failed:
            found = tuple(provider.lookup_candidates(signals) or ())
        _remember(key, found, failed)
    return list(found)


def _external_ids_hash(external_ids: "ExternalIds") -> str:
    """Stable hash of an ExternalIds payload, suitable as a cache key."""
    payload = external_ids.model_dump_json(exclude_none=True)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def cached_enrich(provider: "MetadataProvider",
                  external_ids: "ExternalIds") -> Optional["ExternalIds"]:
    """Run *provider*.enrich over *external_ids*, memoising both hits and
    misses. Uses the same LRU instance as :func:`cached_lookup` but a
    distinct ``"enrich:"``-prefixed key namespace so the two domains never
    collide."""
    key = ("enrich:" + provider.name, _external_ids_hash(external_ids))
    hit = _recall(key)
    if hit is _MISS:
        return None
    if hit is not None:
        return hit  # cached ExternalIds
    with collect_failures() as failed:
        result = provider.enrich(external_ids)
    # A raising call unwinds before this line: it is never cached.
    _remember(key, result if result is not None else _MISS, failed)
    return result
