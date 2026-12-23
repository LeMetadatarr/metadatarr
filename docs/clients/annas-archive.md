# AnnasArchiveClient
<!-- agent-hint
covers: book search on Anna's Archive mirrors
source: metadatarr/client.py, metadatarr/models.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: ../getting-started.md
-->

`AnnasArchiveClient` reads the HTML search page of Anna's Archive mirrors. The
site has shadow library content: you are responsible for your compliance with the
law and with the terms of the site.

```py
from metadatarr import AnnasArchiveClient

client = AnnasArchiveClient()
books = client.search("Project Hail Mary")
if books:
    print(f"{client.working_mirror}/md5/{books[0].md5}")
```

`search(query, timeout=15)` tries the mirrors of `client.mirrors` in order. It
parses the first reply with a 2xx status and stores that mirror in
`working_mirror`. The next call starts again at the top of the list. It returns
`[]` when no mirror answers.

## Mirrors

```python
from metadatarr import AnnasArchiveClient

for url in AnnasArchiveClient.DEFAULT_MIRRORS:
    print(url)
```

```text
https://annas-archive.se
https://annas-archive.li
https://annas-archive.pm
https://annas-archive.in
https://annas-archive.gl
https://annas-archive.pk
https://annas-archive.vg
https://annas-archive.gd
```

Mirrors change. Give your own list with `AnnasArchiveClient(mirrors=[...])`.

## `AnnasArchiveBook`

| Field | Content |
|---|---|
| `title` | the title in the table |
| `author` | the authors, one string |
| `md5` | the file hash, the same on each mirror |
| `formats` | upper case, such as `EPUB` |
| `language` | the language text of the site |
| `size` | a text such as `3.4MB` |
| `cover_url` | the image address as the page gives it |

## Limits

The client reads the columns by their header text, and by fixed positions when
the table has no header. It skips a row with less than 10 cells, or with no
title, author or cover link. A change of the page can give `[]` while the site
shows results.

---
[← Prev](openlibrary.md) · [Home](../index.md) · [Next →](bluray-com.md)
