# BookInfoClient
<!-- agent-hint
covers: books from rreading-glasses instances
source: metadatarr/client.py, metadatarr/models.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: ../getting-started.md
-->

`BookInfoClient` reads an instance of
[rreading-glasses](https://github.com/blampe/rreading-glasses). Two instances are
public.

| Data | URL | Constructor |
|---|---|---|
| Goodreads | `https://api.bookinfo.pro` | `BookInfoClient.goodreads()` |
| Hardcover | `https://hardcover.bookinfo.pro` | `BookInfoClient.hardcover()` |

```python
from metadatarr import BookInfoClient

own = BookInfoClient(base_url="https://books.example/", user_agent="my-app/1.0",
                     timeout=15)
print(own.base_url)
print(BookInfoClient.hardcover().base_url)
```

```text
https://books.example
https://hardcover.bookinfo.pro
```

The ids of one instance have no meaning on the other. You are responsible for the
terms of these sites.

## Methods

| Method | Returns | Request |
|---|---|---|
| `search(query)` | `list[BookInfoSearchHit]` | `/search?q=` |
| `get_work(work_id)` | `BookInfoWork` or `None` | `/work/{id}` |
| `get_book(book_id)` | `BookInfoWork` or `None` | `/book/{id}` |
| `get_author(author_id)` | `BookInfoAuthor` or `None` | `/author/{id}` |

`get_book` returns the **work** that holds the edition. The edition is one entry
of `work.books`. An edition with no record gives `None`: use
`get_work(hit.work_id)`.

```py
client = BookInfoClient.goodreads()
hits = client.search("Three-Body Problem")
if hits:
    work = client.get_work(hits[0].work_id)
    for edition in work.books if work else []:
        print(edition.foreign_id, edition.format, edition.publisher, edition.isbn13)
```

## Models

- `BookInfoSearchHit`: `book_id` (one edition), `work_id`, `author_id` (can be
  `None`).
- `BookInfoWork`: `foreign_id`, `title`, `full_title`, `short_title`, `url`,
  `release_date`, `release_date_raw`, `genres`, `books`, `related_works`.
- `BookInfoBook`: `foreign_id`, `asin`, `isbn13`, `title`, `description`,
  `publisher`, `release_date`, `image_url`, `url`, `format`, `language`,
  `num_pages`.
- `BookInfoAuthor`: `foreign_id`, `name`, `description`, `url`, `image_url`,
  `works`, `series`.

`genres` is a flat list of strings. The models accept `PascalCase` and
`camelCase` keys. See [Models](../models.md#bookinfo).

## Failures

A network error or HTTP error status gives `[]` or `None`. See
[a fallback chain](../recipes.md#first-answer-from-more-than-one-source) to try both instances.

The public instances give no guarantee of service. For serious use, run your own
instance.

---
[← Prev](arr-metadata.md) · [Home](../index.md) · [Next →](openlibrary.md)
