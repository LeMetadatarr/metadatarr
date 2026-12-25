"""User-defined and package-level cross-platform identity mappings.

Some entities are the same artist / album / label across platforms but there
is no shared authoritative ID — the only way to know is to assert it
explicitly.  This module loads those assertions from two TOML files:

1. **Package-level** — ``metadatarr/data/mappings.toml``, shipped with the
   package and maintained by the community.
2. **User-level** — ``$XDG_CONFIG_HOME/metadatarr/mappings.toml`` (defaulting to
   ``~/.config/metadatarr/mappings.toml``).  Loaded second; user entries that
   share an identifier with a package entry extend it (more IDs are merged
   in); otherwise they add a new entry.

File format — TOML, one section per entity::

    [[artist]]
    name = "Acidkid / Piratech"                        # display only
    soundcloud_artist_url = "https://soundcloud.com/acidkid"
    bandcamp_artist_url   = "https://piratech.bandcamp.com/"

    [[artist]]
    name = "Some Band"
    bandcamp_band_id        = "12345678"
    soundcloud_user_id      = "987654"
    musicbrainz_artist      = "some-mbid-uuid"

``override = true`` in a section makes its values win over the live ones.

Every other key except ``name`` is treated as an identifier.  Keys must match
field names in :class:`~mediavocab.models.ExternalIds` or any
``extra.*`` key a provider emits.

``apply_mappings(role, external_ids)`` enriches an :class:`ExternalIds`
instance with any mapping entries that share at least one identifier with it.
Call this after consolidating provider matches to merge cross-platform IDs
the providers themselves could never link. ``apply_all_mappings(external_ids)``
does it for every role at once.
"""
from __future__ import annotations

import logging
import os
import threading
import tomllib
from importlib import resources
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple
from urllib.parse import urlsplit

from metadatarr.resolve.entities import EntityRole, is_id, is_placeholder
from mediavocab.models import ExternalIds

LOG = logging.getLogger("metadatarr.resolve.mappings")

# ---------------------------------------------------------------------------
# URL normalisation — strip scheme/trailing-slash noise for comparison
# ---------------------------------------------------------------------------

def _norm(value: str) -> str:
    """Normalise an identifier value for index lookup."""
    v = value.strip()
    if "://" in v:
        # For URLs: lowercase host, strip trailing slash from path
        parts = urlsplit(v)
        path = parts.path.rstrip("/")
        v = f"{parts.scheme}://{parts.netloc.lower()}{path}"
    return v


# ---------------------------------------------------------------------------
# Mapping entry
# ---------------------------------------------------------------------------

_SKIP_KEYS = {"name"}
# Keys whose values are platform URLs (used to match against url-type extras)
_URL_KEYS = {
    "bandcamp_artist_url", "bandcamp_track_url", "bandcamp_album_url",
    "soundcloud_artist_url", "soundcloud_track_url",
    "youtube_channel_url", "youtube_video_url",
    "stream_url",
}
# ExternalIds first-class field names (everything except `extra`)
_FIRST_CLASS = {
    f for f in ExternalIds.model_fields if f != "extra"
}


