# Providers
<!-- agent-hint
covers: the built-in resolver providers and what routes to each
source: metadatarr/resolve/providers/
generated: no
verify: python ../.github/scripts/check_examples.py
see: resolve.md, add-provider.md
-->

A provider registers itself on `import metadatarr.resolve`. The resolver asks
only the providers that are available and that match the `Signals`.

## Routing

A provider has three sets: `media`, `playback_type` and `genre_filter`. An empty
`media` or `playback_type` set accepts all values. A provider with a
`genre_filter` answers only when `Signals.content_genres` has one of its tags.

## Built-in providers

| Name | Media | Playback | Source |
|---|---|---|---|
| `skyhook` | movie, episodic series, music, book | any | the Servarr proxies |
| `wikidata` | movie, episodic series, music, book, podcast | any | Wikidata ids and links |
| `youtube` | movie, episodic series, podcast, generic | any | YouTube; gives channel ids only |
| `youtube_music` | music | audio | YouTube Music; `browseId` records |
| `musicbrainz` | music | audio | MusicBrainz; also release variants |

| Name | Media | Playback | Source |
|---|---|---|---|
| `audiodb` | music | audio | TheAudioDB |
| `bandcamp` | music | audio | Bandcamp |
| `soundcloud` | music | audio | SoundCloud |
| `metal_archives` | music | audio | Encyclopaedia Metallum |
| `discogs` | music, music video, generic | audio, video | Discogs API |

| Name | Media | Playback | Source |
|---|---|---|---|
| `tvmaze` | episodic series | video | TVmaze |
| `bluray_com` | movie, episodic series | video | blu-ray.com pages |
| `dvdcompare` | movie, episodic series | video | dvdcompare.net pages |
| `pyfanedit` | movie | video | fanedit.org; variants only |
| `apple_podcasts` | podcast, audio drama | audio | Apple Podcasts search |

| Name | Media | Playback | Source |
|---|---|---|---|
| `librivox` | audiobook | audio | LibriVox |
| `openlibrary` | book | paged | OpenLibrary |
| `annas_archive` | book | paged | Anna's Archive mirrors, HTML |

These providers also need a genre tag:

| Name | Media | Genre | Source |
|---|---|---|---|
| `anilist` | movie, episodic series, comic | anime or manga | AniList |
| `jikan_anime` | movie, episodic series | anime | MyAnimeList through Jikan |
| `jikan_manga` | comic | manga | MyAnimeList through Jikan |

## Providers that need something more

| Name | Media | Needs |
|---|---|---|
| `tmdb` | movie | `TMDB_API_KEY` |
| `tvdb` | TV, episodic series | `TVDB_API_KEY` |
| `pymal_anime`, `pymal_manga` | anime, manga | the `pymal` package |
| `pymal_person`, `pymal_character` | people, characters | the `pymal` package |

metadatarr does not install `pymal`. The other providers are available after a
plain install. `discogs` also works without a key: `DISCOGS_TOKEN` raises its
request limit from 25 to 60 each minute.

You are responsible for the terms of each source.

## Notes on three providers

- `pyfanedit`: `lookup()` returns `None`. It answers only when
  `include_variants` is set.
- `discogs`: for a music video, or a video `source_format`, it uses
  `search_video`. Else it searches audio releases, `Vinyl` by default.
- `bluray_com` and `dvdcompare` have a low confidence, 0.65 and 0.60 times the
  match quality. `dvdcompare` reads the variant from the cut text of the film,
  see [DVDCompareClient](clients/dvdcompare.md).

## List the providers

```python
from metadatarr.resolve import all_providers

providers = all_providers()
for name in ("musicbrainz", "tvmaze", "openlibrary"):
    print(name, providers[name].is_available())
```

```text
musicbrainz True
tvmaze True
openlibrary True
```

`active_providers(medium=MediaType.MUSIC)` gives the available providers for one
medium. `is_available()` checks keys and packages. It does not contact the
source.

To add a provider, see [Add a provider](add-provider.md).

---
[← Prev](resolve.md) · [Home](index.md) · [Next →](models.md)
