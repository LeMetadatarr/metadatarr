"""Shared HTTP transport for every first-party request in the package.

A single :func:`make_session` builds a :class:`requests.Session` whose adapter
provides two things every provider and client benefits from:

- **Per-host rate limiting** — a process-wide :class:`HostRateLimiter` spaces
  requests to throttled hosts (see :data:`BUILTIN_RATE_LIMITS`), so the
  concurrent fan-out cannot burst a single host through several providers that
  share it.
- **Opt-in disk caching** — GET/HEAD responses with status ``200`` are stored
  on disk when ``METADATARR_HTTP_CACHE`` is set, using stdlib only (hashlib,
  json, base64).

Scope: this applies to HTTP issued directly by this package. Providers whose
network access happens inside sibling libraries reach the network through those
libraries' own sessions and are not covered here.

Environment variables
---------------------
``METADATARR_HTTP_CACHE``
    Set to ``1`` or any non-empty string to enable disk caching.  May also be
    set to an explicit cache directory path (e.g. ``/tmp/my_cache``); otherwise
    ``~/.cache/metadatarr/http`` is used.

``METADATARR_HTTP_CACHE_TTL``
    Cache TTL in seconds.  Defaults to ``86400`` (24 h).
    Set to ``0`` to cache indefinitely.
"""
from __future__ import annotations

import base64
import contextlib
import contextvars
import hashlib
import json
import logging
import os
import re
import threading
import time
from functools import lru_cache
from pathlib import Path
from typing import Callable, Dict, Iterator, Optional, Tuple
from urllib.parse import quote_plus, urlsplit

import requests
import requests.adapters

from metadatarr.version import __version__

LOG = logging.getLogger("metadatarr.transport")

_DEFAULT_CACHE_DIR = Path.home() / ".cache" / "metadatarr" / "http"
_DEFAULT_TTL = 86400

# Sent by every session unless a call overrides it; never carries an email.
USER_AGENT = f"metadatarr/{__version__} (+https://github.com/LeMetadatarr/metadatarr)"

# True inside :func:`bypass_cache`: cache reads are skipped and fresh results
# are written back. A context variable, so it follows a request into the
# provider fan-out threads (see ``resolve.base._run_pool``) and nowhere else.
_BYPASS = contextvars.ContextVar("metadatarr_cache_bypass", default=False)


@contextlib.contextmanager
def bypass_cache(active: bool = True) -> Iterator[None]:
    """Skip cache reads (HTTP disk cache and provider lookup cache) for the
    calls made inside this block; fresh responses still refresh the caches."""
    token = _BYPASS.set(bool(active))
    try:
        yield
    finally:
        _BYPASS.reset(token)


def cache_bypassed() -> bool:
    """True inside a :func:`bypass_cache` block."""
    return _BYPASS.get()


# the failed requests of the lookup that runs; follows the same threads as _BYPASS
_FAILURES = contextvars.ContextVar("metadatarr_failures", default=None)


def report_failure(exc: Exception) -> None:
    """Call this where a failed request becomes an empty answer: the answer is
    then not cached, and the failure shows in ``provider_errors``. A 404 is an
    answer."""
    # the HTTP errors of requests and of curl_cffi both carry the response
    status = getattr(getattr(exc, "response", None), "status_code", None)
    # py_bandcamp raises a ValueError: with ``status``, or with the code in its text
    missing = 404 in (status, getattr(exc, "status", None)) or str(exc).startswith("HTTP 404 ")
    failures = _FAILURES.get()
    if failures is not None and not missing:
        failures.append(exc)


@contextlib.contextmanager
def collect_failures() -> Iterator[list]:
    """The failures that :func:`report_failure` records inside this block. An
    enclosing block gets them too."""
    outer, failures = _FAILURES.get(), []
    token = _FAILURES.set(failures)
    try:
        yield failures
    finally:
        _FAILURES.reset(token)
        if outer is not None:
            outer.extend(failures)


def _ttl_from_env() -> Optional[int]:
    """Configured cache TTL in seconds; ``None`` means no expiry."""
    ttl_raw = os.environ.get("METADATARR_HTTP_CACHE_TTL", str(_DEFAULT_TTL)).strip()
    try:
        ttl_val = int(ttl_raw)
    except ValueError:
        LOG.warning("Invalid METADATARR_HTTP_CACHE_TTL %r — using default", ttl_raw)
        return _DEFAULT_TTL
    return ttl_val if ttl_val > 0 else None

# Defense-in-depth: any request issued through a session built by
# make_session() gets this timeout unless the caller passed an explicit one.
# Without it, a call site that omits ``timeout=`` (easy to do, and the
# default `requests` behaviour) can block forever on a black-holed host —
# same failure mode as the provider fan-out hang, just one layer down.
_DEFAULT_REQUEST_TIMEOUT = 15.0