class MappingEntry:
    """One asserted identity cluster: a set of (key, value) identifiers that
    all refer to the same entity.

    ``score`` (range ``0.0``–``1.0``) lets you ship probabilistic mappings —
    e.g. a fuzzy-matched candidate from a future Wikidata-seeding pass — at
    a lower confidence than the hand-curated TOML defaults (``1.0``).
    Consumers can filter on ``score`` before applying.
    """

    __slots__ = ("role", "name", "identifiers", "score", "overrides")

    def __init__(self, role: EntityRole, name: Optional[str],
                 identifiers: Dict[str, str],
                 score: float = 1.0, override: bool = False) -> None:
        self.role = role
        self.name = name
        # Normalise all values at load time so comparisons are cheap.
        self.identifiers: Dict[str, str] = {
            k: _norm(v) for k, v in identifiers.items()
        }
        self.score = max(0.0, min(score, 1.0))
        # the keys whose value wins over a live one
        self.overrides = set(self.identifiers) if override else set()

    def to_external_ids(self, keys: Optional[Set[str]] = None) -> ExternalIds:
        """Convert this entry's identifiers, or those in *keys*, into an
        :class:`ExternalIds`."""
        first_class: dict = {}
        extra: dict = {}
        for k, v in self.identifiers.items():
            if keys is not None and k not in keys:
                continue
            if k in _FIRST_CLASS:
                field = ExternalIds.model_fields[k]
                annotation = field.annotation
                # Coerce to int if the field expects an integer.
                try:
                    if annotation in (Optional[int], int):  # type: ignore[misc]
                        first_class[k] = int(v)
                        continue
                except (TypeError, ValueError):
                    pass
                first_class[k] = v
            else:
                extra[k] = v
        return ExternalIds(**first_class, extra=extra)

    def index_pairs(self) -> List[Tuple[str, str]]:
        return list(self.identifiers.items())

    def __repr__(self) -> str:
        return f"MappingEntry(role={self.role.value!r}, name={self.name!r})"


# ---------------------------------------------------------------------------
# Mapping store
# ---------------------------------------------------------------------------

def _probe(external_ids: ExternalIds) -> Dict[str, str]:
    """Flat ``{key: value}`` dict of the identifiers to look up in the index."""
    probe: Dict[str, str] = {}
    for fname in sorted(_FIRST_CLASS):  # a set: its order changes between starts
        val = getattr(external_ids, fname, None)
        if val is not None and not is_placeholder(val):
            probe[fname] = str(val)
    for key, value in external_ids.extra.items():
        if isinstance(value, str) and is_id(key, value):
            probe.setdefault(key, value)  # the typed field wins
    return probe


def _fill(external_ids: ExternalIds, live: Dict[str, str],
          entry: MappingEntry) -> ExternalIds:
    """``external_ids`` with the identifiers of *entry* that it lacks. A live
    identifier wins unless the mapping overrides it, and a difference is
    logged."""
    for key, value in entry.identifiers.items():
        if key in live and _norm(live[key]) != value:
            LOG.warning("mapping %r has %s=%r, the source has %r: the %s is used",
                        entry.name, key, value, live[key],
                        "mapping" if key in entry.overrides else "source")
    merged = external_ids.merge(entry.to_external_ids())
    if entry.overrides:
        merged = entry.to_external_ids(entry.overrides).merge(merged)
    return merged


