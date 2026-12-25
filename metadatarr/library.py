# SPDX-License-Identifier: Apache-2.0
"""Local media-library tagger — scan, resolve, write NFO sidecars.

NON-DESTRUCTIVE BY DEFAULT: this module only ever *reads* files under a
library root and *writes* ``<basename>.nfo`` sidecars next to them by
default. It never edits, remuxes, or deletes the underlying media file's
*content*.

Renaming/organizing the media file itself (``<title> (<year>)
{tmdb-<id>}.ext``) is available as an OPT-IN, off-by-default ``rename``
capability (see :func:`tag_file`/:func:`tag_library`'s ``rename`` param and
the CLI's ``--rename`` flag) — it is destructive (moves user files) and is
guarded by several safety rules: only confidently-matched files are ever
renamed, ``dry_run`` still previews without moving anything, a rename never
overwrites an existing file at the target path, and the underlying move is
atomic within a filesystem.

Embedding resolved metadata into a MUSIC file's own tags (so it travels
with the file to any player, not just the ``.nfo``) is likewise an OPT-IN,
off-by-default ``write_tags`` capability (see :func:`tag_file`/
:func:`tag_library`'s ``write_tags`` param and the CLI's ``--write-tags``
flag) — it is destructive (rewrites the file's tag block) and is guarded
by the same class of safety rules: only confidently-matched music files
are ever written, ``dry_run`` still previews without touching the file,
unrelated existing tags are never clobbered, and an optional
``backup_tags`` sidecar preserves the pre-write tags.

This is a metadatarr-native feature (not media-archivist's): tagging an
existing local library is a metadata operation — scan the tree, build a
``Signals`` bag per file, resolve it via :mod:`metadatarr.resolve`, and
write a Kodi/Jellyfin ``.nfo`` via :mod:`metadatarr.nfo`.

Pipeline: :func:`scan` walks the tree -> :func:`extract_signals` builds a
``mediavocab`` ``Signals`` bag per file (embedded tags / filename parsing,
optionally sharpened by ``guessit``/``mutagen`` when installed) ->
:func:`tag_file` resolves it against metadatarr's resolver and writes the
``.nfo``.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
from dataclasses import dataclass
from datetime import date, datetime, timezone
from functools import lru_cache, partial
from pathlib import Path
from typing import Any, Dict, Iterator, List, Literal, Optional

from mediavocab import MediaType
from mediavocab.models import ExternalIds
from mediavocab.models.signals import Signals

from metadatarr.nfo import nfo_xml
from metadatarr.resolve import enrich, resolve

LOG = logging.getLogger("metadatarr.library")

VIDEO_EXTS = {".mkv", ".mp4", ".avi", ".webm", ".mov", ".m4v", ".ts"}
AUDIO_EXTS = {".mp3", ".flac", ".m4a", ".ogg", ".opus", ".wav", ".aac"}

# Kodi/Jellyfin local-extras filename suffixes: "<basename>-<suffix>.ext".
# https://jellyfin.org/docs/general/server/media/movies/#extras
_EXTRAS_SUFFIXES = (
    "trailer", "sample", "behindthescenes", "featurette",
    "deleted", "interview", "scene", "short", "clip", "other",
)
_EXTRAS_SUFFIX_RE = re.compile(
    r"[-.](" + "|".join(_EXTRAS_SUFFIXES) + r")$", re.IGNORECASE
)
# A standalone ".sample." / "-sample-" / trailing ".sample" token anywhere
# in the path (deliberately narrow so "The Sample" as a title is untouched).
_LOOSE_SAMPLE_RE = re.compile(r"[.\-_]sample(?:[.\-_]|$)", re.IGNORECASE)

_EXTRAS_DIR_NAMES = {
    "trailers", "extras", "featurettes", "behind the scenes",
    "deleted scenes", "interviews", "sample", "samples", "other",
}

try:
    import guessit as _guessit  # type: ignore
except ImportError:  # pragma: no cover — exercised via monkeypatch in tests
    _guessit = None

try:
    import mutagen as _mutagen  # type: ignore
except ImportError:  # pragma: no cover — exercised via monkeypatch in tests
    _mutagen = None


# ---------------------------------------------------------------------------
# Scanning
# ---------------------------------------------------------------------------

@dataclass
class LocalMediaFile:
    """A media file discovered under a scanned root."""

    path: Path
    kind: Literal["video", "music"]


def _is_extra_path(path: Path, root: Path = Path()) -> bool:
    """True if *path* is a Jellyfin/Kodi local-extra (trailer/sample/etc).

    Folder names count only below *root*.
    """
    folder = path.parent
    if root in path.parents:
        folder = folder.relative_to(root)
    for part in folder.parts:
        if part.lower() in _EXTRAS_DIR_NAMES:
            return True
    stem = path.stem
    if _EXTRAS_SUFFIX_RE.search(stem):
        return True
    if _LOOSE_SAMPLE_RE.search(path.name):
        return True
    return False


def scan(root: str, *, media: str = "both", skip_extras: bool = True,
        stats: Optional[Dict[str, int]] = None) -> Iterator[LocalMediaFile]:
    """Recursively walk *root*, yielding every matched media file.

    ``media`` restricts the walk to ``"video"``, ``"music"``, or the
    default ``"both"``. Non-media files (subtitles, artwork, existing
    ``.nfo`` sidecars, etc.) are silently skipped.

    When ``skip_extras`` (the default) is true, Jellyfin/Kodi local-extras
    — trailers, samples, behind-the-scenes, deleted scenes, etc, whether
    named via suffix (``Foo-trailer.mkv``) or filed under a conventional
    folder (``Trailers/``, ``Extras/``) — are excluded from the walk. Pass
    a ``stats`` dict to have the count of skipped extras recorded under
    the ``"skipped_extras"`` key.
    """
    want_video = media in ("both", "video")
    want_music = media in ("both", "music")
    root_path = Path(root)
    for dirpath, _dirnames, filenames in os.walk(root_path):
        for name in filenames:
            path = Path(dirpath) / name
            ext = path.suffix.lower()
            is_media = (want_video and ext in VIDEO_EXTS) or (want_music and ext in AUDIO_EXTS)
            if not is_media:
                continue
            if skip_extras and _is_extra_path(path, root_path):
                if stats is not None:
                    stats["skipped_extras"] = stats.get("skipped_extras", 0) + 1
                LOG.debug("skipping extra: %s", path)
                continue
            kind = "video" if ext in VIDEO_EXTS else "music"
            yield LocalMediaFile(path=path, kind=kind)


# ---------------------------------------------------------------------------
# Signal extraction
# ---------------------------------------------------------------------------

_YEAR_RE = re.compile(r"(?:\(|\.|\s)((?:19|20)\d{2})(?:\)|\.|\s|$)")
_SXXEXX_RE = re.compile(r"[Ss](\d{1,2})[EeXx](\d{1,3})")
_RELEASE_JUNK_RE = re.compile(
    r"\b(1080p|720p|2160p|4k|hdr|x264|x265|h264|h265|hevc|webrip|web-dl|webdl|"
    r"bluray|brrip|dvdrip|hdtv|amzn|nf|remux|proper|repack|extended|"
    r"[a-z0-9]+-group)\b",
    re.IGNORECASE,
)


def _clean_title(text: str) -> str:
    text = text.replace(".", " ").replace("_", " ")
    text = _RELEASE_JUNK_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip(" -.")
    return text


def _parse_video_filename(stem: str) -> Signals:
    """Regex fallback filename parser for video files.

    Handles "Title (2010)", "Show.Name.S01E02", "Title.2010.1080p".
    """
    m = _SXXEXX_RE.search(stem)
    if m:
        season, episode = int(m.group(1)), int(m.group(2))
        title = _clean_title(stem[: m.start()])
        return Signals(
            title=title or None,
            season=season,
            episode=episode,
            medium=MediaType.EPISODIC_SERIES,
        )

    year = None
    ym = _YEAR_RE.search(stem)
    title_part = stem
    if ym:
        year = int(ym.group(1))
        title_part = stem[: ym.start()]
    title = _clean_title(title_part)
    return Signals(
        title=title or None,
        year=year,
        medium=MediaType.MOVIE,
    )


def _guessit_video_signals(path: Path) -> Optional[Signals]:
    if _guessit is None:
        return None
    try:
        guess = _guessit.guessit(path.name)
    except Exception:
        LOG.exception("guessit failed on %s; falling back to filename parsing", path)
        return None
    gtype = str(guess.get("type") or "").lower()
    title = guess.get("title")
    if not title:
        return None
    if gtype == "episode":
        season = guess.get("season")
        episode = guess.get("episode")
        if _is_year_not_season(season, path.stem):
            season = episode = None
        return Signals(
            title=str(title),
            season=int(season) if isinstance(season, int) else None,
            episode=int(episode) if isinstance(episode, int) else None,
            medium=MediaType.EPISODIC_SERIES,
        )
    year = guess.get("year")
    return Signals(
        title=str(title),
        year=int(year) if isinstance(year, int) else None,
        # a dated name with a year reads as a film to guessit
        medium=MediaType.EPISODIC_SERIES if guess.get("date") else MediaType.MOVIE,
    )


_ARTIST_TITLE_RE = re.compile(r"^\s*(.+?)\s*-\s*(.+?)\s*$")
_TRACK_NUM_RE = re.compile(r"^\s*\d{1,3}[\s._-]+(.+?)\s*$")


def _parse_music_filename(stem: str) -> Signals:
    """Regex fallback for music files: 'Artist - Title' or 'NN Title'."""
    m = _ARTIST_TITLE_RE.match(stem)
    if m:
        return Signals(artist=m.group(1) or None, title=m.group(2) or None,
                        medium=MediaType.MUSIC)
    m = _TRACK_NUM_RE.match(stem)
    if m:
        return Signals(title=m.group(1) or None, medium=MediaType.MUSIC)
    return Signals(title=stem or None, medium=MediaType.MUSIC)


def _mutagen_music_signals(path: Path) -> Optional[Signals]:
    if _mutagen is None:
        return None
    try:
        audio = _mutagen.File(path, easy=True)  # type: ignore[attr-defined]
    except Exception:
        LOG.exception("mutagen failed on %s; falling back to filename parsing", path)
        return None
    if not audio or not audio.tags:
        return None

    def _first(key: str) -> Optional[str]:
        vals = audio.tags.get(key)
        return vals[0] if vals else None

    title = _first("title")
    artist = _first("artist")
    album = _first("album")
    date = _first("date")
    if not (title or artist or album):
        return None
    year = None
    if date:
        m = re.match(r"(\d{4})", str(date))
        if m:
            year = int(m.group(1))
    return Signals(
        title=title, artist=artist, medium=MediaType.MUSIC, year=year,
    ) if title or artist else None


_FFPROBE_TIMEOUT_S = 10


def _ffprobe_tags(path: Path) -> Dict[str, Any]:
    """The tags of *path*; those of the last file are kept, as one rename asks
    for them several times."""
    try:
        stat = path.stat()
    except OSError:
        return _run_ffprobe(path)
    return _last_tags(path, stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=1)
def _last_tags(path: Path, mtime_ns: int, size: int) -> Dict[str, Any]:
    return _run_ffprobe(path)


def _run_ffprobe(path: Path) -> Dict[str, Any]:
    """Read embedded container-format tags via ``ffprobe``, best-effort.

    Optional: only runs when ``ffprobe`` (shipped with ffmpeg, not a pip
    dependency) is on ``PATH``. Real-library files often carry a correct
    embedded ``title``/``date`` — and sometimes a Radarr/Jellyfin-stamped
    tmdb/imdb tag — in the container even when the filename is messy, so
    this is read *in addition to* filename parsing, never instead of it.

    Metadata-only (``-show_format``, no decode), bounded by a short
    timeout. Any failure (binary missing, timeout, malformed output, not a
    real media file) is swallowed and returns ``{}`` so the caller silently
    falls back to filename/guessit signals — this must never abort a scan.
    Uses an explicit argument list, never ``shell=True``.
    """
    if shutil.which("ffprobe") is None:
        return {}
    try:
        proc = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", str(path)],
            capture_output=True, text=True, timeout=_FFPROBE_TIMEOUT_S, check=False,
        )
        data = json.loads(proc.stdout or "{}")
    except Exception:
        LOG.debug("ffprobe failed on %s", path, exc_info=True)
        return {}
    tags = data.get("format", {}).get("tags", {})
    return tags if isinstance(tags, dict) else {}


def _apply_ffprobe_overrides(signals: Signals, path: Path) -> Signals:
    """Sharpen *signals* with embedded container tags, when available.

    A non-trivial embedded ``title`` tag always wins over a guessit/regex
    title (the latter can truncate, see :func:`_full_title_candidate`'s
    docstring), and an embedded ``date``/``year`` tag fills in a year the
    filename lacked. No-op when ffprobe found nothing.
    """
    tags = _ffprobe_tags(path)
    if not tags:
        return signals
    lower = {str(k).lower(): v for k, v in tags.items()}
    updates: Dict[str, Any] = {}

    title = lower.get("title")
    if title and str(title).strip():
        updates["title"] = str(title).strip()

    if signals.year is None:
        date = lower.get("date") or lower.get("year")
        if date:
            m = re.match(r"(\d{4})", str(date))
            if m:
                updates["year"] = int(m.group(1))

    if not updates:
        return signals
    return signals.model_copy(update=updates)


# ffprobe/container-tag keys that carry a Radarr/Jellyfin-style embedded id,
# mirroring the filename convention handled by :func:`extract_embedded_ids`.
_FFPROBE_TMDB_KEYS = ("tmdb", "tmdbid")
_FFPROBE_IMDB_KEYS = ("imdb", "imdbid", "imdb_id")


def _embedded_ids_from_tags(tags: Dict[str, Any], *,
                            is_true_episodic: bool = False) -> Optional[ExternalIds]:
    """Extract tmdb/imdb ids from ffprobe container tags, if present.

    Same acceptance rules as :func:`extract_embedded_ids`: a bare tmdb tag
    defaults to ``tmdb_movie`` unless *is_true_episodic* (derived from an
    actual SxxEyy filename marker, never a type guess).
    """
    if not tags:
        return None
    lower = {str(k).lower(): v for k, v in tags.items()}
    ids: Dict[str, Any] = {}

    for key in _FFPROBE_TMDB_KEYS:
        val = lower.get(key)
        if val is not None and str(val).strip().isdigit():
            ids["tmdb_tv" if is_true_episodic else "tmdb_movie"] = int(str(val).strip())
            break

    for key in _FFPROBE_IMDB_KEYS:
        val = lower.get(key)
        if val is not None and re.match(r"^tt\d+$", str(val).strip(), re.IGNORECASE):
            ids["imdb"] = str(val).strip()
            break

    if not ids:
        return None
    return ExternalIds.model_validate(ids)


def _full_title_candidate(stem: str) -> Optional[str]:
    """A title candidate that keeps a " - Subtitle" / ": Subtitle" tail.

    guessit's ``title`` field sometimes drops everything after a
    " - "/": " separator (e.g. "The Lord of the Rings - The Two Towers
    (2002)" -> title "The Lord of the Rings"), which then fails to resolve
    even though the resolver matches the *full* title fine. This reuses the
    regex filename parser — which never splits on that separator — purely
    for its title-cleaning, independent of whatever guessit decided.
    """
    return _parse_video_filename(stem).title


# A name that ``build_rename_target`` wrote with a TMDB id.
_OWN_NAME_RE = re.compile(
    r"^(?P<title>[^\[\]{}]+?) \((?P<year>(?:19|20)\d\d)\) \{tmdb-\d+\}"
    r"(?: - (?P<number>S(?P<season>\d{2,})E(?P<episode>\d{2,})(?P<more>(?:-?E\d{2,})*)"
    r"|\d{4}-\d\d-\d\d))?$")
_DATED_NAME_RE = re.compile(r" - (?:19|20)\d\d-\d\d-\d\d$")
# For the number of an episode when guessit does not give one.
_EPISODES_RE = re.compile(r"[Ss](\d{4}|\d{1,2})((?:[ ._-]?[EeXx]\d{1,3}|-\d{1,3}(?![0-9A-Za-z]))+)")
_YEAR_FIRST_RE = re.compile(r"(?<!\d)((?:19|20)\d\d)([ ._-]?)(\d\d)\2(\d\d)(?!\d)")
_YEAR_LAST_RE = re.compile(r"(?<!\d)(\d\d)([ ._-])(\d\d)\2((?:19|20)\d\d)(?!\d)")
# A double episode as a rename pattern writes it: 01x02-E03, 01X02-E03,
# 01 x 02-E03, 2005x01-E02, Season 01 Episode 02-E03. "Episode" needs "Season",
# and a year before " x " is no season, so these keep a number that ends a title.
# "Studio 60 x 02-E03" still gives season 60: it has the shape of "01 x 02-E03".
_CROSS_DOUBLE_RE = re.compile(
    r"(?<!\d)(?P<word>Season (?=\d+ Episode ))?(?P<season>(?:19|20)\d\d|\d{1,2})"
    r"(?(word) Episode |(?:[xX]|(?<!\d{4}) x ))"
    r"(?P<episode>\d{2,3})(?P<rest>(?:-?E\d{2,3})+)(?![0-9A-Za-z])")
# The name says itself that a number of four digits is a season.
_SEASON_MARKER_RE = re.compile(r"(?i)s\d{4}[ ._-]?e\d|(?:19|20)\d\dx\d{1,2}(?!\d)")


def _cross_double(stem: str) -> Optional["re.Match"]:
    """The double episode of a rename pattern in *stem*; its later numbers
    are all above the first, which keeps codec and release numbers out."""
    found = _CROSS_DOUBLE_RE.search(stem)
    if found and all(int(n) > int(found["episode"]) for n in re.findall(r"\d+", found["rest"])):
        return found
    return None


def _sure_date(stem: str) -> Optional[str]:
    """The date in *stem* as ``YYYY-MM-DD``, only when it has one reading: a
    year of four digits first, or last with one of the other numbers above 12,
    or both equal."""
    found = _YEAR_FIRST_RE.search(stem)
    if found:
        year, month, day = found[1], int(found[3]), int(found[4])
    else:
        found = _YEAR_LAST_RE.search(stem)
        if not found:
            return None
        first, second, year = int(found[1]), int(found[3]), found[4]
        if first > 12:
            day, month = first, second
        elif second > 12 or first == second:
            month, day = first, second
        else:
            return None
    try:
        return date(int(year), month, day).isoformat()
    except ValueError:
        return None


def _is_year_not_season(season: Any, name: str) -> bool:
    """True if *season* is a year that the name does not mark as a season, as
    in ``Blade Runner 2049 (2017)``."""
    return isinstance(season, int) and season >= 1900 and not _SEASON_MARKER_RE.search(name)


def _episode_number(path: Path, signals: Signals) -> Optional[str]:
    """What the new name of an episode says about which one it is: ``S01E02``,
    ``S01E01-E02`` or the date of a daily show. ``None`` when *path* gives
    neither."""
    own = _OWN_NAME_RE.match(path.stem)
    if own and own["number"]:
        return own["number"]
    cross = _cross_double(path.stem)  # guessit drops the later numbers
    if cross:
        return f"S{int(cross['season']):02d}E{cross['episode']}{cross['rest']}"
    guess: Dict[str, Any] = {}
    if _guessit is not None:
        try:
            guess = _guessit.guessit(path.name)
        except Exception:
            LOG.exception("guessit failed on %s", path)
    season, episode = guess.get("season"), guess.get("episode")
    if _is_year_not_season(season, path.stem):
        season = episode = None
    if not (isinstance(season, int) and episode is not None):
        m = _EPISODES_RE.search(path.stem)
        if m:
            season, episode = int(m[1]), [int(n) for n in re.findall(r"\d+", m[2])]
            if "-" in m[2]:
                episode = list(range(min(episode), max(episode) + 1))
    if not (isinstance(season, int) and episode is not None):
        dated = _sure_date(path.stem)
        if dated:
            return dated
        if guess.get("date"):  # a date with two readings
            return None
        season, episode = signals.season, signals.episode
    if season is None or episode is None:
        return None
    first, *rest = sorted(set(episode if isinstance(episode, list) else [episode]))
    if rest and rest == list(range(first + 1, rest[-1] + 1)):
        more = f"-E{rest[-1]:02d}"
    else:
        more = "".join(f"E{n:02d}" for n in rest)
    return f"S{season:02d}E{first:02d}{more}"


def extract_signals(file: LocalMediaFile, *, probe: bool = True) -> Signals:
    """Build a ``Signals`` bag describing *file* for metadatarr resolution.

    VIDEO: ``guessit`` when available, else a regex filename fallback —
    then sharpened by embedded container metadata (title/date, via
    ``ffprobe``) when ``ffprobe`` is installed; see
    :func:`_apply_ffprobe_overrides`.
    MUSIC: embedded tags via ``mutagen`` when available, else a regex
    filename fallback ("Artist - Title" / "NN Title").

    With ``probe=False`` only the file *name* is read: no ffprobe, no
    mutagen, nothing opened on disk. Use it for names that do not refer to
    a local file (e.g. a filename sent by an HTTP client).
    """
    stem = file.path.stem
    if file.kind == "video":
        own = _OWN_NAME_RE.match(stem)
        if own:
            # read the name back whole: guessit cuts a title at " - "
            episodic = own["number"] is not None
            signals = Signals(
                title=own["title"], year=int(own["year"]) if own["year"] else None,
                season=int(own["season"]) if own["season"] else None,
                episode=int(own["episode"]) if own["episode"] and not own["more"] else None,
                medium=MediaType.EPISODIC_SERIES if episodic else MediaType.MOVIE)
        else:
            signals = _guessit_video_signals(file.path)
            if signals is None:
                signals = _parse_video_filename(stem)
            cross = _cross_double(stem)
            if cross:
                # the same name with its first number as S01E02, which guessit reads
                single = file.path.with_name(
                    f"{stem[:cross.start()]}S{int(cross['season']):02d}E{cross['episode']}"
                    f"{stem[cross.end():]}{file.path.suffix}")
                parsed = _guessit_video_signals(single) or _parse_video_filename(single.stem)
                if signals.medium != MediaType.EPISODIC_SERIES:  # read as a film
                    # text after a leading number is no title, so the old one stays
                    signals = parsed.model_copy(update={"title": (cross.start() and parsed.title) or signals.title})
                # no year from the name: it can be the air year, and the search drops the show for it
                signals = signals.model_copy(update={"season": int(cross["season"]), "episode": int(cross["episode"])})
            if _DATED_NAME_RE.search(stem):  # guessit: a film, when it has a year too
                signals = signals.model_copy(update={"medium": MediaType.EPISODIC_SERIES})
        return _apply_ffprobe_overrides(signals, file.path) if probe else signals

    signals = _mutagen_music_signals(file.path) if probe else None
    if signals is not None:
        return signals
    return _parse_music_filename(stem)


# ---------------------------------------------------------------------------
# Embedded id extraction (Radarr/Sonarr/Jellyfin filename conventions)
# ---------------------------------------------------------------------------

# ``{tmdb-696806}``, ``{tmdbid-696806}``, ``[tmdbid-696806]``, ``tmdb=696806``.
_TMDB_ID_RE = re.compile(r"[\[{]tmdb(?:id)?[-=](\d+)[\]}]", re.IGNORECASE)
# ``{imdb-tt1254207}``, ``[imdbid-tt1254207]``.
_IMDB_ID_RE = re.compile(r"[\[{]imdb(?:id)?[-=](tt\d+)[\]}]", re.IGNORECASE)
# ``{tvdb-12345}``, ``[tvdbid-12345]``.
_TVDB_ID_RE = re.compile(r"[\[{]tvdb(?:id)?[-=](\d+)[\]}]", re.IGNORECASE)


def extract_embedded_ids(name: str, *, is_true_episodic: bool = False) -> Optional[ExternalIds]:
    """Extract Radarr/Sonarr/Jellyfin-style embedded ids from *name*.

    *name* may be a bare filename or a full path — both the file's own
    name and any parent folder name commonly carry the id tag (Radarr
    puts it in the movie folder name, e.g.
    ``The Adam Project (2022) {tmdb-696806}/...mkv``), so callers should
    pass the fully joined string (``str(path)``) to catch both.

    With several tags of one catalogue, the last one wins: that of the file
    name, after those of the folders.

    Only well-delimited ``{...}``/``[...]`` tag forms are matched, to
    avoid false positives on incidental digit runs in a title/year.
    Returns ``None`` when no id tag is found.

    ``{tmdb-}``/``{tmdbid-}`` ids default to ``tmdb_movie`` (Radarr
    convention: Radarr, not Sonarr, is what stamps a bare ``tmdb-`` tag)
    and only map to ``tmdb_tv`` when *is_true_episodic* is set — callers
    must derive that from an **actual SxxEyy marker found in the
    filename**, never from a shaky type guess (e.g. guessit's ``type``
    field), because a purely numeric title like ``65 (2023)`` must
    resolve as ``tmdb_movie``, not ``tmdb_tv`` (see media-archivist
    PR #46). ``{tvdb-}`` always maps to ``tvdb`` (TV-only catalog by
    construction — Sonarr's convention).
    """
    ids: Dict[str, Any] = {}

    found = _TMDB_ID_RE.findall(name)  # the last one is nearest to the file
    if found:
        ids["tmdb_tv" if is_true_episodic else "tmdb_movie"] = int(found[-1])

    found = _IMDB_ID_RE.findall(name)  # the last one is nearest to the file
    if found:
        ids["imdb"] = found[-1]

    found = _TVDB_ID_RE.findall(name)  # the last one is nearest to the file
    if found:
        ids["tvdb"] = int(found[-1])

    if not ids:
        return None
    return ExternalIds.model_validate(ids)


# ---------------------------------------------------------------------------
# YouTube video-id extraction (yt-dlp / TubeArchivist / tubesync filenames)
# ---------------------------------------------------------------------------

# YouTube video ids are always exactly 11 chars from this alphabet.
_YT_ID_CHARS = "A-Za-z0-9_-"
_YT_ID_TOKEN = f"[{_YT_ID_CHARS}]{{11}}"
# ``Some Title [dQw4w9WgXcQ].mp4`` — yt-dlp's ``%(title)s [%(id)s].%(ext)s``.
# Anchored to the whole bracket so an 11-char *substring* of a longer/shorter
# release-tag bracket (``[Bluray-1080p]``, ``[Directors Cut]``) never matches:
# the bracket content must be *exactly* 11 id-alphabet chars, nothing else.
_YT_ID_BRACKET_RE = re.compile(r"\[(" + _YT_ID_TOKEN + r")\]")
# ``dQw4w9WgXcQ.mp4`` — TubeArchivist names the file after the bare id.
_YT_ID_BARE_RE = re.compile(r"^(" + _YT_ID_TOKEN + r")$")
# ``..._d558tMKjvgc_...`` — tubesync-style underscore-delimited id. Requires
# underscore boundaries on both sides so it never fires on an incidental
# 11-char run inside an ordinary title.
_YT_ID_UNDERSCORE_RE = re.compile(r"(?<=_)(" + _YT_ID_TOKEN + r")(?=_)")

# A word, with or without digits after it (``Oppenheimer``, ``Terminator2``),
# is a title, not an id. A real id of this form is read in brackets.
_PLAIN_WORD_RE = re.compile(r"[A-Z]?[a-z]+\d*|[A-Z]+\d*")


def extract_youtube_id(name: str) -> Optional[str]:
    """Extract a yt-dlp/TubeArchivist/tubesync ``[VIDEOID]``-style YouTube id.

    *name* is a filename (basename or stem — an extension, if present, is
    stripped). Recognizes, most-specific first:

    - ``Title [VIDEOID].ext`` (yt-dlp's default ``%(id)s`` output template)
    - bare ``VIDEOID.ext`` (TubeArchivist), unless it is a word, with or without digits after it
    - ``..._VIDEOID_...`` underscore-delimited (tubesync)

    Deliberately conservative: a YouTube video id is *always* exactly 11
    characters from ``[A-Za-z0-9_-]``, so every pattern requires an exact
    11-char match at a well-delimited boundary — a release-tag bracket like
    ``[Bluray-1080p]`` (13 chars) or a 10/12-char bracketed string never
    matches. Returns ``None`` when nothing matches.
    """
    stem = Path(name).stem

    m = _YT_ID_BRACKET_RE.search(stem)
    if m:
        return m.group(1)

    m = _YT_ID_BARE_RE.match(stem)
    if m and not _PLAIN_WORD_RE.fullmatch(stem):
        return m.group(1)

    m = _YT_ID_UNDERSCORE_RE.search(stem)
    if m:
        return m.group(1)

    return None


def _enrich_from_tutubo(video_id: str) -> Optional[Dict[str, Any]]:
    """Best-effort real title/uploader/upload-date lookup for *video_id*.

    ``tutubo``'s public API (``Channel``/``Playlist``/``Video``) only lists
    videos *belonging to* a channel/playlist page — it has no
    fetch-a-single-video-by-id call. This reuses the same ``ytInitialData``
    parsing tutubo's own ``Channel._get_data``/``Channel.live`` use
    internally (``tutubo.transport.default_session`` + ``tutubo._utils.
    initial_data``) against the video's own watch page to recover
    ``videoDetails`` (title/author/publish date).

    # TODO: upstream a ``tutubo.channel.get_video(video_id)`` helper so
    # callers don't have to reach into these internals directly.

    Never raises: any failure (tutubo not installed, network, parsing) is
    swallowed and ``None`` is returned so the caller falls back to the
    filename-derived title.
    """
    try:
        from tutubo._utils import initial_data
        from tutubo.channel import _YT_COOKIES, _YT_HEADERS
        from tutubo.transport import default_session
    except ImportError:
        return None

    try:
        session = default_session()
        resp = session.get(
            f"https://www.youtube.com/watch?v={video_id}",
            headers=_YT_HEADERS, cookies=_YT_COOKIES, timeout=15,
        )
        resp.raise_for_status()
        data = initial_data(resp.text)
    except Exception:
        LOG.info("tutubo youtube enrich failed for %s", video_id, exc_info=True)
        return None

    details = data.get("videoDetails", {}) if isinstance(data, dict) else {}
    micro = (data.get("microformat", {}) or {}).get("playerMicroformatRenderer", {}) \
        if isinstance(data, dict) else {}

    title = details.get("title") or None
    author = details.get("author") or None
    upload_date = micro.get("uploadDate") or micro.get("publishDate")
    year = None
    if upload_date:
        m = re.match(r"(\d{4})", str(upload_date))
        if m:
            year = int(m.group(1))

    if not (title or author or year):
        return None
    return {"title": title, "artist": author, "year": year}


# ---------------------------------------------------------------------------
# Tagging
# ---------------------------------------------------------------------------

@dataclass
class TagResult:
    path: Path
    matched: bool
    external_ids: Optional[Dict[str, Any]]
    nfo_path: Optional[Path]
    action: Literal["wrote", "would-write", "skipped", "error"]
    note: str = ""
    # --rename outcome — always present, "off" when the feature isn't enabled.
    rename_action: Literal[
        "off", "renamed", "would-rename", "skipped-unmatched",
        "skipped-exists", "skipped-no-number", "skipped-unstable", "error",
    ] = "off"
    renamed_to: Optional[Path] = None
    # --write-tags outcome — always present, "off" when the feature isn't
    # enabled. See :func:`_write_music_tags`.
    tags_written: Literal[
        "off", "written", "would-write", "skipped-unmatched",
        "skipped-not-music", "error",
    ] = "off"
    tags_note: str = ""


# ---------------------------------------------------------------------------
# --write-tags (opt-in, destructive — embeds resolved metadata into the
# music file's OWN tags via mutagen, see tag_file's ``write_tags`` param)
# ---------------------------------------------------------------------------

# Standard MP4 "quicktime" atom names for the fields Easy* interfaces don't
# cover uniformly; freeform atoms (``----:...``) carry ISRC/MusicBrainz,
# which have no reserved iTunes atom.
_MP4_ATOM_MAP = {"title": "\xa9nam", "artist": "\xa9ART", "date": "\xa9day",
                 "genre": "\xa9gen", "album": "\xa9alb"}
_ID3_FRAMES = {"title": "TIT2", "artist": "TPE1", "date": "TDRC", "genre": "TCON", "album": "TALB"}


def _tags_backup(path: Path) -> Path:
    """The ``--backup-tags`` file of the media file *path*."""
    return path.with_name(path.name + ".origtags.json")


def _backup_tags_sidecar(path: Path, tags: Dict[str, Any]) -> None:
    """Dump *tags* (the file's tags BEFORE any write-tags modification) to
    a ``<file>.origtags.json`` sidecar, so a user can manually restore them.

    Best-effort and never clobbers an existing backup — only the very first
    write-tags pass over a file gets to record the pristine original.
    """
    backup_path = _tags_backup(path)
    if backup_path.exists():
        return
    try:
        serializable = {
            str(k): ([str(v) for v in val] if isinstance(val, list) else str(val))
            for k, val in tags.items()
        }
        backup_path.write_text(json.dumps(serializable, indent=2, sort_keys=True),
                               encoding="utf-8")
    except OSError as exc:
        LOG.warning("write-tags: failed to write backup sidecar for %s: %s", path, exc)


def _check_riff(path: Path) -> None:
    """Raise ``ValueError`` for a RIFF file whose sizes are wrong: writing tags
    into it moves or cuts audio. A file that is not RIFF passes."""
    size = path.stat().st_size
    with path.open("rb") as fh:
        head = fh.read(12)
        if head[:4] != b"RIFF":  # an MP3 stream named .wav, for example
            return
        end = 8 + int.from_bytes(head[4:8], "little")
        fits = head[8:] == b"WAVE" and end <= size
        position = 12
        while fits and position < end:
            fh.seek(position)
            chunk = fh.read(8)
            length = int.from_bytes(chunk[4:], "little")
            # an empty data chunk leaves its samples unread, and zero bytes read as
            # empty chunks with no name
            unreadable = (chunk[:4] == b"data" and not length) or not all(32 <= c < 127 for c in chunk[:4])
            position += 8 + length + (length & 1)
            # one byte over: a pad that the RIFF size does not count
            fits = len(chunk) == 8 and not unreadable and position <= min(size, end + 1)
    if not fits:
        raise ValueError("not a .wav whose sizes are right; nothing is written")


def _write_music_tags(path: Path, *, fields: Dict[str, str],
                      isrc: Optional[str], mb_recording_id: Optional[str],
                      backup_tags: bool) -> None:
    """Write *fields* (plus ISRC / MusicBrainz recording id, when known)
    into *path*'s own tags via mutagen — ID3 for mp3, Vorbis comments for
    flac/ogg/opus, MP4 atoms (+ freeform atoms for isrc/mb id) for m4a.

    Only sets the fields given — never clears/clobbers unrelated existing
    tags. Raises on failure (caller wraps in try/except); mutagen's
    ``save()`` is format-safe, so a failure never leaves a half-written
    tag block.
    """
    ext = path.suffix.lower()
    if ext == ".wav":
        _check_riff(path)

    if ext == ".mp3":
        from mutagen.easyid3 import EasyID3
        from mutagen.id3 import ID3NoHeaderError

        try:
            audio = EasyID3(path)
        except ID3NoHeaderError:
            audio = _mutagen.File(path, easy=True)  # type: ignore[union-attr]
            audio.add_tags()
            audio.save()  # EasyID3 reads the tag from the file
            audio = EasyID3(path)
        if backup_tags:
            _backup_tags_sidecar(path, dict(audio))
        for key, value in fields.items():
            audio[key] = value
        if isrc:
            audio["isrc"] = isrc
        if mb_recording_id:
            audio["musicbrainz_trackid"] = mb_recording_id
        audio.save()
        return

    if ext in (".m4a", ".mp4", ".m4b"):
        from mutagen.mp4 import MP4, MP4FreeForm

        audio = MP4(path)
        if backup_tags:
            _backup_tags_sidecar(path, dict(audio.tags or {}))
        for key, value in fields.items():
            atom = _MP4_ATOM_MAP.get(key)
            if atom:
                audio[atom] = [value]
        if isrc:
            audio["----:com.apple.iTunes:ISRC"] = [MP4FreeForm(isrc.encode("utf-8"))]
        if mb_recording_id:
            audio["----:com.apple.iTunes:MusicBrainz Track Id"] = [
                MP4FreeForm(mb_recording_id.encode("utf-8"))]
        audio.save()
        return

    # FLAC/OGG/OPUS and other Vorbis-comment formats: mutagen's generic
    # easy=True object already accepts arbitrary comment keys, no Easy*
    # wrapper (or its restricted key set) needed.
    audio = _mutagen.File(path, easy=True)  # type: ignore[union-attr]
    if audio is None:
        raise ValueError(f"mutagen could not identify audio format: {path}")
    if audio.tags is None:
        audio.add_tags()
    if backup_tags:
        _backup_tags_sidecar(path, dict(audio))
    from mutagen import id3

    if isinstance(audio.tags, id3.ID3):  # a .wav holds ID3 frames, which have no easy names
        for key, value in fields.items():
            audio.tags.add(getattr(id3, _ID3_FRAMES[key])(encoding=3, text=[value]))
        if isrc:
            audio.tags.add(id3.TSRC(encoding=3, text=[isrc]))
        if mb_recording_id:
            audio.tags.add(id3.UFID(owner="http://musicbrainz.org", data=mb_recording_id.encode("utf-8")))
    else:
        for key, value in fields.items():
            audio[key] = value
        if isrc:
            audio["isrc"] = isrc
        if mb_recording_id:
            audio["musicbrainz_trackid"] = mb_recording_id
    audio.save()


def _write_tags_for_file(path: Path, *, media_kind: str, matched: bool,
                         signals: Signals, external_ids: Optional[Dict[str, Any]],
                         resolved_album: Optional[str], resolved_isrc: Optional[str],
                         dry_run: bool, backup_tags: bool) -> "tuple[str, str]":
    """Compute (and, unless *dry_run*, perform) writing resolved metadata
    into *path*'s own audio tags.

    Returns ``(tags_written_action, note)``. Never raises — any mutagen
    failure is captured as ``("error", str(exc))`` so one bad file never
    aborts a batch run.

    SAFETY (never relaxed):

    - Only ``media_kind == "music"`` files are ever considered — video/other
      files are always ``"skipped-not-music"``.
    - Only a CONFIDENT match (``matched=True``) is ever written — an
      unidentified file is never stamped with a guess
      (``"skipped-unmatched"``).
    - ``dry_run`` computes and reports the fields that WOULD be written
      (``"would-write"``) without opening/touching the file at all.
    - Never clobbers unrelated existing tags — only the resolved fields are
      set.
    """
    if media_kind != "music":
        return "skipped-not-music", ""
    if not matched:
        return "skipped-unmatched", ""
    if _mutagen is None:
        return "error", "mutagen is not installed (the '[tag]' extra)"

    fields: Dict[str, str] = {}
    if signals.title:
        fields["title"] = signals.title
    if signals.artist:
        fields["artist"] = signals.artist
    if signals.year is not None:
        fields["date"] = str(signals.year)
    if signals.content_genres:
        fields["genre"] = signals.content_genres[0]
    if resolved_album:
        fields["album"] = resolved_album

    mb_recording_id = (external_ids or {}).get("musicbrainz_recording")
    isrc = resolved_isrc or (external_ids or {}).get("isrc")

    written = sorted(fields.keys())
    if isrc:
        written.append("isrc")
    if mb_recording_id:
        written.append("musicbrainz_recording")

    if not written:
        return "skipped-unmatched", "no resolved metadata to write"

    note = ", ".join(written)
    if dry_run:
        return "would-write", note

    try:
        _write_music_tags(path, fields=fields, isrc=isrc,
                          mb_recording_id=mb_recording_id, backup_tags=backup_tags)
    except Exception as exc:
        LOG.exception("write-tags: failed to write tags for %s", path)
        return "error", str(exc)

    return "written", note


# ---------------------------------------------------------------------------
# Rename (opt-in, destructive — see tag_file's ``rename`` parameter)
# ---------------------------------------------------------------------------

# Windows/POSIX-illegal path characters plus control chars; kept conservative
# so a title survives round-tripping through any of the filesystems a
# Jellyfin/Kodi library might live on (NTFS, exFAT, ext4, ...).
_ILLEGAL_CHARS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _sanitize_name_component(text: str) -> str:
    """Strip filesystem-illegal characters from a single path component."""
    text = _ILLEGAL_CHARS_RE.sub("", text)
    text = re.sub(r"\s+", " ", text).strip(" .")
    return text or "untitled"


def _tmdb_id_from_external_ids(external_ids: Optional[Dict[str, Any]]) -> Optional[int]:
    if not external_ids:
        return None
    return external_ids.get("tmdb_movie") or external_ids.get("tmdb_tv")


def build_rename_target(*, signals: Signals, media_kind: str,
                        external_ids: Optional[Dict[str, Any]],
                        ext: str, pattern: Optional[str] = None,
                        number: Optional[str] = None) -> str:
    """Build a sanitized target basename (incl. leading ``.``-extension).

    Built-in patterns, keyed by *media_kind* (Radarr/Jellyfin conventions):

    - ``movie``:    ``Title (Year) {tmdb-ID}.ext`` — ID omitted if unknown.
    - ``episodic``: ``Title (Year) {tmdb-ID} - SxxEyy.ext``, each part
                    omitted when unknown. *number* replaces ``SxxEyy``.
    - ``music``:    ``Artist - Title.ext``.

    *pattern*, when given, is a small ``{title}``/``{year}``/``{id}``/
    ``{artist}``/``{season}``/``{episode}`` format string — no full
    templating engine, just ``str.format`` over a fixed field set with each
    substituted value pre-sanitized.
    """
    title = _sanitize_name_component(signals.title or "untitled")
    year = signals.year
    tmdb_id = _tmdb_id_from_external_ids(external_ids)
    artist = _sanitize_name_component(signals.artist or "") if signals.artist else ""
    season = signals.season
    episode = signals.episode

    if pattern:
        if number and number.startswith("S") and (episode is None or number.count("E") > 1):  # a double episode
            season_text, episode_text = number[1:].split("E", 1)
        else:
            season_text = f"{season:02d}" if season is not None else ""
            episode_text = f"{episode:02d}" if episode is not None else ""
        fields = {
            "title": title,
            "year": year if year is not None else "",
            "id": tmdb_id if tmdb_id is not None else "",
            "artist": artist,
            "season": season_text,
            "episode": episode_text,
        }
        try:
            base = pattern.format(**fields)
        except (KeyError, IndexError) as exc:
            LOG.warning("rename pattern %r has the unknown field %s: %r is named by its title",
                        pattern, exc, title)
            base = title
        else:
            empty = [name for name, value in fields.items()
                     if value == "" and f"{{{name}" in pattern]
            if empty:
                LOG.warning("rename pattern: no value for %s in the name of %r",
                            ", ".join(empty), title)
        base = _sanitize_name_component(base)
        return f"{base}{ext}"

    if media_kind == "music":
        base = f"{artist} - {title}" if artist else title
        return f"{_sanitize_name_component(base)}{ext}"

    year_part = f" ({year})" if year is not None else ""
    id_part = f" {{tmdb-{tmdb_id}}}" if tmdb_id is not None else ""
    base = f"{title}{year_part}{id_part}"
    if number is None and season is not None and episode is not None:
        number = f"S{season:02d}E{episode:02d}"
    if media_kind == "episodic" and number:
        base += f" - {number}"
    return f"{_sanitize_name_component(base)}{ext}"


def _is_folder_of(name: str, folder_name: str, tmdb_id: Optional[int]) -> bool:
    """True if the folder *name* is *folder_name* in any case, with or without
    the tag of *tmdb_id*."""
    tag = _TMDB_ID_RE.search(name)
    if tag and int(tag[1]) == tmdb_id:
        name = (name[:tag.start()] + name[tag.end():]).strip()
    return name.casefold() == folder_name.casefold()


def _plan_rename_target(*, path: Path, signals: Signals, media_kind: str,
                        external_ids: Optional[Dict[str, Any]],
                        pattern: Optional[str], folderize: bool,
                        number: Optional[str] = None) -> Path:
    named = signals
    if pattern and "{year" in pattern and media_kind == "episodic" and signals.year is None:
        # no search ran (the name holds an id): {year} comes from the name itself
        year = _guessit.guessit(path.name).get("year") if _guessit else _parse_video_filename(path.stem).year
        # guessit gives a list for two years; a year that is the season is no year
        if isinstance(year, int) and not (number or "").startswith(f"S{year}E"):
            named = signals.model_copy(update={"year": year})
    new_name = build_rename_target(
        signals=named, media_kind=media_kind, external_ids=external_ids,
        ext=path.suffix, pattern=pattern, number=number,
    )
    if folderize:
        folder_name = _sanitize_name_component(
            f"{_sanitize_name_component(signals.title or 'untitled')}"
            + (f" ({signals.year})" if signals.year is not None else "")
        )
        if not _is_folder_of(path.parent.name, folder_name,
                             _tmdb_id_from_external_ids(external_ids)):
            return path.parent / folder_name / new_name
    return path.parent / new_name


DEFAULT_JOURNAL_NAME = ".metadatarr-rename-journal.jsonl"


def default_journal_path(root: str) -> Path:
    """Default rename-journal location: ``<root>/.metadatarr-rename-journal.jsonl``."""
    return Path(root) / DEFAULT_JOURNAL_NAME


def _append_journal_record(journal_path: Path, record: Dict[str, Any]) -> None:
    """Append one JSONL record to *journal_path*.

    Best-effort: a journal write failure is logged but must never fail the
    rename it's recording (the file has already been moved by the time
    this runs).
    """
    try:
        journal_path.parent.mkdir(parents=True, exist_ok=True)
        with journal_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")
    except OSError as exc:
        LOG.warning("rename journal: failed to append to %s: %s", journal_path, exc)


def _move_atomic(src: Path, dst: Path) -> Optional[str]:
    """Move *src* -> *dst*, atomic within a filesystem.

    Returns ``None`` on success, or an error string on failure. Never
    partially moves: on a cross-filesystem rename (``OSError`` with
    ``errno.EXDEV``) the source is left untouched and an error is reported
    rather than falling back to copy+delete.
    """
    try:
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.replace(src, dst)
    except OSError as exc:
        return str(exc)
    return None


def _second_run_target(*, path: Path, target: Path, signals: Signals,
                       external_ids: Optional[Dict[str, Any]],
                       pattern: Optional[str], folderize: bool,
                       min_confidence: Optional[float]) -> Path:
    """Where a second run would move the file that this run moves from *path*
    to *target*: its name is that of *target*, its content that of *path*."""
    content_ids = None
    if target.suffix.lower() in AUDIO_EXTS:
        file = LocalMediaFile(path=target, kind="music")
        read = _mutagen_music_signals(path) or _parse_music_filename(target.stem)
    else:
        file = LocalMediaFile(path=target, kind="video")
        read = _apply_ffprobe_overrides(extract_signals(file, probe=False), path)
        content_ids = _embedded_ids_from_tags(_ffprobe_tags(path))
    if extract_embedded_ids(str(target)) is None and content_ids is None:  # that run searches again
        youtube_id = extract_youtube_id(target.name)
        external_ids = None
        if youtube_id is None or youtube_id == target.stem:
            read, external_ids, _ = _search(read, file, min_confidence)
        if external_ids is None and youtube_id is None:
            return target  # no match, so that run moves nothing
    media_kind = _media_kind(read)
    return _plan_rename_target(
        path=target, signals=read, media_kind=media_kind, external_ids=external_ids,
        pattern=pattern, folderize=folderize,
        number=_episode_number(target, read) if media_kind == "episodic" else None)


def _apply_rename(*, path: Path, nfo_path: Optional[Path], matched: bool,
                  signals: Signals, media_kind: str,
                  external_ids: Optional[Dict[str, Any]],
                  dry_run: bool, rename_pattern: Optional[str],
                  rename_folder: bool,
                  journal_path: Optional[Path] = None,
                  min_confidence: Optional[float] = None,
                  planned: Optional[Dict[Path, bool]] = None,
                  rename_unstable: bool = False) -> "tuple[str, Optional[Path], str]":
    """Compute (and, unless dry_run, perform) the rename for one file.

    Returns ``(rename_action, renamed_to, reason)``; the reason is that of
    ``"skipped-unstable"``, which ``rename_unstable`` turns off.
    Never touches the media file's
    content — only its name/location. Never raises: any move failure is
    captured as ``("error", None)``.

    When *journal_path* is given and a real (non-dry-run) move happens, one
    JSONL record is appended recording the media move (and the ``.nfo``
    move, if one happened) so it can later be undone — see
    :func:`undo_renames`. Dry-run and skipped/error outcomes are never
    journaled.

    A dry run records in *planned* the names that its moves would take and
    free, so a later file meets them as in a real run.
    """
    if not matched:
        return "skipped-unmatched", None, ""

    number = None
    if media_kind == "episodic":
        number = _episode_number(path, signals)
        if number is None and not rename_pattern:  # a name without it would not say which episode this is
            return "skipped-no-number", None, ""
    target = _plan_rename_target(
        path=path, signals=signals, media_kind=media_kind,
        external_ids=external_ids, pattern=rename_pattern,
        folderize=rename_folder, number=number,
    )

    # already correctly named/placed — nothing to move.
    if target != path and not rename_unstable:
        rerun = partial(
            _second_run_target, path=path, signals=signals, external_ids=external_ids,
            pattern=rename_pattern, folderize=rename_folder, min_confidence=min_confidence)
        second = rerun(target=target)
        if second != target:
            # taken in its place when only punctuation differs and it still marks
            # the episode, so nothing is lost
            if (not _EPISODES_RE.search(second.name)
                    or re.sub(r"[\W_]", "", str(second)) != re.sub(r"[\W_]", "", str(target))
                    or rerun(target=second) != second):
                later = second.name if second.parent == target.parent else str(second)
                return "skipped-unstable", None, (
                    f"{path.name!r} would become {target.name!r}, and a second run would make "
                    f"{later!r} of it; change --rename-pattern, or use --rename-unstable")
            target = second

    # already correctly named/placed — nothing to move.
    if target == path:
        return ("would-rename" if dry_run else "renamed"), target, ""

    planned = {} if planned is None else planned
    target_exists = planned.get(target)  # None: no planned move touches the name
    if target_exists is None:
        target_exists = False
        if target.exists():
            try:
                target_exists = not target.samefile(path)
            except OSError:
                target_exists = True
    if target_exists:
        return "skipped-exists", None, ""

    if dry_run:
        planned[target], planned[path] = True, False
        return "would-rename", target, ""

    error = _move_atomic(path, target)
    if error is not None:
        return "error", None, ""

    tags_record: Dict[str, str] = {}
    old_tags, new_tags = _tags_backup(path), _tags_backup(target)
    if old_tags.exists() and not os.path.lexists(new_tags):
        if _move_atomic(old_tags, new_tags) is None:
            tags_record = {"old_tags": str(old_tags), "new_tags": str(new_tags)}

    moved_nfo_from: Optional[Path] = None
    moved_nfo_to: Optional[Path] = None
    if nfo_path is not None and nfo_path.exists():
        nfo_target = target.with_suffix(".nfo")
        if nfo_target.exists():
            try:
                same = nfo_target.samefile(nfo_path)
            except OSError:
                same = False
            if not same:
                # Media file already moved successfully; don't lose the nfo
                # (leave it where it is) but the media rename itself stands.
                LOG.warning(
                    "rename: nfo target %s already exists, leaving old nfo at %s",
                    nfo_target, nfo_path)
                if journal_path is not None:
                    _append_journal_record(journal_path, {
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "old_path": str(path), "new_path": str(target),
                        "old_nfo": None, "new_nfo": None, **tags_record,
                    })
                return "renamed", target, ""
        nfo_error = _move_atomic(nfo_path, nfo_target)
        if nfo_error is not None:
            LOG.warning("rename: failed to move nfo %s -> %s: %s",
                       nfo_path, nfo_target, nfo_error)
        else:
            moved_nfo_from, moved_nfo_to = nfo_path, nfo_target

    if journal_path is not None:
        _append_journal_record(journal_path, {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "old_path": str(path), "new_path": str(target),
            "old_nfo": str(moved_nfo_from) if moved_nfo_from else None,
            "new_nfo": str(moved_nfo_to) if moved_nfo_to else None,
            **tags_record,
        })

    return "renamed", target, ""


def _media_kind(signals: Signals) -> str:
    if signals.medium == MediaType.MUSIC:
        return "music"
    if signals.medium == MediaType.EPISODIC_SERIES or (
        signals.season is not None or signals.episode is not None
    ):
        return "episodic"
    return "movie"


def _confident(result, min_confidence: Optional[float]) -> bool:
    """True unless every accepted catalogue match is below *min_confidence*."""
    return min_confidence is None or any(
        m.confidence >= min_confidence for m in result.accepted)


def _search(signals: Signals, file: LocalMediaFile, min_confidence: Optional[float]
            ) -> "tuple[Signals, Optional[Dict[str, Any]], str]":
    """Search the catalogues for *file*: ``(signals, external ids, note)``,
    the ids ``None`` when nothing matches."""
    def found(query: Signals) -> "tuple[Signals, Optional[Dict[str, Any]]]":
        result = resolve(query)
        if result.signals is not None and result.external_ids is not None:
            ids = {k: v for k, v in result.external_ids.model_dump().items()
                   if v and k != "extra"}
            if ids and _confident(result, min_confidence):
                return result.signals, ids
        return query, None

    ids: Optional[Dict[str, Any]] = None
    note = ""
    original_title = signals.title
    try:
        signals, ids = found(signals)
    except Exception as exc:
        # A provider failure (network, missing key, bad response) must never
        # abort the run — the file gets a filename-only nfo.
        LOG.warning("metadatarr resolve failed for %s: %s", file.path, exc)
        note = f"resolve failed: {exc}"

    # guessit can drop a " - Subtitle" tail from the title ("The Lord of the
    # Rings - The Two Towers (2002)"), so a video that does not match is
    # searched once more with the fuller title.
    if ids is None and file.kind == "video":
        alt_title = _full_title_candidate(file.path.stem)
        if alt_title and alt_title != original_title:
            try:
                alt_signals, ids = found(signals.model_copy(update={"title": alt_title}))
                if ids is not None:
                    signals, note = alt_signals, "matched (full-title retry)"
            except Exception as exc:
                LOG.warning("metadatarr resolve (full-title retry) failed for %s: %s",
                            file.path, exc)
    return signals, ids, note


def tag_file(file: LocalMediaFile, *, write_nfo: bool = True,
            dry_run: bool = False, min_confidence: Optional[float] = None,
            rename: bool = False, rename_pattern: Optional[str] = None,
            rename_folder: bool = False, incremental: bool = False,
            force: bool = False,
            rename_journal: Optional[Path] = None,
            write_tags: bool = False, backup_tags: bool = False,
            planned_renames: Optional[Dict[Path, bool]] = None,
            rename_unstable: bool = False) -> TagResult:
    """Resolve *file* via metadatarr and write (or preview) its ``.nfo``.

    Never raises: any failure to read/resolve the file is captured in the
    returned :class:`TagResult` (``action="error"``) so a bad file never
    aborts a batch run.

    With ``min_confidence``, a title search matches only when an accepted
    catalogue match has at least that confidence. Embedded ids, YouTube ids and
    audio fingerprints carry no confidence.

    ``rename`` (default ``False``, opt-in) additionally renames/moves the
    media file — and its ``.nfo`` sidecar, if any — to a clean
    Radarr/Jellyfin-style name built from the RESOLVED metadata; see
    :func:`build_rename_target`. Safety rules (never relaxed):

    - Only a CONFIDENT match (``matched=True``) is ever renamed — a
      filename-only guess never moves a file the run couldn't identify.
    - An episode whose name gives no episode number and no date is not renamed
      without a *rename_pattern* (``rename_action="skipped-no-number"``).
    - ``dry_run`` still applies: the planned rename is computed and
      reported via ``rename_action="would-rename"``/``renamed_to``, but
      nothing is moved.
    - Collision-safe: an existing, different file at the target path is
      never overwritten (``rename_action="skipped-exists"``).
    - A name that a second run would change is not taken
      (``rename_action="skipped-unstable"``) unless ``rename_unstable``.
    - Atomic within a filesystem (``os.replace``); a cross-filesystem move
      is reported as an error rather than partially completed.
    - Never edits file *content* — only name/location.

    ``incremental`` (default ``False``, opt-in) makes re-running over a
    huge library fast: a file already considered "tagged" is skipped
    WITHOUT resolving — no :func:`~metadatarr.resolve.resolve`/
    :func:`~metadatarr.resolve.enrich` call, no network — which is the
    whole point for 40k+ file libraries. "Already tagged" means a sibling
    ``.nfo`` already exists (only checked when ``write_nfo`` is on); when
    ``rename`` is also on, the file's name must additionally already carry
    an embedded catalog id (``{tmdb-...}``/``{imdb-...}``/``{tvdb-...}``,
    see :func:`extract_embedded_ids`) — a cheap, resolve-free proxy for
    "already matches the rename target" — otherwise it's still considered
    unfinished and is (re)processed normally. ``force`` (default ``False``)
    overrides ``incremental`` and always re-tags, even when a sidecar
    exists; ``force`` beats ``incremental``.

    ``write_tags`` (default ``False``, opt-in and DESTRUCTIVE — it modifies
    the media file's own tag block) additionally embeds the resolved
    metadata (title/artist/date/genre/album, plus ISRC and MusicBrainz
    recording id when known) into the audio file's native tags via
    mutagen, so it travels with the file to any player — not just the
    ``.nfo``. MUSIC ONLY; a video file is always
    ``tags_written="skipped-not-music"``. Safety rules (never relaxed):

    - Only a CONFIDENT match (``matched=True``) is ever written — an
      unidentified file's tags are left untouched
      (``tags_written="skipped-unmatched"``).
    - ``dry_run`` still applies: the fields that would be written are
      computed and reported (``tags_written="would-write"``,
      ``tags_note``), but the file is never opened for writing.
    - Never clobbers unrelated existing tags — only the resolved fields
      are set.
    - Never raises: a mutagen failure is captured as
      ``tags_written="error"`` so one bad file never aborts a batch run.
    - ``backup_tags`` (default ``False``): before the FIRST write-tags
      modification of a file, dump its pre-write tags to a
      ``<file>.origtags.json`` sidecar so they can be manually restored.
      Off by default to avoid littering the library with sidecars on
      every run; opt in for extra safety on a first pass.
    - Composes with ``write_nfo``: run with both, or ``write_nfo=False,
      write_tags=True`` to embed metadata only, with no ``.nfo``.
    """
    nfo_path = file.path.with_suffix(".nfo")
    if incremental and not force and write_nfo and nfo_path.exists():
        already_done = True
        if rename and extract_embedded_ids(str(file.path)) is None:
            already_done = False
        if already_done:
            return TagResult(
                path=file.path, matched=False, external_ids=None,
                nfo_path=nfo_path, action="skipped",
                note="already tagged (incremental)",
                rename_action="skipped-exists" if rename else "off",
            )

    if not os.path.lexists(file.path):  # moved or deleted since the scan; a dead link stays
        return TagResult(path=file.path, matched=False, external_ids=None,
                         nfo_path=None, action="skipped", note="the file is gone")

    try:
        signals = extract_signals(file)
    except Exception as exc:  # pragma: no cover — defensive, extractors are safe
        LOG.exception("failed to extract signals for %s", file.path)
        return TagResult(path=file.path, matched=False, external_ids=None,
                         nfo_path=None, action="error", note=str(exc))

    external_ids: Optional[Dict[str, Any]] = None
    matched = False
    note = ""
    # Populated only by the audio-fingerprint (Shazam) fallback below, which
    # is the one source that hands back an album/ISRC directly — Signals has
    # no album field, and other match paths don't surface ISRC. Feeds
    # write_tags (see _write_tags_for_file).
    resolved_album: Optional[str] = None
    resolved_isrc: Optional[str] = None

    # A "real" SxxEyy marker in the filename itself — never guessit's type
    # guess — is the only thing allowed to route a bare {tmdb-} tag to
    # tmdb_tv instead of the Radarr-convention default tmdb_movie.
    # a dated name that this module wrote is an episode too
    is_true_episodic = bool(_SXXEXX_RE.search(file.path.stem)
                            or _DATED_NAME_RE.search(file.path.stem)
                            or _SEASON_MARKER_RE.search(file.path.stem))
    seed_ids = extract_embedded_ids(str(file.path), is_true_episodic=is_true_episodic)
    if seed_ids is None and file.kind == "video":
        # No id in the filename — Radarr/Jellyfin sometimes stamp one into
        # the container instead. Optional, ffprobe-gated (see
        # `_ffprobe_tags`): silently {} when ffprobe is absent or the file
        # carries no such tag.
        seed_ids = _embedded_ids_from_tags(
            _ffprobe_tags(file.path), is_true_episodic=is_true_episodic)

    # No Radarr/Sonarr/Jellyfin catalog id -> check for a yt-dlp/
    # TubeArchivist/tubesync ``[VIDEOID]``-style filename. A catalog id
    # (checked above) always wins: YouTube content isn't in tmdb/imdb/tvdb,
    # so the YouTube video id is only used as a last resort before the
    # generic title/year resolver.
    youtube_id = extract_youtube_id(file.path.name) if seed_ids is None else None

    if seed_ids is not None:
        # Authoritative: an id embedded by Radarr/Sonarr/Jellyfin beats a
        # title/year guess. Skip resolve() entirely and try to expand the
        # seed into the full cross-catalog id set; fall back to the raw
        # seed id (still authoritative on its own) if that fails.
        seed_dict = {
            k: v for k, v in seed_ids.model_dump().items()
            if v and k != "extra"
        }
        external_ids = seed_dict
        matched = True
        note = "matched (embedded id)"
        try:
            expanded = enrich(seed_ids, medium=signals.medium)
            expanded_dict = {
                k: v for k, v in expanded.model_dump().items()
                if v and k != "extra"
            }
            if expanded_dict:
                external_ids = expanded_dict
        except Exception as exc:
            LOG.warning("metadatarr enrich failed for %s: %s", file.path, exc)
    # a bare 11-character name can be a title (``Oppenheimer``), so the
    # title search comes first for it
    elif youtube_id is None or youtube_id == file.path.stem:
        signals, external_ids, note = _search(signals, file, min_confidence)
        matched = external_ids is not None

        # Music fingerprint fallback: a music file that couldn't be matched by
        # embedded tags / filename (obscure or mistagged) can often still be
        # identified from the audio itself via Shazam (metadatarr.identify).
        # Optional — only runs when the ``[identify]`` extra (xazam) is
        # installed; any failure degrades silently to a filename-only nfo.
        if not matched and file.kind == "music" and youtube_id is None:
            try:
                from metadatarr.identify import identify_audio
            except ImportError:
                identify_audio = None  # type: ignore[assignment]
            if identify_audio is not None:
                try:
                    am = identify_audio(str(file.path))
                    if am.matched:
                        dumped = (am.external_ids.model_dump()
                                  if am.external_ids is not None else {})
                        am_ids = {k: v for k, v in dumped.items()
                                  if v and k != "extra"}
                        if am_ids or am.signals is not None:
                            external_ids = am_ids
                            matched = True
                            if am.signals is not None:
                                signals = am.signals
                            note = "matched (audio fingerprint)"
                            resolved_album = am.album or None
                            resolved_isrc = am.isrc
                except Exception as exc:
                    LOG.info("audio fingerprint identify failed for %s: %s",
                             file.path, exc)

    if youtube_id is not None and not matched:
        # The YouTube video id IS the canonical id for YouTube-sourced
        # content — it's never in tmdb/imdb/tvdb. mediavocab's ExternalIds
        # model has no dedicated video-id field yet (only
        # ``youtube_channel_id``), so it's carried in the free-form
        # ``extra`` dict.
        # TODO: add a ``youtube_video`` field to mediavocab.ExternalIds.
        external_ids = {"extra": {"youtube": youtube_id}}
        matched = True
        note = "matched (youtube id)"
        # Optional: real title/uploader/upload-year via tutubo, in addition
        # to (never instead of) the id — a network/parsing failure here
        # must never downgrade the match, only skip the nicer title.
        try:
            enriched = _enrich_from_tutubo(youtube_id)
        except Exception as exc:  # pragma: no cover — defensive belt+braces
            LOG.info("youtube enrich failed for %s: %s", file.path, exc)
            enriched = None
        if enriched:
            updates = {k: v for k, v in enriched.items() if v}
            if updates:
                signals = signals.model_copy(update=updates)
    media_kind = _media_kind(signals)

    if not signals.title:
        tags_written, tags_note = (
            _write_tags_for_file(
                file.path, media_kind=media_kind, matched=matched,
                signals=signals, external_ids=external_ids,
                resolved_album=resolved_album, resolved_isrc=resolved_isrc,
                dry_run=dry_run, backup_tags=backup_tags,
            ) if write_tags else ("off", "")
        )
        return TagResult(path=file.path, matched=False, external_ids=None,
                         nfo_path=None, action="skipped",
                         note=note or "no title could be determined",
                         tags_written=tags_written, tags_note=tags_note)

    def _do_rename(nfo_path_for_rename: Optional[Path]) -> "tuple[str, Optional[Path]]":
        nonlocal note
        if not rename:
            return "off", None
        action, renamed_to, reason = _apply_rename(
            path=file.path, nfo_path=nfo_path_for_rename, matched=matched,
            signals=signals, media_kind=media_kind, external_ids=external_ids,
            dry_run=dry_run, rename_pattern=rename_pattern,
            rename_folder=rename_folder, journal_path=rename_journal,
            planned=planned_renames, min_confidence=min_confidence,
            rename_unstable=rename_unstable,
        )
        if action == "skipped-no-number":
            note = f"{note or 'matched'}; not renamed: no episode number or date in the name"
        elif reason:
            note = f"{note or 'matched'}; not renamed: {reason}"
        return action, renamed_to

    def _do_write_tags() -> "tuple[str, str]":
        if not write_tags:
            return "off", ""
        return _write_tags_for_file(
            file.path, media_kind=media_kind, matched=matched,
            signals=signals, external_ids=external_ids,
            resolved_album=resolved_album, resolved_isrc=resolved_isrc,
            dry_run=dry_run, backup_tags=backup_tags,
        )

    if not write_nfo:
        tags_written, tags_note = _do_write_tags()  # before the file moves
        rename_action, renamed_to = _do_rename(None)
        return TagResult(path=file.path, matched=matched,
                         external_ids=external_ids, nfo_path=None,
                         action="skipped",
                         note=note or "--no-nfo",
                         rename_action=rename_action, renamed_to=renamed_to,
                         tags_written=tags_written, tags_note=tags_note)

    if dry_run:
        tags_written, tags_note = _do_write_tags()  # before the file moves
        rename_action, renamed_to = _do_rename(nfo_path if nfo_path.exists() else None)
        return TagResult(path=file.path, matched=matched,
                         external_ids=external_ids, nfo_path=nfo_path,
                         action="would-write",
                         note=note or ("matched" if matched else "filename-only"),
                         rename_action=rename_action, renamed_to=renamed_to,
                         tags_written=tags_written, tags_note=tags_note)

    try:
        ext_ids_model = ExternalIds.model_validate(external_ids) if external_ids else None
        xml = nfo_xml(
            title=signals.title,
            year=signals.year,
            media_kind=media_kind,
            external_ids=ext_ids_model,
            artist=signals.artist,
            runtime=signals.runtime,
            season=signals.season,
            episode=signals.episode,
        )
        nfo_path.write_text(xml, encoding="utf-8")
    except Exception as exc:
        LOG.exception("failed to write nfo for %s", file.path)
        tags_written, tags_note = _do_write_tags()
        return TagResult(path=file.path, matched=matched,
                         external_ids=external_ids, nfo_path=None,
                         action="error", note=str(exc),
                         tags_written=tags_written, tags_note=tags_note)

    tags_written, tags_note = _do_write_tags()  # before the file moves
    rename_action, renamed_to = _do_rename(nfo_path)
    final_nfo_path = renamed_to.with_suffix(".nfo") if (
        rename_action == "renamed" and renamed_to is not None) else nfo_path

    return TagResult(path=file.path, matched=matched, external_ids=external_ids,
                     nfo_path=final_nfo_path, action="wrote",
                     note=note or ("matched" if matched else "filename-only"),
                     rename_action=rename_action, renamed_to=renamed_to,
                     tags_written=tags_written, tags_note=tags_note)


def tag_library(root: str, *, media: str = "both", write_nfo: bool = True,
                dry_run: bool = False, min_confidence: Optional[float] = None,
                skip_extras: bool = True,
                rename: bool = False, rename_pattern: Optional[str] = None,
                rename_folder: bool = False,
                incremental: bool = False, force: bool = False,
                stats: Optional[Dict[str, int]] = None,
                rename_journal: Optional[str] = None,
                write_tags: bool = False, backup_tags: bool = False,
                rename_unstable: bool = False) -> List[TagResult]:
    """Scan *root* and tag every discovered media file.

    ``skip_extras`` (default ``True``) excludes Jellyfin/Kodi local-extras
    (trailers, samples, behind-the-scenes, etc) from the scan — see
    :func:`scan`. Pass a ``stats`` dict to have the number of skipped
    extras recorded under its ``"skipped_extras"`` key, for summary
    reporting.

    ``rename`` (default ``False``, opt-in and DESTRUCTIVE — it moves user
    files) additionally renames/organizes each confidently-matched file;
    see :func:`tag_file` for the full safety contract. ``rename_unstable``
    also takes a name that a second run would change.

    ``incremental`` (default ``False``) skips already-tagged files
    without resolving/enriching (no network) — see :func:`tag_file`. A
    ``stats`` dict, if given, has the number of such skips recorded under
    ``"skipped_existing"``. ``force`` (default ``False``) always re-tags,
    overriding ``incremental``.

    Future enhancement (not implemented here): for music files whose
    filename/tags give :func:`tag_file` nothing useful to search on, this
    could fall back to :func:`metadatarr.identify.identify_audio` (Shazam
    fingerprint match via the optional ``xazam`` client) to recover a
    title/artist to resolve against.

    ``write_tags`` (default ``False``, opt-in and DESTRUCTIVE — it modifies
    music files' own tags) additionally embeds resolved metadata into each
    confidently-matched MUSIC file's own tags via mutagen; see
    :func:`tag_file` for the full safety contract (dry-run preview,
    confident-match-only, no clobbering unrelated tags). ``backup_tags``
    (default ``False``) writes a ``<file>.origtags.json`` sidecar with the
    pre-write tags before the first modification of each file.
    """
    journal_path = None
    if rename and not dry_run:
        journal_path = Path(rename_journal) if rename_journal else default_journal_path(root)

    planned_renames: Dict[Path, bool] = {}
    results: List[TagResult] = []
    # listed before the first move: a file moved into a folder that was there
    # already must not be met again
    for file in list(scan(root, media=media, skip_extras=skip_extras, stats=stats)):
        result = tag_file(file, write_nfo=write_nfo, dry_run=dry_run,
                          min_confidence=min_confidence,
                          rename=rename, rename_pattern=rename_pattern,
                          rename_folder=rename_folder,
                          incremental=incremental, force=force,
                          rename_journal=journal_path,
                          write_tags=write_tags, backup_tags=backup_tags,
                          planned_renames=planned_renames,
                          rename_unstable=rename_unstable)
        if incremental and result.note == "already tagged (incremental)" and stats is not None:
            stats["skipped_existing"] = stats.get("skipped_existing", 0) + 1
        results.append(result)
    return results


# ---------------------------------------------------------------------------
# watch (poll a library on an interval, incrementally tagging new files)
# ---------------------------------------------------------------------------

def watch_library(root: str, *, interval: float, media: str = "both",
                  write_nfo: bool = True, min_confidence: Optional[float] = None,
                  skip_extras: bool = True,
                  rename: bool = False, rename_pattern: Optional[str] = None,
                  rename_folder: bool = False,
                  rename_journal: Optional[str] = None,
                  stop_event: Optional[threading.Event] = None,
                  on_cycle: Optional[Any] = None,
                  rename_unstable: bool = False) -> Dict[str, int]:
    """Poll *root* every ``interval`` seconds, tagging only new/untagged files.

    Each cycle runs :func:`tag_library` with ``incremental=True`` (and
    ``dry_run=False``) so already-tagged files are skipped without any
    network access — a cycle over a huge, mostly-already-tagged library is
    cheap, and network cost is spent only on files that landed since the
    last cycle. This makes a "watch folder" self-maintaining library
    practical to run continuously (e.g. under systemd or in a docker
    container), without pulling in a filesystem-event dependency such as
    ``watchdog``/inotify — a plain polling loop reusing ``--incremental``
    is dependency-free and good enough for this use case. (A future
    enhancement could swap the sleep loop for real filesystem-event
    watching via ``watchdog`` if sub-second latency is ever needed.)

    A single cycle's exception is caught, logged, and never propagates —
    one bad cycle (e.g. a transient network error) must not kill the
    daemon. ``stop_event`` (a :class:`threading.Event`), if given, is
    waited on between cycles so the loop can be stopped promptly (e.g. on
    SIGINT) instead of sleeping the full interval; the loop also checks it
    before starting each cycle. ``on_cycle``, if given, is called after
    every cycle with a per-cycle stats dict (``tagged``, ``skipped_existing``,
    ``skipped_extras``, ``errors``).

    Returns accumulated totals across all cycles once the loop stops.
    """
    if stop_event is None:
        stop_event = threading.Event()

    totals: Dict[str, int] = {
        "cycles": 0, "tagged": 0, "skipped_existing": 0,
        "skipped_extras": 0, "errors": 0,
    }

    LOG.info("watch: starting on %s (interval=%ss)", root, interval)
    while not stop_event.is_set():
        cycle_stats: Dict[str, int] = {}
        try:
            results = tag_library(
                root, media=media, write_nfo=write_nfo, dry_run=False,
                min_confidence=min_confidence, skip_extras=skip_extras,
                rename=rename, rename_pattern=rename_pattern,
                rename_folder=rename_folder,
                incremental=True, force=False,
                stats=cycle_stats, rename_journal=rename_journal,
                rename_unstable=rename_unstable,
            )
            tagged = sum(1 for r in results if r.action == "wrote")
            errors = sum(1 for r in results if r.action == "error")
            cycle_stats["tagged"] = tagged
            cycle_stats["errors"] = errors
            totals["cycles"] += 1
            totals["tagged"] += tagged
            totals["errors"] += errors
            totals["skipped_existing"] += cycle_stats.get("skipped_existing", 0)
            totals["skipped_extras"] += cycle_stats.get("skipped_extras", 0)
            LOG.info(
                "watch: cycle %d done — tagged=%d skipped-existing=%d errors=%d",
                totals["cycles"], tagged,
                cycle_stats.get("skipped_existing", 0), errors,
            )
        except Exception:  # noqa: BLE001 - a cycle must never kill the loop
            LOG.exception("watch: cycle failed, will retry next interval")
            cycle_stats.setdefault("errors", 1)
            totals["errors"] += 1

        if on_cycle is not None:
            on_cycle(cycle_stats)

        if stop_event.wait(interval):
            break

    LOG.info("watch: stopped after %d cycle(s)", totals["cycles"])
    return totals


# ---------------------------------------------------------------------------
# Undo (reverse a --rename run from its journal)
# ---------------------------------------------------------------------------

@dataclass
class UndoResult:
    reversed: int = 0
    skipped_exists: int = 0
    skipped_missing: int = 0
    errors: int = 0
    details: List[str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.details is None:
            self.details = []


def _read_journal(journal_path: Path) -> List[Dict[str, Any]]:
    records: List[Dict[str, Any]] = []
    if not journal_path.exists():
        return records
    with journal_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                LOG.warning("rename journal: skipping malformed line in %s", journal_path)
    return records


def _write_journal(journal_path: Path, records: List[Dict[str, Any]]) -> None:
    if not records:
        # Nothing left to undo — remove the journal rather than leave an
        # empty file behind.
        try:
            journal_path.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            LOG.warning("rename journal: failed to remove %s: %s", journal_path, exc)
        return
    try:
        journal_path.parent.mkdir(parents=True, exist_ok=True)
        with journal_path.open("w", encoding="utf-8") as fh:
            for record in records:
                fh.write(json.dumps(record) + "\n")
    except OSError as exc:
        LOG.warning("rename journal: failed to rewrite %s: %s", journal_path, exc)


def undo_renames(root: str, *, journal_path: Optional[str] = None,
                 dry_run: bool = False) -> UndoResult:
    """Reverse the moves recorded in a ``--rename`` run's journal.

    Processes journal records most-recent-first. For each record, moves
    ``new_path`` back to ``old_path`` (and ``new_nfo`` back to ``old_nfo``,
    if the record has one). Never raises.

    Safety rules (never relaxed):

    - Collision-safe: if ``old_path`` already exists, the record is
      skipped (``skipped_exists``) rather than overwriting whatever is
      there now.
    - If ``new_path`` no longer exists (already moved or deleted outside
      metadatarr), the record is skipped (``skipped_missing``).
    - Moves are atomic within a filesystem (:func:`_move_atomic`); a
      cross-filesystem move is reported as an error and the record is left
      in the journal so it can be retried.
    - ``dry_run`` previews the reversal (what would move where) without
      touching anything, and never rewrites the journal.
    - A successfully-undone record is removed from the journal on
      completion so re-running ``--undo-rename`` never double-applies it.
    """
    jpath = Path(journal_path) if journal_path else default_journal_path(root)
    result = UndoResult()
    records = _read_journal(jpath)
    if not records:
        result.details.append(f"no journal records found at {jpath}")
        return result

    remaining: List[Dict[str, Any]] = []
    # Most-recent-first.
    for record in reversed(records):
        old_path = Path(record["old_path"])
        new_path = Path(record["new_path"])
        old_nfo = Path(record["old_nfo"]) if record.get("old_nfo") else None
        new_nfo = Path(record["new_nfo"]) if record.get("new_nfo") else None

        if not new_path.exists():
            result.skipped_missing += 1
            result.details.append(f"skip (missing): {new_path} no longer exists")
            remaining.append(record)
            continue

        if os.path.lexists(old_path):  # a link without a target counts too
            try:
                same = old_path.samefile(new_path)
            except OSError:
                same = False
            if not same:
                result.skipped_exists += 1
                result.details.append(f"skip (exists): {old_path} is occupied")
                remaining.append(record)
                continue

        if new_nfo is not None and old_nfo is not None and new_nfo.exists():
            if os.path.lexists(old_nfo) and not (old_nfo.exists() and old_nfo.samefile(new_nfo)):
                result.details.append(
                    f"kept: {old_nfo} is occupied, {new_nfo} stays where it is")
                new_nfo = None

        tags_from = Path(record["new_tags"]) if record.get("new_tags") else None
        tags_to = Path(record["old_tags"]) if record.get("old_tags") else None
        if tags_from is not None and os.path.lexists(tags_to):
            result.details.append(
                f"kept: {tags_to} is occupied, {tags_from} stays where it is")
            tags_from = None

        if dry_run:
            result.reversed += 1
            result.details.append(f"would move: {new_path} -> {old_path}")
            remaining.append(record)
            continue

        error = _move_atomic(new_path, old_path)
        if error is not None:
            result.errors += 1
            result.details.append(f"error moving {new_path} -> {old_path}: {error}")
            remaining.append(record)
            continue

        if new_nfo is not None and old_nfo is not None and new_nfo.exists():
            nfo_error = _move_atomic(new_nfo, old_nfo)
            if nfo_error is not None:
                LOG.warning("undo: failed to move nfo %s -> %s: %s",
                           new_nfo, old_nfo, nfo_error)
                result.details.append(
                    f"warning: nfo {new_nfo} -> {old_nfo} failed: {nfo_error}")

        if tags_from is not None and tags_from.exists():
            tags_error = _move_atomic(tags_from, tags_to)
            if tags_error is not None:
                result.details.append(
                    f"warning: tag backup {tags_from} -> {tags_to} failed: {tags_error}")

        result.reversed += 1
        result.details.append(f"reversed: {new_path} -> {old_path}")
        # record fully undone -> dropped from the journal.

    if not dry_run:
        # Restore chronological order for whatever's left.
        _write_journal(jpath, list(reversed(remaining)))

    return result