# Minimum seconds between requests per host, from each service's published
# policy.  Unlisted hosts are not throttled (default interval 0.0).
BUILTIN_RATE_LIMITS: Dict[str, float] = {
    "musicbrainz.org": 1.0,   # https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting — 1 req/s
    "api.discogs.com": 1.0,   # https://www.discogs.com/developers — 60 req/min authenticated
    "www.wikidata.org": 0.5,  # https://www.wikidata.org/wiki/Wikidata:Data_access — courteous 2 req/s
}


# ---------------------------------------------------------------------------
# Per-host rate limiter
# ---------------------------------------------------------------------------

class HostRateLimiter:
    """Per-host minimum-interval limiter (thread-safe).

    Blocks the calling thread until the host's interval has elapsed. The next
    permitted moment is reserved under the lock and the sleep happens outside
    it, so concurrent callers to the same host queue rather than collide.
    """

    def __init__(self, default_interval: float = 0.0,
                 per_host: Optional[Dict[str, float]] = None,
                 time_func: Callable[[], float] = time.monotonic,
                 sleep_func: Callable[[float], None] = time.sleep) -> None:
        self._default = default_interval
        self._per_host: Dict[str, float] = dict(per_host or {})
        self._last: Dict[str, float] = {}
        self._lock = threading.Lock()
        self._time = time_func
        self._sleep = sleep_func

    def set_interval(self, host: str, interval: float) -> None:
        with self._lock:
            self._per_host[host.lower()] = interval

    def tighten(self, host: str, interval: float) -> float:
        """Raise the interval of *host* to *interval*; a lower one changes
        nothing. Returns the interval that holds."""
        host = host.lower()
        with self._lock:
            kept = self._per_host[host] = max(interval, self._per_host.get(host, self._default))
        return kept

    def wait(self, host: str, allowance: Optional[float] = None) -> None:
        """Block until *host* may be asked again. *allowance* is the interval of a
        caller whose own limit differs from the shared one."""
        host = host.lower()
        with self._lock:
            interval = self._per_host.get(host, self._default) if allowance is None else allowance
            if interval <= 0:
                return
            now = self._time()
            last = self._last.get(host)
            earliest = now if last is None else last + interval
            if earliest <= now:
                self._last[host] = now
                return
            # Reserve this host's slot before releasing the lock so a peer
            # thread queues behind us instead of racing to the same instant.
            self._last[host] = earliest
            sleep_for = earliest - now
        self._sleep(sleep_for)


# masking too much only shortens a log line, so any name that ends like a key counts
_SECRET_PARAM = re.compile(
    r"([?&;#](?:[\w.%\[\]-]*(?:key|token|secret|passw(?:or)?d|pwd|signature|credentials?)"
    r"|sig|auth|authorization|jwt|sid|session_?id)(?:\[\]|%5B%5D)?=)[^&;#\s'\"]+",
    re.IGNORECASE)


def _public_url(url: str) -> str:
    """*url* with its credential parameters masked, for logs and files."""
    return _SECRET_PARAM.sub(r"\1***", url)


class _HideKeys(logging.Filter):
    """Masks the keys that this package sends; a log line without one stays as
    it is."""

    pairs: frozenset = frozenset()  # "name=value", as in a URL

    def filter(self, record):
        try:
            message = masked = record.getMessage()
        except Exception:
            return True  # a malformed call is for the handler to report
        for pair in self.pairs:
            name = pair.partition("=")[0]
            masked = re.sub(re.escape(pair) + r"(?![^&;#\s'\"])", lambda m: f"{name}=***", masked)
        if masked != message:
            record.msg, record.args = masked, None
        return True


_LOG_FILTER = _HideKeys()
_LOG_LOCK = threading.Lock()
# the loggers that print the path of a request
_URL_LOGGERS = ("urllib3.connectionpool", "urllib3.util.retry")


def _hide_from_log(url: str) -> None:
    """Keep the credential parameters of *url* out of the urllib3 log."""
    pairs = {m.group(0)[1:] for m in _SECRET_PARAM.finditer(url)}
    if pairs:
        with _LOG_LOCK:
            _LOG_FILTER.pairs |= pairs
        for name in _URL_LOGGERS:
            logging.getLogger(name).addFilter(_LOG_FILTER)  # once


def tmdb_auth(key: str) -> Tuple[Dict[str, str], Dict[str, str]]:
    """``(params, headers)`` that send *key* to TMDB. A v4 token (a JWT) goes
    in the ``Authorization`` header; TMDB takes a v3 key only in the query."""
    if key.startswith("eyJ") and key.count(".") == 2:
        return {}, {"Authorization": f"Bearer {key}"}
    if key:
        _hide_from_log("?api_key=" + quote_plus(key))
    return {"api_key": key}, {}


