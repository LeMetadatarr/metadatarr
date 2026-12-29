# Entity resolution
<!-- agent-hint
covers: Signals, routing, consolidation, ExternalIds, entities, identity mappings
source: metadatarr/resolve/
generated: no
verify: python ../.github/scripts/check_examples.py
see: providers.md, add-provider.md
-->

`metadatarr.resolve` is a provider-based metadata enrichment layer.  Given a
handful of signals about a work (title, artist, year, runtime, medium) it
fans out to every configured provider, merges the results, and hands back a
single coherent set of external IDs plus typed entity relations (artists,
albums, channels, …).

---

## Concepts

### Signals

A `Signals` object is the input to every lookup.  It carries what you already
know about the work:

```python
from mediavocab import Signals, MediaType

signals = Signals(
    title="Sankarihauta",
    artist="Moonsorrow",
    year=2003,
    medium=MediaType.MUSIC,
)
```

All fields are optional: pass as much or as little as you have.  The more
context you provide, the better providers can filter their results and the
more aggressively `consolidate()` can reject mismatches.

| Field | Type | Purpose |
|---|---|---|
| `title` | `str` | work title |
| `artist` | `str` | artist, director or author |
| `year` | `int` | release year |
| `runtime` | `float` | duration in seconds |

| Field | Type | Purpose |
|---|---|---|
| `medium` | `MediaType` | kind of work |
| `language` | `str` | language code |
| `country` | `str` | country of the work |
| `season`, `episode` | `int` | episode numbers |

| Field | Type | Purpose |
|---|---|---|
| `content_genres` | `list[str]` | genre tags; opens the genre-gated providers |
| `playback_type` | `PlaybackType` | audio, video, paged, interactive |
| `variant_kind` | `VariantKind` | cut or edition type |
| `edition` | `str` | edition name, such as `25th Anniversary` |

| Field | Type | Purpose |
|---|---|---|
| `region` | `str` | territory of a release |
| `source_format` | `str` | format, such as `Blu-ray` or `Vinyl` |
| `fanedit_subtype` | `str` | kind of fan edit |
| `include_variants` | `bool` | also collect release variants |

`Signals` comes from `mediavocab` and has more fields, such as `picture_format`.

`MediaType` values: `MOVIE`, `SHORT_FILM`, `EPISODIC_SERIES`, `TV`, `MUSIC`,
`MUSIC_VIDEO`, `PODCAST`, `AUDIOBOOK`, `AUDIO_DRAMA`, `RADIO`, `BOOK`, `COMIC`,
`GAME`, `INTERACTIVE_FICTION`, `SOUND_EFFECT`, `PROCEDURAL_AMBIENT`,
`PLAYLIST`, `GENERIC`, `NOT_MEDIA`, `CONTROL`.

`EPISODIC_SERIES` is a series on demand. `TV` is a live broadcast, as `RADIO` is.
`MUSIC_VIDEO` is a concert film or music video.

#### Country values

A country comes from a request, from the web form or from a provider. `mediavocab`
4 reads it into `Signals.country` as follows:

| Input | `country` |
|---|---|
| `GB`, `UK`, `United Kingdom` | `GB` |
| `Deutschland` | `DE` |
| `USSR` | `USSR`, the former country stays as text |
| `Europe`, `XW` | empty, and a warning goes to the log |

The warning comes once for each spelling of a value in a process. An empty
country does not narrow a search and does not show in a result. An
earlier `mediavocab` keeps each value as text, so `Europe` in a request drops a
match that says `GB`.

`media-archivist` in the same environment as `mediavocab` 4 must be 0.32.5a1 or
later.

#### VariantKind

`VariantKind` comes from `mediavocab`: `THEATRICAL`, `DIRECTORS`, `EXTENDED`,
`FANEDIT`, `TV_TO_MOVIE`, `MOVIE_TO_TV`, `PRESERVATION`, `COLORIZED`,
`REMASTERED`, `UPSCALED`, `COMPILATION`, `OTHER`. Two bags conflict on it only
when both set it and the values differ.

### Three-axis routing gate

Each provider has three sets. The resolver asks it only when all three pass:

