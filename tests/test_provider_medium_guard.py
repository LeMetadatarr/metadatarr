"""Which built-in providers query their source when ``lookup()`` is called directly.

Consumers call ``provider.lookup()`` without the resolver's ``matches()``
routing, so each provider rejects a medium that it does not serve.
"""
from __future__ import annotations

import socket
import sys

import pytest

from mediavocab import MediaType
from mediavocab.models.signals import Signals
from metadatarr.resolve import all_providers

PROVIDERS = sorted(
    (p for p in all_providers().values()
     if type(p).__module__.startswith("metadatarr.resolve.providers.")),
    key=lambda p: p.name,
)

QUERYING = {
    MediaType.GENERIC: {"bluray_com", "discogs", "dvdcompare", "tmdb", "tvdb",
                        "wikidata", "youtube"},
    MediaType.GAME: {"bluray_com", "discogs", "dvdcompare", "tmdb", "tvdb",
                     "wikidata"},
}

_GLOBALS = ("_SESSION", "_http", "search_yt", "search_yt_music", "TMDBClient")


class _Outbound:
    """Stands in for every client and session; records any use."""

    def __init__(self) -> None:
        self.used = False

    def __getattr__(self, name):
        return self

    def __call__(self, *args, **kwargs):
        self.used = True
        raise ConnectionError("offline")


def queries(provider, medium, monkeypatch) -> bool:
    outbound = _Outbound()
    for attr in ("_client", "_ol"):
        monkeypatch.setattr(provider, attr, outbound, raising=False)
    monkeypatch.setattr(provider, "_available", True, raising=False)
    module = sys.modules[type(provider).__module__]
    for attr in _GLOBALS:
        if hasattr(module, attr):
            monkeypatch.setattr(module, attr, outbound)
    monkeypatch.setitem(sys.modules, "pymal", outbound)
    monkeypatch.setattr(socket, "getaddrinfo", outbound)
    monkeypatch.setattr(socket.socket, "connect", outbound)
    monkeypatch.setenv("TMDB_API_KEY", "test")
    monkeypatch.setenv("TVDB_API_KEY", "test")
    try:
        provider.lookup(Signals(title="Dune", artist="Frank Herbert", medium=medium))
    except ConnectionError:
        pass
    return outbound.used


@pytest.mark.parametrize("medium", list(QUERYING), ids=lambda m: m.name)
@pytest.mark.parametrize("provider", PROVIDERS, ids=lambda p: p.name)
def test_direct_lookup_queries_only_served_mediums(provider, medium, monkeypatch):
    assert queries(provider, medium, monkeypatch) == (provider.name in QUERYING[medium])
