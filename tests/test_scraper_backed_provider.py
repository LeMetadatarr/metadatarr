"""Unit tests for the optional-client provider base."""
from __future__ import annotations

import logging
from typing import Optional

import pytest
from mediavocab.models.signals import Signals
from metadatarr.resolve.base import MetadataProvider, ProviderMatch, ScraperBackedProvider


class _ImportErrorProvider(ScraperBackedProvider):
    name = "test_import_error"

    @staticmethod
    def _make_client():
        raise ImportError("optional dependency is missing")

    client_factory = _make_client

    def __init__(self) -> None:
        self.lookup_calls = 0
        super().__init__()

    def _lookup(self, signals: Signals) -> Optional[ProviderMatch]:
        self.lookup_calls += 1
        return None


class _InitErrorProvider(ScraperBackedProvider):
    name = "test_init_error"

    @staticmethod
    def _make_client():
        raise RuntimeError("client construction failed")

    client_factory = _make_client

    def _lookup(self, signals: Signals) -> Optional[ProviderMatch]:
        return None


class _AvailableProvider(ScraperBackedProvider):
    name = "test_available"

    @staticmethod
    def _make_client():
        return object()

    client_factory = _make_client

    def __init__(self) -> None:
        self.received = None
        super().__init__()

    def _lookup(self, signals: Signals) -> Optional[ProviderMatch]:
        self.received = signals
        return ProviderMatch(provider=self.name, confidence=0.5)


def test_import_error_marks_unavailable() -> None:
    provider = _ImportErrorProvider()

    assert provider.is_available() is False
    assert provider.lookup(Signals(title="Example")) is None
    assert provider.lookup_calls == 0


def test_init_error_marks_unavailable_and_logs(caplog) -> None:
    with caplog.at_level(logging.WARNING, logger="metadatarr.resolve"):
        provider = _InitErrorProvider()

    assert provider.is_available() is False
    assert "test_init_error client init failed" in caplog.text
    assert "client construction failed" in caplog.text


def test_available_delegates_to_lookup_impl() -> None:
    provider = _AvailableProvider()
    signals = Signals(title="Example")

    match = provider.lookup(signals)

    assert provider.is_available() is True
    assert provider.received is signals
    assert match is not None
    assert match.provider == provider.name


def test_client_injection_still_works() -> None:
    class FakeClient:
        value = "injected"

    class _InjectedProvider(_ImportErrorProvider):
        name = "test_injected"

        def _lookup(self, signals: Signals) -> Optional[ProviderMatch]:
            self.lookup_calls += 1
            return ProviderMatch(
                provider=self.name,
                confidence=0.5,
                signals=Signals(title=self._client.value),
            )

    provider = _InjectedProvider()
    provider._client = FakeClient()
    provider._available = True

    match = provider.lookup(Signals(title="Example"))

    assert provider.is_available() is True
    assert provider.lookup_calls == 1
    assert match is not None
    assert match.signals.title == "injected"


def test_subclass_without_lookup_impl_cannot_be_instantiated() -> None:
    class _Incomplete(ScraperBackedProvider):
        name = "test_incomplete"

    with pytest.raises(TypeError):
        _Incomplete()


def test_manual_provider_defaults_to_available() -> None:
    class _ManualProvider(MetadataProvider):
        name = "test_manual"

        def lookup(self, signals: Signals) -> Optional[ProviderMatch]:
            return None

    provider = _ManualProvider()

    assert provider.is_available() is True
    assert provider.lookup(Signals(title="Example")) is None
