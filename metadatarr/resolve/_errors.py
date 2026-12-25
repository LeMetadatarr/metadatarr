"""Structured diagnostics for swallowed provider failures.

The resolver fans out to many providers and, by contract, a single provider
blowing up must never break a resolve — the failure is swallowed and the run
continues with whatever the other providers returned. That contract is correct,
but a silently swallowed exception hides upstream schema drift: a ``KeyError``
from a changed API response looks identical to "this provider had no match".

:class:`ProviderError` records one swallowed failure so it can surface in
:class:`~metadatarr.resolve.base.ResolveResult`, and :func:`trap` is the context
manager the fan-out uses to log, record, and suppress those failures uniformly.
"""
from __future__ import annotations

import importlib.util
import logging
from contextlib import AbstractContextManager
from typing import List, Optional

from pydantic import BaseModel

from metadatarr.transport import _public_url, collect_failures

LOG = logging.getLogger("metadatarr.resolve")

_MAX_MESSAGE = 500


def log_unavailable(provider: str, exc: ImportError) -> None:
    """Log why ``provider`` does not load: DEBUG when its package is not
    installed, WARNING when an installed package fails to import."""
    missing = exc.name.split(".")[0] if isinstance(exc, ModuleNotFoundError) and exc.name else None
    level = logging.DEBUG if missing and importlib.util.find_spec(missing) is None else logging.WARNING
    LOG.log(level, "provider %s unavailable: %s", provider, exc)


class ProviderError(BaseModel):
    """One swallowed failure from a provider during fan-out."""

    provider: str
    stage: str
    """One of ``"lookup"``, ``"candidates"``, ``"search"``, ``"variants"``,
    ``"enrich"``, ``"offline"``."""
    error_type: str
    """The exception class name (``exc.__class__.__name__``)."""
    message: str
    """``str(exc)`` with key parameters masked, truncated to 500 characters."""


class trap(AbstractContextManager):
    """Context manager that traps a swallowed provider failure.

    Logs the exception at ``WARNING`` with the provider name and stage, appends
    a :class:`ProviderError` to *sink* when one is given, and suppresses the
    exception so the fan-out continues. ``KeyboardInterrupt`` and ``SystemExit``
    are never suppressed — they propagate untouched.

    ``list.append`` is atomic under the GIL, so a *sink* shared across worker
    threads needs no additional locking.
    """

    def __init__(self, provider_name: str, stage: str,
                 sink: Optional[List[ProviderError]] = None) -> None:
        self.provider_name = provider_name
        self.stage = stage
        self.sink = sink

    def __enter__(self) -> "trap":
        self._collecting = collect_failures()
        self._failures = self._collecting.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        self._collecting.__exit__(None, None, None)
        for failure in self._failures:  # logged where it was caught
            self._record(self.stage, failure)
        if exc is None:
            return False
        if not isinstance(exc, Exception):
            # BaseException-only failures (KeyboardInterrupt, SystemExit)
            # must propagate.
            return False
        # The default lookup_candidates() marks a failure of lookup() itself.
        stage = getattr(exc, "_metadatarr_stage", self.stage)
        LOG.warning("provider %s failed during %s: %s",
                    self.provider_name, stage, _public_url(str(exc)))
        self._record(stage, exc)
        return True

    def _record(self, stage: str, exc: Exception) -> None:
        if self.sink is not None:
            self.sink.append(ProviderError(
                provider=self.provider_name,
                stage=stage,
                error_type=exc.__class__.__name__,
                message=_public_url(str(exc))[:_MAX_MESSAGE],
            ))