class MappingStore:
    """In-memory index of mapping entries."""

    def __init__(self) -> None:
        self._entries: List[MappingEntry] = []
        # (role, key, normalised_value) -> entry
        self._index: Dict[Tuple[EntityRole, str, str], MappingEntry] = {}
        self._kinds: Set[str] = set()  # the keys that the index has

    def add(self, entry: MappingEntry) -> None:
        """Add an entry and index all its identifiers."""
        self._kinds.update(entry.identifiers)
        # Check for overlap with existing entries — if any identifier already
        # points to an entry of the same role, merge rather than duplicate.
        existing: Optional[MappingEntry] = None
        for k, v in entry.index_pairs():
            existing = self._index.get((entry.role, k, v))
            if existing:
                break
        if existing:
            # Merge new identifiers into the existing entry.
            # a plain entry never replaces the value of an override
            existing.identifiers.update(
                (k, v) for k, v in entry.identifiers.items()
                if k not in existing.overrides or k in entry.overrides)
            existing.overrides |= entry.overrides
            if entry.name and not existing.name:
                existing.name = entry.name
            # Re-index new keys — overwrite so merged entry wins for all keys.
            for k, v in entry.index_pairs():
                self._index[(entry.role, k, v)] = existing
        else:
            self._entries.append(entry)
            for k, v in entry.index_pairs():
                self._index[(entry.role, k, v)] = entry

    def lookup(self, role: EntityRole,
               ids: Dict[str, str]) -> Optional[MappingEntry]:
        """Return the first mapping entry that shares any identifier with
        ``ids`` and has the right ``role``.  ``ids`` values are raw strings
        (not yet normalised)."""
        for k, v in ids.items():
            entry = self._index.get((role, k, _norm(v)))
            if entry:
                return entry
        return None

    def _indexed(self, ids: Dict[str, str]) -> Dict[str, str]:
        """The part of *ids* that an entry can match. A caller can send very
        many other keys, and each role would read them all."""
        return {k: v for k, v in ids.items() if k in self._kinds}

    def apply(self, role: EntityRole,
              external_ids: ExternalIds,
              min_score: float = 0.0) -> ExternalIds:
        """Enrich ``external_ids`` with any matching mapping entry.

        If no mapping matches, returns ``external_ids`` unchanged. Mappings
        whose ``score`` is below *min_score* are skipped — useful when
        callers ingest a mix of hand-curated (``score=1.0``) and
        auto-generated (probabilistic) entries.
        """
        live = _probe(external_ids)
        entry = self.lookup(role, live)
        if entry is None or entry.score < min_score:
            return external_ids
        return _fill(external_ids, live, entry)

    def apply_all(self, external_ids: ExternalIds) -> ExternalIds:
        """Enrich ``external_ids`` for every role, in :class:`EntityRole` order.

        Gives the same result as calling :meth:`apply` once per role. An
        identifier that one role's entry adds can match an entry of a later
        role. Reading the identifiers costs more than the index lookups, so
        they are read again only after an entry matched.
        """
        probe = _probe(external_ids)
        known = self._indexed(probe)
        for role in EntityRole:
            entry = self.lookup(role, known)
            if entry is not None:
                external_ids = _fill(external_ids, probe, entry)
                probe = _probe(external_ids)
                known = self._indexed(probe)
        return external_ids

    def apply_overrides(self, external_ids: ExternalIds) -> ExternalIds:
        """``external_ids`` with the values of every overriding entry that
        shares an identifier with it. An entry that changes a value is followed
        by a match on the new values. An entry that corrects a value applies
        first, so a wrong entry that no longer matches adds nothing. Each entry
        applies once, so two entries cannot loop."""
        applied: set = set()
        while True:
            live = _probe(external_ids)
            known = self._indexed(live)
            found = [self._index.get((role, key, _norm(value)))
                     for role in EntityRole for key, value in known.items()]
            # stable: among equals, the order of the roles and the keys
            found.sort(key=lambda e: e is None or not any(
                k in live and _norm(live[k]) != _norm(e.identifiers[k]) for k in e.overrides))
            for entry in found:
                if entry is None or not entry.overrides or entry in applied:
                    continue
                applied.add(entry)
                changed = entry.to_external_ids(entry.overrides).merge(external_ids)
                if changed != external_ids:
                    external_ids = changed
                    break
            else:
                return external_ids

    def __len__(self) -> int:
        return len(self._entries)


# ---------------------------------------------------------------------------
# TOML parsing
# ---------------------------------------------------------------------------

_ROLE_MAP: Dict[str, EntityRole] = {
    k.value: k for k in EntityRole
}


def _parse_toml(data: dict, source: object = "mappings") -> List[MappingEntry]:
    entries: List[MappingEntry] = []
    for section in data:
        if section not in _ROLE_MAP:
            LOG.warning("%s: unknown section %r is ignored", source, section)
    for kind_key, role in _ROLE_MAP.items():
        for raw in data.get(kind_key, []):
            if not isinstance(raw, dict):
                continue
            name = raw.get("name")
            # only a boolean is the flag: any other value is an identifier
            override = raw.get("override")
            flag = isinstance(override, bool)
            ids = {k: str(v) for k, v in raw.items()
                   if k not in _SKIP_KEYS and v and not (flag and k == "override")}
            if ids:
                entries.append(MappingEntry(role=role, name=name, identifiers=ids,
                                            override=override is True))
    return entries