```
(no media declared         OR signals.medium        in provider.media)
AND
(no playback_type declared OR signals.playback_type in provider.playback_type)
AND
(no genre_filter declared  OR provider.genre_filter ∩ signals.content_genres)
```

A signal that is not set passes the first two gates. See
[Providers](providers.md) for the sets of each built-in provider.

```python
from mediavocab import MediaType, PlaybackType, Signals
from metadatarr.resolve import active_providers

wanted = Signals(title="Attack on Titan", medium=MediaType.EPISODIC_SERIES,
                 playback_type=PlaybackType.VIDEO,
                 content_genres=["anime"])
names = {p.name for p in active_providers(wanted.medium, wanted)}
print({"tvmaze", "anilist", "jikan_anime"} <= names, "musicbrainz" in names)
```

```text
True False
```

`playback_type` routes a `MediaType.GENERIC` request to audio or video
providers.

#### Comparison

`compare()` in the resolver is `mediavocab.models.signals.compare_signals`. A
value that one side does not have is never a conflict.

| Field | Agreement |
|---|---|
| title | fuzzy ratio of at least 0.92 after normalisation |
| artist | fuzzy ratio of at least 0.90 |
| year | within 1 year |
| runtime | within the tolerance of the medium |

| Field | Agreement |
|---|---|
| medium, season, episode, variant kind | equal |
| country, language, region, source format, edition, fan edit kind | equal, case ignored |

The runtime tolerance is 120 seconds for films, 60 for podcasts, audiobooks and
audio drama, 30 for episodic series and music videos, 5 for short films, and 3
for music. It is 0 for TV, radio, books, comics and games. For
`GENERIC`, or with no medium on either side, it is 5 seconds.

#### `match_quality()`

`metadatarr.resolve.match_quality(local, candidate)` gives a score from 0.0 to
1.0 from the title ratio. A wrong year or medium halves it. Some built-in providers
multiply their base confidence by it.

### ExternalIds

The output of a lookup is an `ExternalIds` instance. It has typed fields for
well-known platform ids and an `extra` dict for the others:

```python
from mediavocab import ExternalIds

ids = ExternalIds(
    musicbrainz_artist="some-uuid",
    metal_archives_band=3540328893,
    extra={
        "bandcamp_band_id": "12345678",
        "youtube_music_artist_browse_id": "UCxxxxx",
    },
)
```

Typed fields, all optional:

| Platform | Fields |
|---|---|
| MusicBrainz | `musicbrainz_recording`, `_release`, `_release_group`, `_work`, `_artist`, `_label` |
| Film and TV | `imdb`, `imdb_person`, `tmdb_movie`, `tmdb_tv`, `tmdb_person`, `tvdb`, `tvmaze`, `trakt_id` |
| Books | `isbn_10`, `isbn_13`, `olid`, `goodreads`, `google_books_id`, `librivox_id`, `audible_asin` |
| General | `wikidata`, `derived_from_imdb` |

| Platform | Fields |
|---|---|
| Music | `discogs_artist`, `discogs_release`, `audiodb_artist_id`, `audiodb_album_id`, `audiodb_track_id`, `bandcamp_band_id`, `soundcloud_user_id` |
| YouTube | `youtube_channel_id`, `youtube_music_artist_browse_id` |
| Metal Archives | `metal_archives_band`, `_release`, `_song`, `_label`, `_artist` |
| Discs, fan edits | `bluray_com_id`, `dvdcompare_id` (the numeric film id), `fanedit_id` |

| Platform | Fields |
|---|---|
| Anime | `anilist_id`, `anilist_staff_id`, `anilist_studio_id`, `anilist_character_id`, `mal_id`, `mal_person_id`, `mal_studio_id`, `mal_character_id`, `anidb_id` |
| Podcasts | `apple_podcast_id`, `podcast_index_id`, `listen_notes_id` |
| Games | `opencritic_id`, `rawg_id`, `igdb_id` |
| iHeart | `iheart_station_id`, `iheart_podcast_id`, `iheart_episode_id`, `iheart_artist_id`, `iheart_track_id`, `iheart_playlist_id` |

Everything a provider emits that doesn't have a typed slot lands in
`extra` as `str → str`.  Common extra keys:

