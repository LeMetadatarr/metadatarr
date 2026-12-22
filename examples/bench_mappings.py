"""Benchmark the identity-mapping step of ``consolidate``.

Builds a synthetic store and synthetic matches, then times the mapping step
alone and ``consolidate`` as a whole. It needs no network and does not read the
user's ``mappings.toml``. Times are CPU time, and the best run counts, so other
load on the machine has little effect.

Run::

    python examples/bench_mappings.py
    python examples/bench_mappings.py --matches 100 --mappings 1000 --repeat 50
"""
from __future__ import annotations

import argparse
import time
from typing import Callable, List

from mediavocab.models import ExternalIds
from mediavocab.models.signals import Signals

from metadatarr.resolve import mappings
from metadatarr.resolve.base import ProviderMatch, consolidate
from metadatarr.resolve.entities import EntityRole


def build_store(count: int) -> mappings.MappingStore:
    """A store with ``count`` artist entries, three identifiers each."""
    store = mappings.MappingStore()
    for i in range(count):
        store.add(mappings.MappingEntry(
            EntityRole.ARTIST, f"Artist {i}",
            {
                "musicbrainz_artist": f"mbid-{i}",
                "bandcamp_artist_url": f"https://artist{i}.bandcamp.com/",
                "soundcloud_artist_url": f"https://soundcloud.com/artist{i}",
            }))
    return store


def build_matches(count: int, mapping_count: int) -> List[ProviderMatch]:
    """``count`` matches; every second one shares a URL with a mapping."""
    out = []
    for i in range(count):
        slug = f"artist{i % mapping_count}" if i % 2 == 0 else f"unmapped{i}"
        out.append(ProviderMatch(
            provider=f"provider{i}", confidence=0.9,
            signals=Signals(title="Same Title"),
            external_ids=ExternalIds(
                imdb=f"tt{i:07d}",
                extra={"bandcamp_artist_url": f"https://{slug}.bandcamp.com"})))
    return out


def best_ms(fn: Callable[[], object], repeat: int) -> float:
    """Lowest CPU time of ``fn`` in milliseconds over ``repeat`` runs."""
    samples = []
    for _ in range(repeat):
        start = time.process_time()
        fn()
        samples.append((time.process_time() - start) * 1000)
    return min(samples)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--matches", type=int, default=100)
    parser.add_argument("--mappings", type=int, default=1000)
    parser.add_argument("--repeat", type=int, default=50)
    args = parser.parse_args()

    matches = build_matches(args.matches, args.mappings)
    local = Signals(title="Same Title")

    def per_role() -> None:
        for m in matches:
            ids = m.external_ids
            for role in EntityRole:
                ids = mappings.apply_mappings(role, ids)

    print(f"{args.matches} matches, {len(EntityRole)} roles, best of {args.repeat} runs, CPU ms")
    steps = [
        ("mapping step, one call per role", per_role),
        ("mapping step, apply_all_mappings",
         lambda: [mappings.apply_all_mappings(m.external_ids) for m in matches]),
        ("consolidate", lambda: consolidate(matches, local)),
    ]
    for count in (0, args.mappings):
        mappings._STORE = build_store(count)
        print(f"{count} mappings in the store")
        for label, step in steps:
            print(f"  {label:<32} {best_ms(step, args.repeat):7.2f}")


if __name__ == "__main__":
    main()
