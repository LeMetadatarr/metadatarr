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

The command overwrites a `.nfo` file that is there, also when it finds no match.
`--incremental` keeps it, but not with `--force`, and with `--rename` only if the
path holds an id. `--no-nfo` writes no `.nfo` file. Keep a copy of `.nfo` files
that you edited.

## Files that the command reads

- Video: `.mkv`, `.mp4`, `.avi`, `.webm`, `.mov`, `.m4v`, `.ts`.
- Audio: `.mp3`, `.flac`, `.m4a`, `.ogg`, `.opus`, `.wav`, `.aac`.

The command skips trailers, samples and other extras. It finds them by their
suffix (`-trailer`, `-sample`, `-featurette` and others) or folder name
(`Trailers`, `Extras`, `Featurettes` and others). `--no-skip-extras` includes
them. Only the folder names below the library root count. `--media` takes `both`, `video` or `music`.

## How the command identifies a file

It takes the first method that applies.

1. **An id in the name**, such as `Inception (2010) {tmdb-27205}.mkv`. The name
   of a parent folder counts too, and so do the container tags of a video. The
   id in the file name wins over the id of a folder. The command takes the id as
   correct and asks for the related ids.
2. **A YouTube id in the name**, such as `[dQw4w9WgXcQ]`. The command keeps the
   id and asks `youtube.com` for the title. A name of 11 characters without
   brackets is searched as a title first, and is a YouTube id when that search
   matches nothing. A word, such as `Ratatouille` or `Terminator2`, is never an
   id. Write a real id of this form in brackets.
3. **Title search.** It reads title and year from the name (with `guessit`), from
   music tags (with `mutagen`), and from video tags (with `ffprobe`, if it is
   installed). Then it asks the resolver. If a video gets no match, it tries
   again once with the full title from the file name.
4. **Audio identification**, for music with no match, if the `identify` extra is
   installed. This sends a fingerprint of the audio to Shazam.

A file is *matched* when one of these methods gives an id, or when Shazam knows
the track. A file with no match gets a `.nfo` file from its name, with the note
`filename-only`.

`--min-confidence` rejects a title-search match below the value. Embedded ids,
YouTube ids and audio identification have no score.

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

Each pass lists the files before it moves one, so it meets each file once. With
`--rename`, a later pass reads a file again when its name holds no id, and
writes its `.nfo` file again.

## Rename files

`--rename` moves each matched file to a name made from its metadata. Preview the
moves first. The default name of a film is `Title (Year) {tmdb-ID}.ext`, and of a
music file `Artist - Title.ext`. An unknown part is left out.

```bash
metadatarr tag-library --path /media/Movies --rename --dry-run
metadatarr tag-library --path /media/Movies --rename --rename-folder
```

`--rename-folder` also puts the file in a `Title (Year)` folder. A file that
already stands in that folder stays there. The folder counts in any case, with
or without the `{tmdb-...}` tag of the film.
`--rename-pattern` takes your own name with the fields `{title}`, `{year}`,
`{id}`, `{artist}`, `{season}` and `{episode}`. A field without a value stays
empty, and the command warns about it.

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
Show (2019) - S01E02.mkv
```

The default name of an episode ends with `- SxxEyy`. A double episode ends with
`- S01E01-E02`, and a daily episode ends with its date. A date counts only when
it has one reading: a year of four digits first, or last with one of the other
numbers above 12 or both equal. A season of 1900 or more counts only when the
name marks it, as in `S2005E01`. Without
`--rename-pattern`, an episode whose name gives no season and episode number and
no date is not renamed. The command reports it as `skipped-no-number`.

In a pattern, `{episode}` of a double episode is `01-E02`, so
`{season}x{episode}` gives `01x01-E02`. A later run reads that name back with
both numbers. It also reads `01X01-E02`, `01 x 01-E02` and
`Season 01 Episode 01-E02`.

A second run keeps the name that the first run gave. Before a move, the command
reads the new name as the next run reads it. When that run would give a name that
differs only in punctuation, keeps it after that and still marks the episode, as
in `S01E09-E10`, the command uses that name. When that run would give any other
name, the file stays. The command reports `skipped-unstable` with the file, the
first name and the second name. These are examples:

- A pattern has `{season}x{episode}` and the file is a film.
- A pattern has `E{episode}` without the season, and the file is a double
  episode.
- A pattern has `{season}{episode}` and the file is a double episode.

`--rename-unstable` (`rename_unstable=True` in Python) does such a rename one
time. A later run can then change the name again and lose a fact, such as the
second episode number. When the search gives no year for an episode, `{year}` is
the year in the file name.

A move does not overwrite a file. A dry run shows `skipped-exists` for a second
file with the same target. A move does not work across filesystems. The `.nfo`
file moves with the media file, but not with `--no-nfo` or when a `.nfo` file
with the new name is there. Subtitles and images do not move.

## Undo a rename

The command records each move in `.metadatarr-rename-journal.jsonl` in the
library folder. `--rename-journal` sets another file.
`--undo-rename` reverses every move in the journal, those of earlier runs
included. A move that it cannot reverse stays in the journal. When a `.nfo`
file stands at the old name, it stays, and the moved `.nfo` file stays where it
is.

```bash
metadatarr tag-library --path /media/Movies --undo-rename --dry-run
metadatarr tag-library --path /media/Movies --undo-rename
```

## Write tags into music files

`--write-tags` writes the title, artist, date, genre, album, ISRC and MusicBrainz
id that it knows into the tags of a matched music file. This changes the file and
replaces the old values of these tags. It works for `.mp3`, `.flac`, `.m4a`,
`.ogg`, `.opus` and `.wav` files. A `.wav` file holds them as ID3 frames, and a `.wav`
whose RIFF or chunk sizes are wrong reports an error and stays as it is. An
`.aac` file reports an error.
`--backup-tags` saves the old tags to `<file>.origtags.json` before the first
change. With `--rename`, that file moves with the media file, and
`--undo-rename` moves it back. The tags stay as written.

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