| Key | Platform |
|---|---|
| `bandcamp_band_id` | Bandcamp numeric artist id |
| `bandcamp_track_id` | Bandcamp numeric track id |
| `bandcamp_album_id` | Bandcamp numeric album id |
| `bandcamp_*_url` | Bandcamp page URLs (metadata, not canonical ids) |

| Key | Platform |
|---|---|
| `soundcloud_user_id` | SoundCloud numeric user id |
| `soundcloud_track_id` | SoundCloud numeric track id |
| `soundcloud_*_url` | SoundCloud page URLs |
| `youtube_video_id` | YouTube upload id (11 chars) |

| Key | Platform |
|---|---|
| `youtube_channel_id` | YouTube channel id (`UCxxx` or `@handle`) |
| `youtube_music_video_id` | YouTube Music track id |
| `youtube_music_artist_browse_id` | YouTube Music artist entity id |
| `youtube_music_album_browse_id` | YouTube Music album entity id |

| Key | Platform |
|---|---|
| `youtube_music_playlist_id` | YouTube Music album playlist id |
| `youtube_content_type` | tutubo search facet of the video (`movie`, `documentary`, `podcast`, …) |

#### ISBN normalisation

`ExternalIds` removes hyphens and spaces from ISBNs and adds the other form when
it exists.

```python
from mediavocab import ExternalIds

print(ExternalIds(isbn_10="0-261-10328-8").isbn_13)
```

```text
9780261103283
```

The helpers `isbn10_to_13`, `isbn13_to_10` and `normalize_isbn` are in
`mediavocab.text`.

#### Merge semantics

`ExternalIds.merge(other)` is **first-writer-wins**: fields already set
on `self` are preserved, `other` only fills in empty slots. The same
applies inside `extra`. Combine with `consolidate()`'s confidence
ordering and the strongest provider's IDs anchor the result.

### Entities

Providers don't just return IDs for the work itself: they also return
**relations**: typed pointers to related entities (the artist, the album the
track is on, the director, the publisher, …).

The entity layer uses two separate enums with distinct concerns:

- `EntityKind` (from `mediavocab`), the shape of the record: `PERSON`, `GROUP`,
  `ORGANISATION`, `SERIES`, `DEVICE`, `OTHER`.
- `EntityRole`, the role in one work, the key of `relations`: `ACTOR`,
  `VOICE_ACTOR`, `DIRECTOR`, `SCREENWRITER`, `CINEMATOGRAPHER`, `EDITOR`,
  `PRODUCER`, `COMPOSER`, `LYRICIST`, `WRITER`, `NARRATOR`, `HOST`, `GUEST`,
  `AUTHOR`, `ILLUSTRATOR`, `TRANSLATOR`, `CURATOR`, `ARTIST`, `FEATURING`,
  `LABEL`, `CHANNEL`, `STUDIO`, `DISTRIBUTOR`, `OTHER`.

```py
from metadatarr.resolve.entities import EntityRole, ProviderEntity
from mediavocab.models import ExternalIds

# A provider match may include:
match.relations = {
    EntityRole.ARTIST: [ProviderEntity(
        role=EntityRole.ARTIST,
        name="Moonsorrow",
        external_ids=ExternalIds(extra={"bandcamp_band_id": "12345678"}),
    )],
}

# Release variants live on ProviderMatch.variants:
match.variants = [ProviderEntity(role=EntityRole.OTHER, name="...")]
```

`ProviderEntity.kind` is auto-derived from `role.to_mediavocab_kind()` when omitted: `ARTIST` → `EntityKind.GROUP`, `DIRECTOR` → `EntityKind.PERSON`,
`LABEL` → `EntityKind.ORGANISATION`, etc. A `kind` that does not agree
with the role raises `ValueError`.
Accepted matches that give the same entity become one `ProviderEntity` in
`result.relations`. It keeps the name from the match with the highest
confidence and lists every other name in `aliases`.

Release variants (specific releases / cuts of a work: individual MusicBrainz
releases within a release-group, or fanedit.org entries) are emitted on
`ProviderMatch.variants` and surfaced on `result.variants` when
`include_variants=True`.