def _load_file(path: Path) -> List[MappingEntry]:
    if not path.exists():
        return []
    try:
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
        return _parse_toml(data, path)
    except Exception as exc:
        LOG.warning("ignoring malformed mappings file %s: %s", path, exc)
        return []


# ---------------------------------------------------------------------------
# Global store — lazily populated on first access
# ---------------------------------------------------------------------------

_STORE: Optional[MappingStore] = None
_STORE_LOCK = threading.Lock()


def _package_mappings_path() -> Optional[Path]:
    """Return the package mappings.toml path for the source-tree case.

    WARNING: for installed wheels the returned path is only valid inside an
    ``importlib.resources.as_file()`` context.  Prefer ``_load_package_entries``
    for production use.
    """
    try:
        ref = resources.files("metadatarr.data").joinpath("mappings.toml")
        with resources.as_file(ref) as p:
            # In the source tree, p is the real on-disk file and remains valid
            # after the context exits.  For installed wheels this may be a
            # temporary extraction; we return it here for test/inspection use.
            return Path(p)
    except Exception:
        return None


def _load_package_entries() -> List[MappingEntry]:
    """Load entries from the package-bundled mappings.toml inside its resource context."""
    try:
        ref = resources.files("metadatarr.data").joinpath("mappings.toml")
        with resources.as_file(ref) as p:
            return _load_file(Path(p))
    except Exception:
        return []


def _user_mappings_path() -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(xdg) / "metadatarr" / "mappings.toml"


def _build_store() -> MappingStore:
    store = MappingStore()
    for e in _load_package_entries():
        store.add(e)
    for e in _load_file(_user_mappings_path()):
        store.add(e)
    return store


def get_store() -> MappingStore:
    """Return the global :class:`MappingStore`, building it on first call."""
    global _STORE
    if _STORE is None:
        with _STORE_LOCK:
            if _STORE is None:
                _STORE = _build_store()
    return _STORE


def reload() -> MappingStore:
    """Force a reload of both mapping files and return the new store."""
    global _STORE
    with _STORE_LOCK:
        _STORE = _build_store()
    return _STORE


# ---------------------------------------------------------------------------
# Convenience wrapper
# ---------------------------------------------------------------------------

def apply_mappings(role: EntityRole, external_ids: ExternalIds) -> ExternalIds:
    """Enrich ``external_ids`` from the global mapping store.

    Shorthand for ``get_store().apply(role, external_ids)``.
    """
    return get_store().apply(role, external_ids)


def apply_all_mappings(external_ids: ExternalIds) -> ExternalIds:
    """Enrich ``external_ids`` from the global mapping store for every role.

    Shorthand for ``get_store().apply_all(external_ids)``.
    """
    return get_store().apply_all(external_ids)


def add_mapping(role: EntityRole, identifiers: Dict[str, str],
                name: Optional[str] = None,
                score: float = 1.0,
                override: bool = False) -> MappingEntry:
    """Register a cross-platform identity assertion at runtime.

    ``identifiers`` is a ``{key: value}`` dict using the same key names as
    :class:`~mediavocab.models.ExternalIds` fields or any
    ``extra.*`` key a provider emits. With ``override=True`` these values win
    over the live ones::

        add_mapping(
            EntityRole.ARTIST,
            {
                "soundcloud_artist_url": "https://soundcloud.com/acidkid",
                "bandcamp_artist_url": "https://piratech.bandcamp.com/",
            },
            name="Acidkid / Piratech",
        )

    The entry is merged into the global store immediately and persists for the
    lifetime of the process.  It is NOT written back to any TOML file.  Call
    :func:`reload` to discard runtime additions and revert to file state.
    """
    entry = MappingEntry(role=role, name=name, identifiers=identifiers,
                         score=score, override=override)
    get_store().add(entry)
    return entry
