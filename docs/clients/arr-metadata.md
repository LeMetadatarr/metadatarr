# ArrMetadataClient
<!-- agent-hint
covers: series, films and artists from the Servarr proxies
source: metadatarr/client.py, metadatarr/models.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: ../getting-started.md
-->

`ArrMetadataClient` reads the three metadata proxies that Sonarr, Radarr and
Lidarr use. They need no key. You are responsible for their terms.

```python
from metadatarr import ArrMetadataClient

client = ArrMetadataClient(user_agent="my-app/1.0")
print(sorted(client.endpoints))
```

```text
['lidarr', 'radarr', 'sonarr']
```

## Methods

| Method | Returns | Request |
|---|---|---|
| `search_series(term)` | `list[SonarrSeries]` | `skyhook.sonarr.tv/v1/tvdb/search/en/?term=` |
| `get_series_info(tvdb_id)` | `SonarrSeries` or `None` | `skyhook.sonarr.tv/v1/tvdb/shows/en/{id}` |
| `search_movie(term)` | `list[RadarrMovie]` | `radarrapi.servarr.com/v1/search?q=` |
| `get_movie_info(tmdb_id)` | `RadarrMovie` or `None` | `radarrapi.servarr.com/v1/movie/{id}` |

| Method | Returns | Request |
|---|---|---|
| `search_artist(term)` | `list[LidarrArtist]` | `api.lidarr.audio/api/v0.4/search?query=&type=artist` |
| `get_artist_info(mbid)` | `LidarrArtist` or `None` | `api.lidarr.audio/api/v0.4/artist/{mbid}` |

```py
for show in client.search_series("Severance"):
    print(show.tvdb_id, show.title, show.year)

film = client.get_movie_info(27205)
if film:
    print(film.title, film.overview)

for artist in client.search_artist("Daft Punk"):
    print(artist.id, artist.name)
```

## Models

- `SonarrSeries`: `title`, `tvdb_id`, `year`, `overview`.
- `RadarrMovie`: `title`, `tmdb_id`, `imdb_id`, `year`, `overview`.
- `LidarrArtist`: `id` (a MusicBrainz id), `name`, `title` (the same as `name`),
  `overview`.

The models ignore other fields of the reply. See
[Extend a model](../models.md#extending-models).

## Failures

A network error, an HTTP error status or a bad JSON body gives `[]` from a search
and `None` from a get, with a warning in the log. A request has a timeout of 10
seconds. The client does not try again. `client.endpoints` holds the base URLs,
and you can change them for your own mirror.

---
[← Prev](../library.md) · [Home](../index.md) · [Next →](bookinfo.md)
