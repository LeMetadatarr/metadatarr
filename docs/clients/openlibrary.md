# OpenLibraryClient
<!-- agent-hint
covers: works, editions, authors and covers from OpenLibrary
source: metadatarr/client.py, metadatarr/models.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: ../getting-started.md
-->

`OpenLibraryClient` reads the
[OpenLibrary REST API](https://openlibrary.org/developers/api). It needs no key.
You are responsible for the terms of the site.

OpenLibrary has three record types:

| Record | Id | Meaning |
|---|---|---|
| Work | `OL45804W` | a book, all printings |
| Edition | `OL32848840M` | one printing |
| Author | `OL34184A` | a person |

## Methods

| Method | Returns | Request |
|---|---|---|
| `search(query, limit=10)` | `list[OpenLibrarySearchHit]` | `/search.json?q=&limit=` |
| `get_work(work_id)` | `OpenLibraryWork` or `None` | `/works/{id}.json` |
| `get_edition(edition_id)` | `OpenLibraryEdition` or `None` | `/books/{id}.json` |
| `get_edition_by_isbn(isbn)` | `OpenLibraryEdition` or `None` | `/isbn/{isbn}.json` |
| `get_author(author_id)` | `OpenLibraryAuthor` or `None` | `/authors/{id}.json` |

The get methods take a bare id or a key such as `/works/OL45804W`. The models
remove the prefix from keys, except from `work_key` of a search hit: use its
`work_id`.

```py
from metadatarr import OpenLibraryClient

client = OpenLibraryClient()
hits = client.search("the dispossessed le guin", limit=3)
if hits:
    print(hits[0].title, hits[0].first_publish_year, hits[0].author_names)
    work = client.get_work(hits[0].work_id)

edition = client.get_edition_by_isbn("9780061054884")
if edition:
    print(edition.title, edition.publishers, edition.work_keys)
```

`search` takes the query syntax of the site, such as `title:dune author:herbert`
or `isbn:9780441172719`. A general query has a very large number of results, so
keep `limit` small.

## Covers

`cover_url` builds an image URL and sends no request. A size other than `S`, `M`
or `L` gives `L`.

```python
from metadatarr import OpenLibraryClient

print(OpenLibraryClient.cover_url(8231856, size="M"))
```

```text
https://covers.openlibrary.org/b/id/8231856-M.jpg
```

## Models

- `OpenLibrarySearchHit`: `work_key`, `work_id`, `title`, `author_names`,
  `author_keys`, `first_publish_year`, `edition_count`, `cover_id`,
  `cover_edition_key`, `isbn`, `language`.
- `OpenLibraryWork`: `key`, `title`, `description`, `subjects`, `covers`,
  `first_publish_date`, `author_keys`.
- `OpenLibraryEdition`: `key`, `title`, `subtitle`, `isbn_10`, `isbn_13`,
  `publishers`, `publish_date`, `number_of_pages`, `languages`, `covers`,
  `work_keys`.
- `OpenLibraryAuthor`: `key`, `name`, `personal_name`, `bio`, `birth_date`,
  `death_date`, `photos`.

`description` and `bio` are strings, also when the site sends an object. The data
comes from volunteers, and some records have errors. See
[Models](../models.md#openlibrary).

## Failures

A network error or HTTP error status gives `[]` or `None`.

---
[← Prev](bookinfo.md) · [Home](../index.md) · [Next →](annas-archive.md)
