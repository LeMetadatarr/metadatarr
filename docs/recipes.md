# Recipes
<!-- agent-hint
covers: tasks that use more than one client or call
source: metadatarr/client.py, metadatarr/transport.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: getting-started.md, resolve.md
-->

The blocks that call a source send live requests. You are responsible for the
terms of each source.

## ISBN to book data and cover

```py
from metadatarr import OpenLibraryClient

client = OpenLibraryClient()
edition = client.get_edition_by_isbn("9780061054884")
if edition:
    work = client.get_work(edition.work_keys[0]) if edition.work_keys else None
    cover = client.cover_url(edition.covers[0]) if edition.covers else None
    print(edition.title, edition.number_of_pages, cover)
    print(work.description if work else None)
```

## First answer from more than one source

```python
def first_nonempty(*calls):
    for call in calls:
        result = call()
        if result:
            return result
    return []

print(first_nonempty(lambda: [], lambda: ["second"]))
```

```text
['second']
```

```py
from metadatarr import BookInfoClient

gr, hc = BookInfoClient.goodreads(), BookInfoClient.hardcover()
hits = first_nonempty(lambda: gr.search("Dune"), lambda: hc.search("Dune"))
```

## Join two book backends

The two `BookInfoClient` instances have different ids. Join by title.

```py
from metadatarr import BookInfoClient

seen = {}
for client in (BookInfoClient.goodreads(), BookInfoClient.hardcover()):
    for hit in client.search("The Three-Body Problem")[:5]:
        work = client.get_work(hit.work_id)
        if work:
            seen.setdefault(work.title.lower().strip(), work)
```

## Async wrapper

The clients are synchronous. Run them in threads from async code.

```py
import asyncio
from metadatarr import ArrMetadataClient

arr = ArrMetadataClient()

async def main():
    return await asyncio.gather(*(
        asyncio.to_thread(arr.search_movie, title)
        for title in ("Dune", "Arrival")))

results = asyncio.run(main())
```

## Caching & sessions

Each client uses a shared session with rate limits for some hosts and an
optional disk cache. Set the environment variable to start the cache:

```bash
METADATARR_HTTP_CACHE=1 python your_script.py
```

See [HTTP transport](transport.md). `resolve()` also has a result cache in
memory, see [Entity resolution](resolve.md).

## Retry

The clients do not try again, and `ArrMetadataClient`, `BookInfoClient` and
`OpenLibraryClient` turn a failure into an empty answer. To try again, collect
the failures:

```py
import time
from metadatarr import OpenLibraryClient
from metadatarr.transport import collect_failures

client = OpenLibraryClient()
for attempt in range(3):
    with collect_failures() as failures:
        hits = client.search("dune")
    if not failures:
        break
    time.sleep(2 ** attempt)
```

## Many ISBNs

```py
from concurrent.futures import ThreadPoolExecutor
from metadatarr import OpenLibraryClient

client = OpenLibraryClient()
isbns = ["9780061054884", "9780441172719"]
with ThreadPoolExecutor(max_workers=4) as pool:
    for isbn, edition in zip(isbns, pool.map(client.get_edition_by_isbn, isbns)):
        print(isbn, edition.title if edition else "no answer")
```

## Best regional Blu-ray

`get_edition` gives the data to compare discs. Start from known ids, because
`BlurayComClient.search` can return `[]`.

```py
import time
from metadatarr.client import BlurayComClient

client = BlurayComClient()
rank = {"HDR10+": 3, "Dolby Vision": 2, "HDR10": 1}
discs = []
for disc_id in (149811,):  # your ids
    edition = client.get_edition(disc_id)
    time.sleep(1)
    if edition and edition.region in ("B", "Free"):
        discs.append(edition)
best = max(discs, key=lambda e: (rank.get(e.hdr or "", 0),
                                 e.video_bitrate_kbps or 0), default=None)
```

## One cut of a film

```py
from mediavocab import MediaType, Signals, VariantKind
from metadatarr.resolve import resolve

result = resolve(Signals(title="Apocalypse Now", medium=MediaType.MOVIE,
                         variant_kind=VariantKind.DIRECTORS))
print(result.external_ids.extra.get("dvdcompare_version"))
print(result.external_ids.extra.get("dvdcompare_version_diff"))
```

See [VariantKind](resolve.md#variantkind) for the rules.

## Find a VHS or LaserDisc release

```py
import time
from metadatarr.client import DiscogsClient

client = DiscogsClient()
for hit in client.search("Akira", fmt="VHS")[:5]:
    release = client.get_release(hit.id)
    time.sleep(1)
    if release:
        print(release.title, release.released, release.label_names)
```

## Route by request verb

A voice assistant knows the verb of the request. Give it as `playback_type`.

```python
from mediavocab import PlaybackType

VERBS = {"play": PlaybackType.AUDIO, "watch": PlaybackType.VIDEO,
         "read": PlaybackType.PAGED}
print(VERBS["read"].name)
```

```text
PAGED
```

```py
from mediavocab import MediaType, Signals
from metadatarr.resolve import resolve

result = resolve(Signals(title="The Hobbit", medium=MediaType.BOOK,
                         playback_type=VERBS["read"]))
```

A provider with no `playback_type` set takes every value. See
[Providers](providers.md).

## Your own client

Write one class for the source, with one method for each request and a Pydantic
model for each reply. See `OpenLibraryClient` in `metadatarr/client.py`.

---
[← Prev](models.md) · [Home](index.md) · [Next →](troubleshooting.md)
