"""Micro-benchmark for mapping application during consolidation.

Run from a source checkout with its test dependencies installed::

    python examples/mappings_perf.py

The workload is synthetic and offline: 100 accepted matches and 1000 mapping
entries by default. Each repetition consolidates the same matches against the
same store, so the output shows both the first (cold) and later (warm) runs.
"""
from __future__ import annotations

import argparse
import statistics
import time
from typing import List, Tuple

from mediavocab import MediaType
from mediavocab.models import ExternalIds, Signals

from metadatarr.resolve import base
from metadatarr.resolve.base import ProviderMatch, consolidate
from metadatarr.resolve.entities import EntityRole
from metadatarr.resolve.mappings import MappingEntry, MappingStore


def build_store(mapping_count: int) -> MappingStore:
    """Build a store with distinct, deterministic mapping entries."""
    store = MappingStore()
    roles = list(EntityRole)
    for index in range(mapping_count):
        store.add(MappingEntry(
            role=roles[index % len(roles)],
            name=f"Benchmark entity {index}",
            identifiers={
                "benchmark_id": f"id-{index}",
                "benchmark_url": f"https://example.invalid/{index}",
            },
        ))
    return store


def build_matches(match_count: int) -> Tuple[List[ProviderMatch], Signals]:
    """Build accepted matches that exercise the mapping path."""
    local = Signals(title="Benchmark work", medium=MediaType.MOVIE)
    matches = [
        ProviderMatch(
            provider=f"benchmark-{index}",
            confidence=1.0 - (index % 10) * 0.01,
            signals=Signals(title="Benchmark work", medium=MediaType.MOVIE),
            external_ids=ExternalIds(extra={"benchmark_id": f"id-{index}"}),
        )
        for index in range(match_count)
    ]
    return matches, local


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--matches", type=int, default=100)
    parser.add_argument("--mappings", type=int, default=1000)
    parser.add_argument("--repeat", type=int, default=5)
    args = parser.parse_args()
    if args.matches < 1 or args.mappings < 0 or args.repeat < 1:
        parser.error("matches and repeat must be positive; mappings must be non-negative")

    store = build_store(args.mappings)
    matches, local = build_matches(args.matches)
    # consolidate() imports this wrapper at module load time. Replace the
    # wrapper with this hermetic store, leaving the global store untouched.
    base.apply_mappings = store.apply

    timings: List[float] = []
    accepted = 0
    for _ in range(args.repeat):
        started = time.perf_counter()
        result = consolidate(matches, local)
        timings.append((time.perf_counter() - started) * 1000.0)
        accepted = len(result.accepted)

    print(f"matches={args.matches} mappings={args.mappings} roles={len(EntityRole)} accepted={accepted}")
    for index, elapsed in enumerate(timings, start=1):
        print(f"run_{index}_ms={elapsed:.3f}")
    print(f"min_ms={min(timings):.3f}")
    print(f"median_ms={statistics.median(timings):.3f}")
    print(f"max_ms={max(timings):.3f}")


if __name__ == "__main__":
    main()