# written after a complete purge, so later processes do not read every entry again
_PURGED_MARKER = ".secrets-purged"
_ENTRY_NAME = re.compile(r"[0-9a-f]{40}")  # the name of a cache entry


@lru_cache(maxsize=None)
def _purge_secrets(directory: Path) -> None:
    """Once for each cache directory, delete the entries that hold a URL with a
    credential. A purge that does not finish runs again in the next process."""
    marker = directory / _PURGED_MARKER
    if marker.exists():
        return
    complete = True
    for path in directory.glob("*.json"):
        try:
            try:
                entry = json.loads(path.read_text(encoding="utf-8"))
                stale = "content_b64" in entry and _public_url(entry["url"]) != entry["url"]
            except ValueError:  # a cut entry may hold a key, and nothing can read it
                stale = bool(_ENTRY_NAME.fullmatch(path.stem))
            except (KeyError, TypeError):  # not an entry of this cache
                continue
            if stale:
                path.unlink(missing_ok=True)
        except OSError:
            complete = False
    if complete:
        try:
            marker.touch()
        except OSError:  # a read-only directory
            pass


# ---------------------------------------------------------------------------
# Disk cache
# ---------------------------------------------------------------------------

def _resolve_dir(env_value: str) -> Path:
    v = env_value.strip()
    if v and v not in ("1", "true", "yes", "on"):
        return Path(v).expanduser()
    return _DEFAULT_CACHE_DIR


def _cache_key(method: str, url: str, body: Optional[bytes],
               authorization: Optional[str] = None) -> str:
    h = hashlib.sha1()
    h.update(method.upper().encode())
    h.update(url.encode())
    if body:
        h.update(body if isinstance(body, bytes) else str(body).encode())
    # a token names its account; a signature (Podcast Index) changes each time
    if authorization and authorization.startswith("Bearer "):
        h.update(authorization.encode())
    return h.hexdigest()


def _make_response(entry: dict) -> requests.Response:
    """Reconstruct a minimal :class:`requests.Response` from a cache entry."""
    from requests.structures import CaseInsensitiveDict

    r = requests.Response()
    r.status_code = entry["status_code"]
    r.headers = CaseInsensitiveDict(entry.get("headers", {}))
    r.encoding = entry.get("encoding") or "utf-8"
    r.url = entry.get("url", "")
    r._content = base64.b64decode(entry["content_b64"])
    r._content_consumed = True
    return r


class DiskCache:
    """On-disk store for GET/HEAD responses, keyed by method+url+body."""

    def __init__(self, directory: Path, ttl: Optional[int]) -> None:
        self.directory = directory
        self.ttl = ttl  # None = no expiry
        self.directory.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        return self.directory / f"{key}.json"

    def get(self, method: str, url: str, body: Optional[bytes],
            authorization: Optional[str] = None) -> Optional[requests.Response]:
        _purge_secrets(self.directory)
        path = self._path(_cache_key(method, url, body, authorization))
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None
        if self.ttl:
            age = time.time() - data.get("ts", 0)
            if age > self.ttl:
                try:
                    path.unlink()
                except OSError:
                    pass
                return None
        LOG.debug("http_cache HIT  %s", _public_url(url))
        return _make_response(data)

    def discard(self, method: str, url: str, body: Optional[bytes]) -> None:
        try:
            self._path(_cache_key(method, url, body)).unlink()
        except OSError:
            pass

    def store(self, method: str, url: str, body: Optional[bytes],
              response: requests.Response,
              authorization: Optional[str] = None) -> None:
        _purge_secrets(self.directory)
        path = self._path(_cache_key(method, url, body, authorization))
        try:
            entry = {
                "ts": time.time(),
                "status_code": response.status_code,
                "headers": dict(response.headers),
                "encoding": response.encoding,
                "url": _public_url(response.url),
                "content_b64": base64.b64encode(response.content).decode("ascii"),
            }
            path.write_text(json.dumps(entry, separators=(",", ":")), encoding="utf-8")
        except Exception as exc:
            LOG.debug("http_cache write failed: %s", exc)


def _cache_from_env() -> Optional[DiskCache]:
    """Build a :class:`DiskCache` from the environment, or ``None`` if off."""
    env = os.environ.get("METADATARR_HTTP_CACHE", "").strip()
    if not env:
        return None
    ttl = _ttl_from_env()
    cache = DiskCache(_resolve_dir(env), ttl)
    LOG.info("HTTP cache enabled: path=%s ttl=%s",
             cache.directory, f"{ttl}s" if ttl else "∞")
    return cache


# ---------------------------------------------------------------------------
# Adapter + session factory
# ---------------------------------------------------------------------------

# Shared across every session so per-host spacing is coordinated process-wide.
_GLOBAL_LIMITER = HostRateLimiter(per_host=BUILTIN_RATE_LIMITS)


