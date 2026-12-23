# Physical disc metadata
<!-- agent-hint
covers: the three disc clients together: technical data, cuts, labels, and their resolver providers
source: metadatarr/client.py, metadatarr/resolve/providers/{bluray_com,dvdcompare,discogs}.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: clients/bluray-com.md, clients/dvdcompare.md, clients/discogs.md
-->

Three clients describe disc releases. You are responsible for the terms of each
site.

| Source | Gives | Client |
|---|---|---|
| blu-ray.com | codec, resolution, HDR, audio tracks, region | [BlurayComClient](clients/bluray-com.md) |
| dvdcompare.net | cuts and releases in each region | [DVDCompareClient](clients/dvdcompare.md) |
| Discogs | label, catalogue number, VHS, LaserDisc | [DiscogsClient](clients/discogs.md) |

Discogs is strong for music and concert films, and weak for feature films.

## Specifications of one disc

```py
from metadatarr.client import BlurayComClient

client = BlurayComClient()
edition = client.get_edition_by_url(
    "https://www.blu-ray.com/movies/Annihilation-Blu-ray/149811/")
if edition:
    print(edition.region, edition.hdr, edition.video_codec)
    for track in edition.audio_tracks:
        print(track.language, track.codec, track.channels)
```

`BlurayComClient.search` can return `[]` for a disc that exists, so start from a
known id or URL.

## Cuts and regional releases

```py
from metadatarr.client import DVDCompareClient

client = DVDCompareClient()
hits = client.search("Apocalypse Now")
if hits:
    film = client.get_edition(hits[0].url)
    if film:
        print(film.version, film.version_differences)
        for release in film.releases:
            print(release.region, release.distributor, release.extras)
```

## Labels, VHS and LaserDisc

```py
from metadatarr.client import DiscogsClient

client = DiscogsClient()
for hit in client.search("Akira", fmt="VHS"):
    print(hit.title, hit.catno, hit.country, hit.label)
```

`search` raises on a network error or HTTP error status. See
[recipes](recipes.md#find-a-vhs-or-laserdisc-release) to get the full releases.

## In the resolver

```py
from mediavocab import MediaType, Signals
from metadatarr.resolve import resolve

result = resolve(Signals(title="Blade Runner 2049", medium=MediaType.MOVIE))
ids = result.external_ids
print(ids.imdb, ids.bluray_com_id, ids.dvdcompare_id)
print(ids.extra.get("dvdcompare_version"))
```

`bluray_com` and `dvdcompare` answer for films and episodic series. The
`discogs` provider answers only for `MUSIC`, `MUSIC_VIDEO` and `GENERIC`, so a
film request never asks it. For `MUSIC_VIDEO`, or a video `source_format`, it
searches video releases (`Laserdisc` by default). Else it searches `Vinyl`. It
adds `discogs_release`, and in `extra` the label, catalogue number and cover.

The base confidence, multiplied by the match quality, is 0.70 for `discogs`,
0.65 for `bluray_com` and 0.60 for `dvdcompare`.

## One cut

`dvdcompare` sets `variant_kind` when the cut text names one cut. See
[the table](clients/dvdcompare.md#cut-and-variantkind). When you give
`variant_kind` in the signals, `consolidate()` drops a match with another value.
A match with no value stays.

---
[← Prev](clients/discogs.md) · [Home](index.md) · [Next →](resolve.md)