Entities get their own stable ids from `allocate_entity_id()`, a SHA1 of the
role and of an external id, or of the normalised name when there is no id. The
id holds the role, with or without an external id: one person as director and as
writer gives two records. Two providers with the same external id and the same
role give one record. For artists, the external id is the first of MusicBrainz,
Metal Archives, Wikidata and the platform ids.

---

## Providers

[Providers](providers.md) lists the built-in providers and their routing.
[Add a provider](add-provider.md) shows how to write one.

### Multiple candidates per provider

Each provider exposes two lookup methods:

- `lookup(signals) -> Optional[ProviderMatch]`: the single best match
  (used by direct callers).
- `lookup_candidates(signals) -> List[ProviderMatch]`: up to N ranked
  candidates, highest confidence first (used by `resolve()` so
  `consolidate()` can pick across providers).

Default `lookup_candidates` wraps `lookup`. Built-in overrides:

| Provider | Top-N | Cost |
|---|---|---|
| `musicbrainz` | 5 | a single recording search returns all candidates |
| `wikidata` | 3 | one search + one entity fetch per candidate |
| `metal_archives` | 5 | a single song search returns all candidates |
| `pymal_anime` | 5 | one search + one lookup per candidate for its ids on other sites |
| `pymal_manga` | 5 | a single search returns all candidates |

