"""``signals_from_title``: the fields of a raw title, on top of what is known."""
from __future__ import annotations

from mediavocab import VariantKind
from mediavocab.models.signals import Signals

from metadatarr.resolve.title_parser import signals_from_title


def _fields(signals: Signals):
    return (signals.title, signals.year, signals.season, signals.episode,
            signals.variant_kind, signals.edition, signals.source_format)


def test_the_title_gives_its_fields():
    assert _fields(signals_from_title("Blade Runner (1982) Director's Cut Blu-ray")) == (
        "Blade Runner", 1982, None, None, VariantKind.DIRECTORS, "Director's Cut", "Blu-ray")
    assert _fields(signals_from_title("Dark S02E03")) == ("Dark", None, 2, 3, None, None, None)


def test_a_field_of_the_base_stays_and_the_title_fills_the_rest():
    signals = signals_from_title("Blade Runner (1982) Director's Cut Blu-ray",
                                 base=Signals(year=1990, artist="Ridley Scott"))
    assert signals.artist == "Ridley Scott"
    assert _fields(signals) == (
        "Blade Runner", 1990, None, None, VariantKind.DIRECTORS, "Director's Cut", "Blu-ray")