class CachingRateLimitedAdapter(requests.adapters.HTTPAdapter):
    """HTTPAdapter that applies :meth:`HostRateLimiter.wait` before each send
    and serves/writes the disk cache for GET/HEAD ``200`` responses."""

    def __init__(self, limiter: HostRateLimiter,
                 cache: Optional[DiskCache] = None,
                 allowances: Optional[Dict[str, float]] = None, **kwargs) -> None:
        self._limiter = limiter
        self._allowances = dict(allowances or {})
        self._cache = cache
        super().__init__(**kwargs)

    def send(self, request, **kwargs):  # type: ignore[override]
        # `requests` treats an omitted/None timeout as "wait forever". Force
        # a bounded default so a call site that forgot `timeout=` still
        # can't hang the calling thread indefinitely.
        kwargs.setdefault("timeout", _DEFAULT_REQUEST_TIMEOUT)
        if kwargs["timeout"] is None:
            kwargs["timeout"] = _DEFAULT_REQUEST_TIMEOUT

        _hide_from_log(request.url)
        host = urlsplit(request.url).netloc.lower()
        cacheable = self._cache is not None and request.method.upper() in ("GET", "HEAD")
        if not cacheable:
            self._limiter.wait(host, self._allowances.get(host))
            return self._send_masked(request, **kwargs)

        authorization = request.headers.get("Authorization")
        hit = None if cache_bypassed() else self._cache.get(
            request.method, request.url, request.body, authorization)
        if hit is not None:
            return hit
        LOG.debug("http_cache MISS %s", _public_url(request.url))
        self._limiter.wait(host, self._allowances.get(host))  # a cached answer costs no slot
        response = self._send_masked(request, **kwargs)
        if response.status_code == 200:
            self._cache.store(request.method, request.url, request.body, response,
                              authorization)
        return response

    def _send_masked(self, request, **kwargs):
        """Send, with no credential in the URL of an error or of the response,
        which ``raise_for_status`` quotes."""
        try:
            response = super().send(request, **kwargs)
        except requests.RequestException as exc:
            text = str(exc)
            if _public_url(text) == text:
                raise
            raise type(exc)(_public_url(text), request=exc.request) from None
        response.url = _public_url(response.url)
        return response


def make_session(rate_limits: Optional[Dict[str, float]] = None,
                 allowances: Optional[Dict[str, float]] = None) -> requests.Session:
    """Build a :class:`requests.Session` mounting :class:`CachingRateLimitedAdapter`
    on ``http://`` and ``https://``.

    *rate_limits* registers per-host minimum intervals (seconds) on the shared
    limiter. It can only tighten a host: the longest interval any caller gave
    applies. *allowances* are the intervals of this session alone, for a caller
    whose key has its own limit; they change nothing for other sessions.
    """
    for host, interval in (rate_limits or {}).items():
        kept = _GLOBAL_LIMITER.tighten(host, interval)
        if kept > interval:
            LOG.warning("rate_limits: %s keeps its shared interval of %s s, %s s is ignored; "
                        "allowances= gives one session its own limit", host, kept, interval)

    adapter = CachingRateLimitedAdapter(
        _GLOBAL_LIMITER, _cache_from_env(),
        {host.lower(): interval for host, interval in (allowances or {}).items()})
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


def discard_cached(session: requests.Session, response: requests.Response) -> None:
    """Drop the disk-cache entry behind *response*.

    A provider calls this when a ``200`` answer parsed to nothing usable, so an
    empty or malformed body does not hide a later good answer for the whole TTL.
    """
    adapter = session.get_adapter(response.url)
    cache = getattr(adapter, "_cache", None)
    if cache is not None:
        cache.discard("GET", response.url, None)


# ---------------------------------------------------------------------------
# Cache maintenance utilities
# ---------------------------------------------------------------------------

def clear() -> int:
    """Delete all cached response files. Returns the number of files removed."""
    d = _resolve_dir(os.environ.get("METADATARR_HTTP_CACHE", ""))
    if not d.is_dir():
        return 0
    count = 0
    for p in d.glob("*.json"):
        try:
            p.unlink()
            count += 1
        except OSError:
            pass
    LOG.info("HTTP cache cleared: %d file(s) removed from %s", count, d)
    return count


def _total_size(files) -> int:
    """Sum file sizes, skipping files removed between listing and stat."""
    total = 0
    for f in files:
        try:
            total += f.stat().st_size
        except OSError:
            pass
    return total


def info() -> dict:
    """Return a dict describing the current cache state."""
    env = os.environ.get("METADATARR_HTTP_CACHE", "").strip()
    d = _resolve_dir(env or "1")
    files = list(d.glob("*.json")) if d.is_dir() else []
    return {
        "enabled": bool(env),
        "path": str(d),
        "ttl": _ttl_from_env(),
        "entries": len(files),
        "size_bytes": _total_size(files),
    }
