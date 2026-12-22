"""Step 9 — caching and performance.

Provider responses are cached in-memory. Single lookups use
``(provider.name, signals.model_dump_json())`` keys. Candidate lists use
``("cand:" + provider.name, signals.model_dump_json())`` keys, including lists
from providers that override ``lookup_candidates()``. A second resolve()
call with equal signals hits the cache instead of the network.

HTTP requests flow through a shared session (``metadatarr.transport``)
that adds per-host rate limiting and an opt-in disk cache. Enable the
disk cache by setting ``METADATARR_HTTP_CACHE=1`` before running — no
code change is required. See ``docs/transport.md`` for details.
"""
from time import perf_counter

from mediavocab import MediaType, Signals
from metadatarr.resolve import resolve
from metadatarr.resolve._cache import cache


def time_it(label: str, fn) -> float:
    t0 = perf_counter()
    fn()
    dt = perf_counter() - t0
    print(f"  {label:<24} {dt*1000:7.1f} ms")
    return dt


def main() -> None:
    sig = Signals(title="OK Computer", artist="Radiohead",
                  medium=MediaType.MUSIC)

    print("Resolving 'OK Computer' three times:")
    cold = time_it("1st call (cold cache)",   lambda: resolve(sig))
    warm = time_it("2nd call (warm cache)",   lambda: resolve(sig))
    warm2 = time_it("3rd call (warm cache)", lambda: resolve(sig))

    speedup = cold / max(warm, 1e-9)
    print(f"\nCache speedup on the 2nd call: {speedup:.0f}×")
    print("  (in-memory cache hit: every provider returns instantly)")
    print(f"\nCache stats: {cache().hits} hits, {cache().misses} misses, "
          f"{len(cache())} entries")
    print("\nSingle lookups use (provider.name, signals as JSON) keys.")
    print("Candidate lists use ('cand:' + provider.name, signals as JSON) keys.")
    print("Change any identity field on Signals (title, year, runtime, …)")
    print("and the hash changes, so the cache misses.")


if __name__ == "__main__":
    main()
