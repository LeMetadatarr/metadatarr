# Troubleshooting
<!-- agent-hint
covers: empty answers, missing providers, mirrors, debug output
source: metadatarr/client.py, metadatarr/resolve/base.py, metadatarr/transport.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: getting-started.md, resolve.md
-->

## A provider returns nothing

Read `result.provider_errors` first. It lists each provider that failed.

```py
from mediavocab import MediaType, Signals
from metadatarr.resolve import resolve

result = resolve(Signals(title="Dune", medium=MediaType.BOOK))
for err in result.provider_errors:
    print(err.provider, err.stage, err.error_type, err.message)
```

An empty list means that each provider that was waited for ran cleanly. When a
catalogue match is accepted, `resolve()` does not wait for `youtube` and does
not list it; an `INFO` line names it. See
[provider errors](resolve.md#provider-errors--resultprovider_errors).

## A provider is not in the list

A provider whose package fails to import logs a `WARNING` on the
`metadatarr.resolve` logger. A package that is not installed, such as `pymal`,
logs at `DEBUG`. See [Providers](providers.md).

## A client returns `[]` or `None`

The JSON clients and `AnnasArchiveClient` turn a failed request into an empty
answer. The disc scrapers and `DiscogsClient.search` raise. See
[Failures](getting-started.md#failures).

To know which case you have, call the client inside
`metadatarr.transport.collect_failures`:

```py
from metadatarr import OpenLibraryClient
from metadatarr.transport import collect_failures

with collect_failures() as failures:
    hits = OpenLibraryClient().search("dune")
print(len(hits), failures)
```

An empty list of failures and no hits means that the source has no match. A
`pydantic.ValidationError` means that the reply does not fit the model: the
source changed its format. Report it as an issue.

## Anna's Archive returns nothing but the website works

- The mirrors can be blocked on your network. Open one in a browser.
- The page layout can differ. The parser needs a table with rows of at least 10
  cells.
- A mirror can send a challenge page to a program.

## A Servarr proxy returns an error

The proxies are public and can be down. Try again later.

## An OpenLibrary cover is a 1 pixel image

The cover service sends a placeholder with status 200 when it has no cover. Add
`?default=false` to the URL to get a 404.

## `BookInfoClient.get_book` returns `None`

The instance can have no record for one edition. Read it from the work:

```py
work = client.get_work(hit.work_id)
edition = next((b for b in work.books if b.foreign_id == hit.book_id), None)
```

## See each request

```python
import http.client
import logging

http.client.HTTPConnection.debuglevel = 1
logging.basicConfig(level=logging.DEBUG)
```

Then each request line and response status goes to the output.

---
[← Prev](transport.md) · [Home](index.md) · [Next →](add-provider.md)
