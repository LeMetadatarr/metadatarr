# Tag a media library
<!-- agent-hint
covers: tag-library, watch, rename and undo, tag writes, audio identification
source: metadatarr/library.py, metadatarr/nfo.py, metadatarr/identify.py, metadatarr/cli.py
generated: no
verify: python ../.github/scripts/check_examples.py
see: getting-started.md, resolve.md
-->

`metadatarr tag-library` reads each media file of a folder, finds its ids and
writes a Jellyfin or Kodi `.nfo` file beside it.

```bash
uv pip install --prerelease=allow "metadatarr[tag]"
metadatarr tag-library --path /media/Movies --dry-run
metadatarr tag-library --path /media/Movies
metadatarr tag-library --path /media/Music --media music
```

The command sends requests to the providers of the [resolver](resolve.md), also
with `--dry-run`. `--dry-run` writes no file.

A run without `--incremental` overwrites a `.nfo` file that is there. Keep a copy
of `.nfo` files that you edited.

## Files that the command reads

- Video: `.mkv`, `.mp4`, `.avi`, `.webm`, `.mov`, `.m4v`, `.ts`.
- Audio: `.mp3`, `.flac`, `.m4a`, `.ogg`, `.opus`, `.wav`, `.aac`.

The command skips trailers, samples and other extras. It finds them by their
suffix (`-trailer`, `-sample`, `-featurette` and others) or folder name
(`Trailers`, `Extras`, `Featurettes` and others). `--no-skip-extras` includes
them. `--media` takes `both`, `video` or `music`.

## How the command identifies a file

It takes the first method that applies.

1. **An id in the name**, such as `Inception (2010) {tmdb-27205}.mkv`. The name
   of a parent folder counts too, and so do the container tags of a video. The
   command takes the id as correct and asks for the related ids.
2. **A YouTube id in the name**, such as `[dQw4w9WgXcQ]`. The command keeps the
   id and asks `youtube.com` for the title.
3. **Title search.** It reads title and year from the name (with `guessit`), from
   music tags (with `mutagen`), and from video tags (with `ffprobe`, if it is
   installed). Then it asks the resolver. If a video gets no match, it tries
   again once with the full title from the file name.
4. **Audio identification**, for music with no match, if the `identify` extra is
   installed. This sends a fingerprint of the audio to Shazam.

A file is *matched* when one of these methods gives an id. A file with no match
gets a `.nfo` file from its name, with the note `filename-only`.

The `--min-confidence` option has no effect.

The command prints one line for each file: action, path and note. The exit code
is 0 also when a file has an error.

## Run again

`--incremental` skips a file that has a `.nfo` file, without a request. With
`--rename`, the path must also hold an id such as `{tmdb-...}`. `--force`
processes each file again.

`watch` runs an incremental pass at a fixed interval, in seconds, until you stop
it:

```bash
metadatarr watch --path /media/Movies --interval 600
```

## Rename files

`--rename` moves each matched file to a name made from its metadata. Preview the
moves first.

```bash
metadatarr tag-library --path /media/Movies --rename --dry-run
metadatarr tag-library --path /media/Movies --rename --rename-folder
```

`--rename-folder` also puts the file in a `Title (Year)` folder.
`--rename-pattern` takes your own name with the fields `{title}`, `{year}`,
`{id}`, `{artist}`, `{season}` and `{episode}`.

```python
from mediavocab import Signals
from metadatarr.library import build_rename_target

print(build_rename_target(
    signals=Signals(title="Inception", year=2010), media_kind="movie",
    external_ids={"tmdb_movie": 27205}, ext=".mkv"))
print(build_rename_target(
    signals=Signals(title="Show", year=2019, season=1, episode=2),
    media_kind="episodic", external_ids={}, ext=".mkv"))
```

```text
Inception (2010) {tmdb-27205}.mkv
Show (2019).mkv
```

**Do not use the default pattern on a series folder.** When the year or the TMDB
id is known, the name of an episode has no season or episode number. Thus two
episodes get the same name, and the command does not move the second one. For a
series, give a pattern:

```bash
metadatarr tag-library --path /media/Series --rename --dry-run \
  --rename-pattern "{title} - S{season}E{episode}"
```

A move does not overwrite a file. It does not work across filesystems. The
`.nfo` file moves with the media file.

## Undo a rename

The command records each move in `.metadatarr-rename-journal.jsonl` in the
library folder. `--rename-journal` sets another file.

```bash
metadatarr tag-library --path /media/Movies --undo-rename --dry-run
metadatarr tag-library --path /media/Movies --undo-rename
```

## Write tags into music files

`--write-tags` writes the title, artist, date, genre, album, ISRC and MusicBrainz
id that it knows into the tags of a matched music file. This changes the file.
`--backup-tags` saves the old tags to `<file>.origtags.json` before the first
change.

## Identify one audio file

```bash
uv pip install --prerelease=allow "metadatarr[identify]"
metadatarr identify song.mp3 --json
```

The command sends a fingerprint to Shazam and then asks the resolver for more
ids. It prints `no match` when Shazam knows no track. The server has the same
function at `POST /api/v1/identify/audio`.

In Python, call `metadatarr.identify.identify_audio`. Inside an event loop, call
`identify_audio_async`.

---
[← Prev](getting-started.md) · [Home](index.md) · [Next →](clients/arr-metadata.md)