When the search fails, a built-in override raises. `resolve()` does not raise: it
records the failure in [`provider_errors`](#provider-errors--resultprovider_errors),
and the next call tries again. When only an entity fetch of `wikidata` fails, the
answer keeps the other candidates, and the failure is in `provider_errors`. This
answer stays in the cache for 60 seconds. The first call after that asks Wikidata
again.

One exception: an entity fetch that hangs can use all of the 20 seconds of the
round. That call then has no Wikidata candidate, and the error is a
`TimeoutError`. The provider continues in the background, and a later call can
use its answer.

Providers without an override still emit a single candidate (their
`lookup()` result) and participate in confidence ordering normally.

### Querying the registry

```python
from metadatarr.resolve import active_providers, all_providers
from mediavocab import MediaType, PlaybackType, Signals

all_providers()                              # {name: provider}: every registered provider
active_providers()                           # those whose is_available() is True
active_providers(medium=MediaType.MUSIC)     # further filtered to music-capable providers

# signals= also filters by the routing of each provider, modality included:
audio = active_providers(signals=Signals(playback_type=PlaybackType.AUDIO))
```

---

## Running a lookup

### Simple: `resolve()`

```py
from metadatarr.resolve import resolve
from mediavocab import Signals, MediaType

result = resolve(Signals(title="Inception", medium=MediaType.MOVIE))
print(result.external_ids.tmdb_movie)
print([m.provider for m in result.accepted])
print([m.provider for m in result.dropped])
```

This sends requests to the sources. `resolve()` asks each active provider that
the signals route to, and calls `consolidate()` on the candidates. It waits at
most 20 seconds for a round (`deadline`).

Two things to know about how it runs:

- **Concurrent.** Provider lookups run in parallel via a
  `ThreadPoolExecutor` (bounded by `max_workers`, default `8`). Pass
  `resolve(signals, max_workers=N)` to tune.
- **Cached.** Every provider's candidate list goes through one process-wide
  LRU, whether or not the provider overrides `lookup_candidates`. The key is
  the provider name plus the whole `Signals` bag, with the raw title and
  artist: "Song" and "Song (Live)" are separate entries. Empty answers are
  cached too. A provider that raises is not cached: the next call asks it
  again. An answer of a provider that gave a failed request to `report_failure()`
  is kept for 60 seconds (`FAILURE_TTL`), with the failure in
  `provider_errors`. The first call after that asks the provider again. Other
  entries have no expiry. They stay until the cache is full (1024 entries,
  least recently used first out), `cache().clear()` runs, or a call inside
  `metadatarr.transport.bypass_cache()` replaces them. Inspect or clear the
  cache via `metadatarr.resolve._cache.cache()`.

  ```python
  from metadatarr.resolve._cache import cache

  cache().hits, cache().misses    # diagnostics
  cache().clear()                 # force re-fetch
  ```

### Provider errors — `result.provider_errors`

A provider that raises during fan-out never breaks a resolve: the failure is
logged at `WARNING` and the run continues with whatever the other providers
returned. Each swallowed failure is also recorded structurally on
`ResolveResult.provider_errors` as a `ProviderError`:

| Field | Meaning |
|-------|---------|
| `provider` | The provider that failed. |
| `stage` | The step that failed. See the next table. |
| `error_type` | The exception class name (`"KeyError"`, `"ValueError"`, …). |
| `message` | `str(exc)`, truncated to 500 characters. |

| `stage` | The step |
|---------|----------|
| `"candidates"` | The candidates of a provider. A failed search and a failed entity fetch both have this stage. |
| `"lookup"` | `lookup()` raised in a provider that has no candidate list of its own. |
| `"search"` | A search by name for a `kind`, such as `performer`. |
| `"variants"` | The releases, cuts and editions. |
| `"enrich"` | More IDs from the IDs that are known. |
| `"offline"` | The local dataset. |

Inspect it to tell "no match" apart from "the lookup broke". An entry in
`provider_errors` means one of these: a request failed, an upstream response
changed shape, or a provider did not answer before its deadline (`TimeoutError`).
The list is always present; it is empty when every provider either matched or
returned nothing cleanly. One exception: a provider with weak evidence that
`resolve()` did not wait for, because a catalogue match was accepted, is not in
the list; an `INFO` line names it.

```py
from metadatarr.resolve import resolve
from mediavocab import Signals, MediaType

result = resolve(Signals(title="Inception", medium=MediaType.MOVIE))
for err in result.provider_errors:
    print(err.provider, err.stage, err.error_type, err.message)
```

`ProviderError` is exported from `metadatarr.resolve`. The same failures are
logged under the `metadatarr.resolve` logger, so raising its level to `WARNING`
surfaces them without inspecting the result.

### Raw candidate list — `candidates()`

When you want every provider's vote individually instead of one merged record: a disambiguation UI, a "did you mean…" list, or your own merge policy: call
`candidates()`. It runs the same concurrent, cached fan-out as `resolve()` but
returns the ranked `List[ProviderMatch]` without consolidating.

```py
from metadatarr.resolve import candidates
from mediavocab import Signals, MediaType

for m in candidates(Signals(title="Inception", medium=MediaType.MOVIE))[:5]:
    print(m.provider, m.confidence, m.external_ids.tmdb_movie)
```

`kind_candidates(kind, signals)` is the search for kinds outside the media
kinds (`performer`, `studio`, `scene`, ...): it asks only the providers that
list `kind` in their `search_kinds` and returns `SearchCandidate` rows ranked
by confidence. The candidates route uses it for those kinds (see
[deploy.md](deploy.md#searching-by-kind)).

`resolve()` consolidates the candidates. Unlike
`consolidate(candidates(signals), signals)`, it does not wait for `youtube`
when a catalogue match is accepted, and it fills `provider_errors` and, with
`include_variants`, `variants`. `search()`
is a thin alias for `candidates()`, prefer `candidates()`, which names its return
value (ranked candidate matches) more clearly.

### Manual: `consolidate()`

For cases where you control which providers run or want to supply pre-fetched
matches:

```py
from metadatarr.resolve.base import active_providers, consolidate, ProviderMatch
from mediavocab import Signals, MediaType

signals = Signals(title="Inception", medium=MediaType.MOVIE)
matches = []
for provider in active_providers(medium=signals.medium):
    match = provider.lookup(signals)
    if match:
        matches.append(match)

result = consolidate(matches, signals)
print(result.external_ids.tmdb_movie)
```

### `ResolveResult` fields

| Field | Type | Description |
|---|---|---|
| `signals` | `Signals \| None` | Merged signals from accepted matches, `None` on irreconcilable conflict |
| `external_ids` | `ExternalIds` | Merged IDs from accepted matches, enriched by mappings |
| `accepted` | `List[ProviderMatch]` | Matches that agreed with local signals and each other (sorted by confidence desc) |
| `dropped` | `List[ProviderMatch]` | Matches dropped for conflicting with local signals or the running consolidation |

| Field | Type | Description |
|---|---|---|
| `conflicts` | `List[ResolutionConflict]` | Which provider clashed, with what, on which fields: one entry for each dropped match, and entries for each provider that gives an external ID other than the one in the result |
| `relations` | `Dict[EntityRole, List[ProviderEntity]]` | Contribution entities collected from accepted matches |
| `variants` | `List[ProviderEntity]` | Release-variant entities, populated only when `signals.include_variants=True` |

#### Variant fan-out

When `signals.include_variants=True`, `resolve()` runs a second pass after
consolidation. It calls `list_variants(result.external_ids, signals)` on
every active provider whose `media` set includes the requested medium.
Results are de-duplicated by identity (first seen wins) and stored in
`result.variants`.

**Variant identity.** Variants are work-shaped (`EntityRole.OTHER`), so
deduplication does not go through the person/label-oriented ladder in
`entities._dominant_external_id`. Instead `_variant_key` (`base.py`) uses a
local, work-level ladder: it keys by the first populated field of
`_VARIANT_ID_FIELDS`, an explicit priority tuple of work/release-identity
`ExternalIds` fields (`fanedit_id`, `musicbrainz_release`, and similar
release/edition/cut identifiers — person, artist, label, and channel fields
are excluded). If none of those fields is set but the entity carries some
other external id, the key uses the first populated field in the model's
declared field order, so an id the ladder doesn't name still keeps two
variants apart. Only when the entity has no external ids at all does the
key fall back to `("name", normalized_name)`, with the same casefold +
whitespace-collapse normalization the name-seeded `allocate_entity_id` path
uses. Two variants that carry different dominant-id *fields* but share a
secondary id are not merged by this key — that overlap is left to mappings.

```py
from metadatarr.resolve.base import resolve
from mediavocab import Signals, MediaType

result = resolve(Signals(
    title="Inception",
    medium=MediaType.MOVIE,
    include_variants=True,
))
for entity in result.variants:
    print(entity.name, entity.external_ids.fanedit_id)
```

`consolidate()` consumes matches **highest-confidence first**, so the
strongest provider anchors the consensus regardless of input order.

### Conflicts

`consolidate()` drops a match that conflicts with the local signals. It also
drops a match that conflicts with the matches accepted before it, and then
`result.signals` is `None`. `external_ids` and `accepted` keep what was
collected.

`ResolutionConflict` lets the caller introspect *why* something was
dropped without re-running `compare()`:

```py
from metadatarr.resolve import resolve, MediaType, Signals

result = resolve(Signals(title="Inception", year=2010, medium=MediaType.MOVIE))
for diag in result.conflicts:
    fields = ", ".join(f"{c.signal}({c.ours}≠{c.theirs})" for c in diag.fields)
    print(f"{diag.provider:<20} clashed with {diag.against}: {fields}")
```

`diag.against` is `"local"` when the match conflicted with the input
signals, otherwise the name of the previously-accepted provider that
anchored the consensus.

Two accepted matches can agree on their signals and give different external
IDs. `conflicts` then has entries for each provider that gives an ID other than
the one in the result. Each of its fields has the name `external_ids[<kind>]`,
with the value of the result in `ours` and the other value in `theirs`.
`against` names another provider that gave the value in the result, or
`mappings` when a mapping override gave it. The match stays in `accepted`.

- The comparison reads the typed fields of `ExternalIds`, and the `extra` keys
  that end in `_id` or `_uri`. It does not read other `extra` keys, such as
  URLs and titles. The `extra` keys `tvdb_id` and `tvmaze_id` have the kind of
  the fields `tvdb` and `tvmaze`. In one match, a typed field wins over such an
  `extra` key, unless the field holds a placeholder.
- The comparison ignores outer spaces. It ignores case only for IMDb,
  MusicBrainz, Wikidata, ISBN, Open Library and Audible IDs.
- A placeholder, such as `n/a`, is no ID. `ours` can be a placeholder, when the
  result holds one and providers give at least two different IDs.
- A provider is judged by its first accepted match that gives the kind. A later
  candidate of the same provider is another item. When only that candidate gave
  the value in the result, the provider has no entry against itself.

---

## Identity mappings

Some entities are the same person / band / label across platforms, but no
external database records this.  The mapping system lets you declare these
links explicitly.

### File locations

| Priority | Path |
|---|---|
| 1 (base) | `metadatarr/data/mappings.toml`: shipped with the package |
| 2 (user) | `$XDG_CONFIG_HOME/metadatarr/mappings.toml` (default: `~/.config/metadatarr/mappings.toml`) |

The user file is loaded after the package file.  If an entry in the user file
shares any identifier with a package entry of the same kind, they are merged
(more IDs added to the existing entry).  Otherwise a new entry is added.

### File format

```toml
# ~/.config/metadatarr/mappings.toml

[[artist]]
name = "Acidkid / Piratech"          # display label: not used for matching
soundcloud_artist_url = "https://soundcloud.com/acidkid"
bandcamp_artist_url   = "https://piratech.bandcamp.com/"

[[artist]]
name = "Some Band"
bandcamp_band_id        = "12345678"
soundcloud_user_id      = "987654"
musicbrainz_artist      = "some-mbid-uuid"
```

A section name is an `EntityRole` value in lower case, such as `artist`,
`label`, `director` or `studio`. A section with another name is ignored.

Keys inside a section can be:
- Any typed `ExternalIds` field name (`musicbrainz_artist`,
  `metal_archives_band`, `tmdb_person`, …)
- Any `extra.*` key a provider emits (`bandcamp_band_id`,
  `soundcloud_user_id`, `youtube_music_artist_browse_id`, `bandcamp_artist_url`, …)
- `name`: human label, ignored during matching

URL values are normalised (lowercase host, trailing slash stripped) so
`https://piratech.bandcamp.com/` and `https://piratech.bandcamp.com` are
treated identically.

### How matching works

When `consolidate()` accepts a provider match it calls
`apply_all_mappings(external_ids)`, which tries every `EntityRole` in turn.
`enrich()` does the same after it merges the provider answers.  The store
checks every `(key, value)` pair in the incoming `ExternalIds` against its
reverse index.  On a hit the mapping entry's identifiers are merged into the
result (the live result takes precedence over mapping values, so a freshly
fetched numeric ID is never overwritten by a stale mapping).

This means: if a Bandcamp result carries `bandcamp_artist_url` that matches
a mapping entry which also declares `soundcloud_user_id`, the consolidated
`ExternalIds` will contain both: even though Bandcamp knows nothing about
SoundCloud.

To correct a wrong live identifier, set `override = true` in the entry of the
mapping file, or pass `override=True` to `add_mapping()`. The values of that
entry then win over the live ones, in the result of `consolidate()` and
`enrich()` too, and an entry without `override` does not replace them. The
default is `false`.

An identifier that one role's entry adds can match an entry of a later role.
Each check is a dictionary lookup, so the size of the mapping file has little
effect on the time.  `python examples/bench_mappings.py` measures the step
offline.

#### Probabilistic mappings (`score`)

Hand-curated TOML entries default to `score=1.0`. Programmatically-added
entries can declare a lower score: useful for auto-generated links you
don't want to apply unconditionally.
`resolve()` and `enrich()` ignore the score and apply each entry. Only
`get_store().apply(..., min_score=...)` reads it:

```python
from metadatarr.resolve.mappings import add_mapping, get_store
from metadatarr.resolve.entities import EntityRole
from mediavocab.models import ExternalIds

add_mapping(EntityRole.ARTIST,
            {"musicbrainz_artist": "abc-mbid", "wikidata": "Q12345"},
            name="Auto-linked", score=0.6)

# Apply only high-confidence mappings:
out = get_store().apply(EntityRole.ARTIST,
                        ExternalIds(musicbrainz_artist="abc-mbid"),
                        min_score=0.8)
# `out` is unchanged: the score=0.6 entry was below the gate.
```

### Using the mapping store directly

```python
from metadatarr.resolve.mappings import (
    add_mapping, apply_all_mappings, apply_mappings, get_store, reload,
)
from metadatarr.resolve.entities import EntityRole
from mediavocab.models import ExternalIds

# Enrich a known set of ids
ids = ExternalIds(extra={"bandcamp_artist_url": "https://piratech.bandcamp.com/"})
enriched = apply_mappings(EntityRole.ARTIST, ids)
print(enriched.extra.get("soundcloud_user_id"))  # → "987654" if declared

# The same for every role at once, as consolidate() and enrich() do
enriched = apply_all_mappings(ids)

# Register a mapping at runtime (process-lifetime only; not persisted to file)
add_mapping(
    EntityRole.ARTIST,
    {
        "soundcloud_artist_url": "https://soundcloud.com/acidkid",
        "bandcamp_artist_url":   "https://piratech.bandcamp.com/",
    },
    name="Acidkid / Piratech",
)

# Reload from files (discards any runtime add_mapping() calls)
reload()

# Inspect the store
store = get_store()
print(len(store))  # number of mapping entries
```

### Adding package-level mappings

The curated package file lives at `/metadatarr/data/mappings.toml`.  Entries
there ship with every install and serve as a community-maintained link
registry.  Send a PR if you know a cross-platform identity that isn't already
there: the bar for inclusion is simply that the link is publicly verifiable
(e.g. the artist's own bio mentions both profiles).

---

## Entity records

If you want to persist entity data across runs, use the `EntitySidecar` +
mutation helpers instead of (or alongside) raw `ExternalIds` dicts:

```py
from metadatarr.resolve.entities import (
    EntitySidecar, EntityRole, ProviderEntity,
    upsert_entity, attach_work, entities_by_role,
)
from mediavocab.models import ExternalIds

sidecar = EntitySidecar()

# After resolving a match that returned artist relations:
for entity in match.relations.get(EntityRole.ARTIST, []):
    eid = upsert_entity(sidecar, entity)
    attach_work(sidecar, eid, work_id="my-work-123")

# Query
artists = entities_by_role(sidecar, EntityRole.ARTIST)
```

`upsert_entity()` is idempotent. Aliases accumulate, and `ExternalIds` fields
are merged field-wise. The id holds the role, with or without an external id:
one person as director and as writer gives two records. Two providers with the
same external id and the same role give one record.

### Persistence + reverse index

`metadatarr.resolve.sidecar` adds atomic JSON load/save and an O(1)
reverse-lookup index over the entities dict:

```py
from metadatarr.resolve.sidecar import save, load, build_index
from metadatarr.resolve.entities import EntityRole

save(sidecar, "entities.json")           # tempfile + os.replace; safe on crash
sidecar = load("entities.json")          # missing path → empty EntitySidecar

idx = build_index(sidecar)

# Lookup by any external id (typed field name OR `extra` key):
eid = idx.find_by_external_id(EntityRole.ARTIST, "musicbrainz_artist", "mbid")

# Lookup by name OR alias (normalised: case / punctuation collapsed):
candidates = idx.find_by_name(EntityRole.ARTIST, "daft  punk!")
```

Rebuild the index after batch updates, it's a snapshot, not a live view.

---

## YouTube vs YouTube Music

These are two separate providers with completely different semantics.

**`youtube`**: regular YouTube.  A video ID identifies a single upload, not
a song.  The same song has thousands of uploads, none is authoritative.  This
provider only emits `EntityRole.CHANNEL` relations (never `ARTIST` or
`LABEL`), and refuses `MediaType.MUSIC` lookups entirely.  Use it for content
that is *original to YouTube*: vlogs, essays, original podcasts, etc.

**`youtube_music`**: YouTube Music.  This catalog has proper *entity*
records: stable `browseId` values for artists (`UCxxx…`) and albums
(`MPREb_xxx`).  Those are canonical music IDs safe to treat as
cross-references.  Track-level results carry `youtube_music_video_id`
(distinct from `youtube_video_id`) to make the conceptual boundary explicit.

An upload is weak evidence (`weak_evidence = True` on the provider). When a
catalogue match is accepted, `consolidate()` leaves the `youtube` match out, so
its runtime, kind and ids never veto or change the answer. `youtube` answers
only when no catalogue match is accepted. A fan-out waits 5 seconds for it
(`timeout`), not the deadline of the whole round. `resolve()` does not wait for it
at all once a catalogue match is accepted, and does not list it in
`provider_errors`; `candidates()` does wait. Its kind is `generic` when
only the duration suggests one, and a compilation or a trailer is never a film.

---
[← Prev](physical-disc.md) · [Home](index.md) · [Next →](providers.md)
