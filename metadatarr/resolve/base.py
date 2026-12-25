"""Provider abstraction + tiny registry.

A provider is anything that, given a :class:`Signals` bag, returns a
:class:`ProviderMatch` with whatever cross-references it could resolve. The
registry is process-global; built-in providers self-register on import.

Typical usage::

    import metadatarr.resolve.providers          # triggers self-registration
    from metadatarr.resolve.base import resolve
    from mediavocab.models.signals import Signals
from mediavocab import MediaType

    result = resolve(Signals(title="Inception", medium=MediaType.MOVIE))
    print(result.external_ids.tmdb_movie)
"""
from __future__ import annotations

import contextvars
import time
import warnings
from abc import ABC, abstractmethod
from typing import Any, Callable, ClassVar, Dict, FrozenSet, List, Optional, Set, Tuple

from pydantic import BaseModel, ConfigDict, Field, model_serializer

from metadatarr.resolve._errors import LOG, ProviderError, log_unavailable, trap
from metadatarr.resolve.entities import (
    EntityRole,
    ProviderEntity,
    _normalize_name,
    allocate_entity_id,
    is_id,
    is_placeholder,
)
from mediavocab.models import ExternalIds
from metadatarr.resolve.mappings import apply_all_mappings, get_store
from mediavocab import MediaType, PlaybackType
from mediavocab.models.signals import Signals, SignalConflict, compare_signals as compare, merge_signals as merged


class ProviderMatch(BaseModel):
    """One provider's response: what they say the work is."""

    model_config = ConfigDict(extra="forbid")

    provider: str
    confidence: float = Field(ge=0.0, le=1.0)
    signals: Signals = Field(default_factory=Signals)
    external_ids: ExternalIds = Field(default_factory=ExternalIds)
    relations: Dict[EntityRole, List[ProviderEntity]] = Field(default_factory=dict)
    variants: List[ProviderEntity] = Field(default_factory=list)
    origin: Optional[Dict[str, Any]] = None
    """Where the match came from, set only while the offline layer is enabled:
    ``{"source": "live"}``, or ``{"source": "offline", "dataset", "revision",
    "built_at"}`` for a row read from a local SQLite file. Absent otherwise."""

    @model_serializer(mode="wrap")
    def _omit_absent_origin(self, handler):
        data = handler(self)
        if data.get("origin") is None:
            data.pop("origin", None)
        return data


class SearchCandidate(BaseModel):
    """One provider's answer to a search for something of a named kind.

    ``kind`` is the kind the caller asked for (``scene``, ``performer``,
    ``studio``, ...) and ``title`` the item's title or the entity's name.
    ``ids`` maps the provider's id schemes to values. ``poster``,
    ``overview`` and ``aliases`` are filled when the provider knows them;
    ``year`` stays ``None`` for entities that have none, such as people.
    ``attributes`` is what the provider states about the entity, as on
    :class:`ProviderEntity`.
    """

    model_config = ConfigDict(extra="forbid")

    provider: str
    confidence: float = Field(ge=0.0, le=1.0)
    kind: str
    title: str
    year: Optional[int] = None
    ids: Dict[str, str] = Field(default_factory=dict)
    poster: Optional[str] = None
    overview: Optional[str] = None
    aliases: List[str] = Field(default_factory=list)
    medium: Optional[str] = None
    attributes: Dict[str, str] = Field(default_factory=dict)

    @classmethod
    def from_match(cls, match: "ProviderMatch", kind: str) -> "SearchCandidate":
        """The search-candidate view of a title match: its ids flattened
        (``extra`` keys alongside the typed fields), its medium as a string."""
        return cls(
            provider=match.provider,
            confidence=match.confidence,
            kind=kind,
            title=match.signals.title or "",
            year=match.signals.year,
            ids=flat_ids(match.external_ids),
            medium=getattr(match.signals.medium, "value", match.signals.medium),
        )


class KindedProviderMatch(ProviderMatch, SearchCandidate):
    """A title match answered for a media ``kind``: the full
    :class:`ProviderMatch` plus the :class:`SearchCandidate` fields."""


def flat_ids(external_ids: ExternalIds) -> Dict[str, str]:
    """``{scheme: value}`` from an :class:`ExternalIds`: every set scalar
    field plus each scalar ``extra`` entry that fits its field, values as
    strings."""
    out: Dict[str, str] = {}
    dumped: Dict[str, Any] = external_ids.model_dump(exclude_none=True)
    extra = dumped.pop("extra", None) or {}
    for key, value in {**extra, **dumped}.items():  # the typed field wins
        if isinstance(value, (str, int, float)) and not isinstance(value, bool) and str(value).strip():
            if key in dumped or key not in ExternalIds.model_fields or is_id(key, value):
                out[key] = str(value)
    return out


class ResolutionConflict(BaseModel):
    """One match disagreed on these fields: its signals, so that it was
    dropped, or its external IDs, so that their values were not used."""

    model_config = ConfigDict(extra="forbid")

    provider: str
    """Name of the provider whose match or ID was not used."""
    against: str
    """``"local"`` if the disagreement was with the input signals. For signals,
    otherwise the provider that anchored the result; for an external ID, the
    provider that gave the value that stays, or ``"mappings"`` if a mapping
    override gave it."""
    fields: List[SignalConflict] = Field(default_factory=list)
    """The entries of :func:`signals.compare`, or one ``external_ids[<kind>]``
    entry for each differing ID."""


class ResolveResult(BaseModel):
    """Structured output from :func:`consolidate` and :func:`resolve`."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    signals: Optional[Signals]
    """Signals merged from all accepted matches, or ``None`` when two accepted
    matches irreconcilably conflict with each other."""
    external_ids: ExternalIds = Field(default_factory=ExternalIds)
    """ExternalIds merged from all accepted matches, enriched by mappings."""
    accepted: List[ProviderMatch] = Field(default_factory=list)
    """The subset of input matches that were accepted (did not conflict)."""
    dropped: List[ProviderMatch] = Field(default_factory=list)
    """Matches dropped because they conflicted with local signals."""
    conflicts: List[ResolutionConflict] = Field(default_factory=list)
    """Which provider clashed, with what, on which fields: each dropped match,
    and each provider whose external ID was not used."""
    relations: Dict[EntityRole, List[ProviderEntity]] = Field(default_factory=dict)
    """Contribution entities collected from accepted matches."""
    variants: List[ProviderEntity] = Field(default_factory=list)
    """Release-variant entities collected when ``signals.include_variants=True``."""
    provider_errors: List[ProviderError] = Field(default_factory=list)
    """Failures swallowed during fan-out, one entry per provider that raised.

    Empty when every provider either matched or returned nothing cleanly. A
    non-empty list means a provider raised — often a sign of upstream schema
    drift — while the run continued with the remaining providers. Inspect it to
    tell "no match" apart from "the lookup broke"."""


class MetadataProvider(ABC):
    """Look a work up against an external authoritative DB.

    Routing is **three-axis** (mediavocab spec axiom 13). Each axis is
    an independent ``ClassVar[Set[X]]`` declaration; a provider
    matches when *all three* gates pass:

        (no ``media``    declared OR signals.medium   in self.media)
        AND
        (no ``modality`` declared OR signals.playback_type in self.playback_type)
        AND
        (no ``genre_filter`` declared OR self.genre_filter ∩ signals.content_genres)

    - ``media``: which ``MediaType`` values the provider serves.
    - ``modality``: which ``PlaybackType`` values (AUDIO / VIDEO /
      INTERACTIVE / TEXT / UNKNOWN). Lets a caller route a
      ``MediaType.GENERIC`` query to audio-only providers via
      ``Signals(playback_type=AUDIO)``.
    - ``genre_filter``: genre tags from ``mediavocab.taxonomy.genre``.
      Anime / manga gating uses this rather than a fake
      ``MediaType.ANIME`` (axiom 2).
    """

    name: ClassVar[str] = ""
    media: ClassVar[Set[MediaType]] = set()
    playback_type: ClassVar[Set[PlaybackType]] = set()
    genre_filter: ClassVar[Set[str]] = set()
    #: Kinds this provider answers a search by name for, beyond the title
    #: fan-out every routed provider takes part in (``performer``,
    #: ``studio``, ``scene``, ...). A candidates request for a kind outside
    #: the media kinds reaches only the providers that list it here.
    search_kinds: ClassVar[FrozenSet[str]] = frozenset()
    #: Evidence from user uploads, not from a catalogue. :func:`consolidate`
    #: uses these matches only when it accepts no catalogue match, so they
    #: never veto or change one.
    weak_evidence: ClassVar[bool] = False
    #: Seconds a fan-out round waits for this provider, when shorter than the
    #: round's deadline. ``None`` leaves the round's deadline alone.
    timeout: ClassVar[Optional[float]] = None

    def is_available(self) -> bool:
        """Return True if the provider has all the configuration it needs.

        Providers without optional dependencies or required configuration are
        available by default.
        """
        return True

    @abstractmethod
    def lookup(self, signals: Signals) -> Optional[ProviderMatch]:
        """Return the single best match for ``signals``, or ``None``."""

    def matches(self, signals: Signals) -> bool:
        """Default three-axis routing test — used by ``resolve`` to gate dispatch."""
        if self.media and signals.medium and signals.medium not in self.media:
            return False
        if self.playback_type and signals.playback_type and signals.playback_type not in self.playback_type:
            return False
        if self.genre_filter:
            tags = set(signals.content_genres or [])
            if not (tags & self.genre_filter):
                return False
        return True

    def lookup_candidates(self, signals: Signals) -> List[ProviderMatch]:
        """Return up to N plausible matches, highest confidence first.

        Default implementation just wraps :meth:`lookup`. Override when the
        upstream API can cheaply rank multiple candidates and you want
        :func:`consolidate` to pick across providers (e.g. namesake bands,
        ambiguous person searches).

        The resolver caches the answer, empty ones included. Let an upstream
        failure raise, or pass it to
        :func:`~metadatarr.transport.report_failure` where it is caught: the
        resolver records it and asks again later.
        """
        try:
            match = self.lookup(signals)
        except Exception as exc:
            exc._metadatarr_stage = "lookup"  # read by trap()
            raise
        return [match] if match is not None else []

    def search(self, kind: str, signals: Signals) -> List[SearchCandidate]:
        """Candidates of ``kind`` whose name or title is ``signals.title``,
        highest confidence first.

        Called only for kinds in :attr:`search_kinds`. The default answers
        with :meth:`lookup_candidates` seen as search candidates, which suits
        a provider whose title search already returns that kind. Override it
        for kinds a title lookup does not cover, such as people.
        """
        return [SearchCandidate.from_match(m, kind) for m in self.lookup_candidates(signals)]

    def list_variants(self, external_ids: ExternalIds,
                      signals: Optional[Signals] = None) -> List[ProviderEntity]:
        """Return RELEASE entities known for the given IDs.

        Called by :func:`resolve` when ``signals.include_variants=True``.
        Default returns ``[]``. Override in variant-aware providers.
        """
        return []

    def enrich(self, external_ids: ExternalIds) -> Optional[ExternalIds]:
        """Given some IDs, return additional cross-references this provider
        knows how to derive without a free-text search.

        Default returns ``None`` — the provider has nothing to add. Override
        when the upstream API exposes ID-keyed lookup endpoints
        (``get_artist_by_mbid``, ``lookup_by_thetvdb``, ``get_edition_by_isbn``,
        Wikidata's claim map, etc.). The returned :class:`ExternalIds` is the
        *enrichment*, not a merge — :func:`enrich` does the merge so input
        fields stay authoritative (first-writer-wins).
        """
        return None


class ScraperBackedProvider(MetadataProvider):
    """Base for providers wrapping an optional third-party client.

    Subclasses set `client_factory` and implement `_lookup(signals)`;
    the base owns availability guarding, the import trap and the medium check.
    """

    client_factory: ClassVar[Optional[Callable[[], Any]]] = None

    def __init__(self) -> None:
        self._client = None
        self._available = False
        if self.client_factory is None:
            return
        try:
            self._client = type(self).client_factory()
            self._available = True
        except ImportError as exc:
            log_unavailable(self.name, exc)
        except Exception as exc:
            LOG.warning("%s client init failed: %s", self.name, exc)

    def is_available(self) -> bool:
        return self._available

    def lookup(self, signals: Signals) -> Optional[ProviderMatch]:
        if not self._available:
            return None
        # Consumers call lookup() directly, without the matches() routing.
        if self.media and signals.medium and signals.medium not in self.media:
            return None
        return self._lookup(signals)

    @abstractmethod
    def _lookup(self, signals: Signals) -> Optional[ProviderMatch]:
        """Query the client; called only when available and the medium fits."""


_REGISTRY: Dict[str, MetadataProvider] = {}
_AVAILABILITY_FAILED: set = set()


def register(provider: MetadataProvider) -> MetadataProvider:
    """Register a provider instance under its ``name``."""
    if not provider.name:
        raise ValueError("provider must declare a `name` class attribute")
    _REGISTRY[provider.name] = provider
    return provider


def all_providers() -> Dict[str, MetadataProvider]:
    """Return a copy of the current registry."""
    return dict(_REGISTRY)


def _is_available(provider: MetadataProvider) -> bool:
    """``provider.is_available()``, with a raising provider treated as unavailable."""
    try:
        return bool(provider.is_available())
    except Exception as exc:
        if provider.name not in _AVAILABILITY_FAILED:
            _AVAILABILITY_FAILED.add(provider.name)
            LOG.error("provider %r is_available() raised %s: %s; treating it as unavailable",
                      provider.name, type(exc).__name__, exc)
        return False


def active_providers(medium: Optional[MediaType] = None,
                     signals: Optional[Signals] = None) -> List[MetadataProvider]:
    """Return providers whose ``is_available()`` is True.

    If ``medium`` is given, only providers whose ``media`` set includes that
    medium are returned. If ``signals`` is given, only providers whose
    three-axis routing :meth:`MetadataProvider.matches` it are returned.
    """
    out = [p for p in list(_REGISTRY.values()) if _is_available(p)]
    if medium is not None:
        out = [p for p in out if not p.media or medium in p.media]
    return _routed(out, signals)


def _routed(providers: List[MetadataProvider],
            signals: Optional[Signals]) -> List[MetadataProvider]:
    """Keep the providers whose declared routing axes match ``signals``."""
    if signals is None:
        return providers
    return [p for p in providers if _matches(p, signals)]


_MATCH_FAILED: Set[str] = set()


def _matches(provider: MetadataProvider, signals: Signals) -> bool:
    """``provider.matches(signals)``; a provider whose check raises does not match.

    The failure is logged once per provider, so a broken ``matches()`` cannot
    fail the fan-out or flood the log.
    """
    try:
        return provider.matches(signals)
    except Exception as exc:
        if provider.name not in _MATCH_FAILED:
            _MATCH_FAILED.add(provider.name)
            LOG.warning("provider %s: matches() raised, treating as not matching: %s",
                        provider.name, exc)
        return False


# ---------------------------------------------------------------------------
# Match consolidation
# ---------------------------------------------------------------------------

def _aggregate_relations(
    accepted: List[ProviderMatch],
) -> Dict[EntityRole, List[ProviderEntity]]:
    """Collect relation entities from accepted matches, deduped per role.

    Two providers that point at the same entity (same canonical external id, or
    same name when no id is known) collapse into one :class:`ProviderEntity`
    with their ``external_ids`` and aliases merged.
    """
    # The matches are cached objects, so merge into copies of their entities.
    out: Dict[EntityRole, List[ProviderEntity]] = {}
    for match in accepted:
        for role, entities in match.relations.items():
            bucket = out.setdefault(role, [])
            index: Dict[str, ProviderEntity] = {
                allocate_entity_id(role, name=e.name, external_ids=e.external_ids): e
                for e in bucket
            }
            for ent in entities:
                eid = allocate_entity_id(
                    role, name=ent.name, external_ids=ent.external_ids
                )
                existing = index.get(eid)
                if existing is None:
                    existing = index[eid] = ent.model_copy(deep=True, update={"aliases": []})
                    bucket.append(existing)
                else:
                    existing.external_ids = existing.external_ids.merge(ent.external_ids)
                    existing.attributes = {**ent.attributes, **existing.attributes}
                for alias in (ent.name, *ent.aliases):
                    existing.merge_alias(alias)
    return out


# ``extra`` keys that providers give for the kind of a typed field
_ID_ALIASES = {"tvdb_id": "tvdb", "tvmaze_id": "tvmaze"}
# kinds in which case means nothing; other IDs can be base62 or base64
_CASELESS_IDS = ("imdb", "musicbrainz", "isbn", "derived_from_imdb", "wikidata", "olid", "audible_asin")


def _ids_by_kind(external_ids: ExternalIds) -> Dict[str, str]:
    """The IDs by kind: the typed fields, and the ``extra`` entries named as IDs.
    A placeholder is no ID, so it does not hide the alias of its field."""
    ids = {_ID_ALIASES.get(k, k): v for k, v in external_ids.extra.items()
           if k.endswith(("_id", "_uri")) and is_id(k, v)}
    typed = external_ids.model_dump(exclude_none=True, exclude={"extra"})
    ids.update((k, v) for k, v in typed.items() if not is_placeholder(v))
    return {k: str(v) for k, v in ids.items()}


def _held(external_ids: ExternalIds, kind: str) -> Optional[str]:
    """The value of *kind* as *external_ids* holds it: the typed field, else
    its ``extra`` keys. A placeholder only when there is nothing else."""
    typed = external_ids.model_dump(exclude_none=True, exclude={"extra"})
    keys = (kind, *(alias for alias, name in _ID_ALIASES.items() if name == kind))
    values = [str(typed[kind])] if kind in typed else []
    values += [str(external_ids.extra[k]) for k in keys if k in external_ids.extra]
    return next((v for v in values if not is_placeholder(v)), values[0] if values else None)


def _same(kind: str, value: str) -> str:
    """The form of an ID in which two values are compared."""
    value = value.strip()
    return value.casefold() if kind.startswith(_CASELESS_IDS) else value


def _id_conflicts(accepted: List[ProviderMatch], mapped: List[ExternalIds],
                  result: ExternalIds) -> List[ResolutionConflict]:
    """Entries for each provider whose ID is not the one in *result*. When
    that one is a placeholder or no match holds it, only for a kind of which
    the providers give at least two IDs."""
    # a later candidate of one provider is another item, not a second opinion
    judged: Dict[str, Dict[str, str]] = {}
    for match, ids in zip(accepted, mapped):
        for kind, value in _ids_by_kind(ids).items():
            judged.setdefault(match.provider, {}).setdefault(kind, value)
    given: Dict[str, Set[str]] = {}
    for ids in judged.values():
        for kind, value in ids.items():
            given.setdefault(kind, set()).add(_same(kind, value))

    conflicts: List[ResolutionConflict] = []
    for provider, ids in judged.items():
        differs: Dict[str, List[SignalConflict]] = {}
        for kind, value in ids.items():
            held = _held(result, kind)
            if _same(kind, value) == _same(kind, held):
                continue
            holders = [match.provider for match, other in zip(accepted, mapped)
                       if (theirs := _held(other, kind)) is not None
                       and _same(kind, theirs) == _same(kind, held)]
            if (is_placeholder(held) or not holders) and len(given[kind]) < 2:
                continue
            source = next((name for name in holders if name != provider),
                          None if holders else "mappings")
            if source is not None:  # else only a later candidate of this provider
                differs.setdefault(source, []).append(
                    SignalConflict(signal=f"external_ids[{kind}]", ours=held, theirs=value))
        conflicts.extend(ResolutionConflict(provider=provider, against=source, fields=fields)
                         for source, fields in differs.items())
    return conflicts


def consolidate(matches: List[ProviderMatch], local: Signals) -> ResolveResult:
    """Merge provider matches against a local signals bag.

    Matches are consumed highest-confidence-first so a strong provider
    anchors the consensus before weaker ones get a vote. Matches that
    contradict *local* are dropped outright; matches that contradict the
    running consolidation are dropped and surface as ``signals=None`` in
    the result (``external_ids`` and ``accepted`` still reflect what was
    collected up to that point).

    Matches of a :attr:`MetadataProvider.weak_evidence` provider are left out
    of the result altogether when a catalogue match is accepted.
    """
    consolidated = local
    external = ExternalIds()
    accepted: List[ProviderMatch] = []
    dropped: List[ProviderMatch] = []
    conflicts: List[ResolutionConflict] = []
    conflict_found = False
    anchor_provider: Optional[str] = None
    mapped: List[ExternalIds] = []  # of each accepted match

    # Stable sort by confidence descending — when two matches tie we keep
    # the original input order so callers retain a predictable result.
    weak = {name for name, p in _REGISTRY.items() if p.weak_evidence}
    ordered = sorted(matches, key=lambda m: (m.provider in weak, -m.confidence))

    for m in ordered:
        if m.provider in weak and anchor_provider not in (None, *weak):
            break
        local_clash = compare(local, m.signals)
        if local_clash:
            dropped.append(m)
            conflicts.append(ResolutionConflict(
                provider=m.provider, against="local", fields=local_clash,
            ))
            continue
        running_clash = compare(consolidated, m.signals)
        if running_clash:
            conflict_found = True
            dropped.append(m)
            conflicts.append(ResolutionConflict(
                provider=m.provider,
                against=anchor_provider or "consolidated",
                fields=running_clash,
            ))
            continue
        consolidated = merged(consolidated, m.signals)
        mapped.append(apply_all_mappings(m.external_ids))
        external = external.merge(mapped[-1])
        accepted.append(m)
        if anchor_provider is None:
            anchor_provider = m.provider

    # an override also wins over an identifier that an earlier match brought
    external = get_store().apply_overrides(external)
    conflicts.extend(_id_conflicts(accepted, mapped, external))

    return ResolveResult(
        signals=None if conflict_found else consolidated,
        external_ids=external,
        accepted=accepted,
        dropped=dropped,
        conflicts=conflicts,
        relations=_aggregate_relations(accepted),
    )


# ---------------------------------------------------------------------------
# High-level entry point
# ---------------------------------------------------------------------------

def _gather_candidates(provider: "MetadataProvider",
                       signals: Signals,
                       sink: Optional[List[ProviderError]] = None,
                       ) -> List[ProviderMatch]:
    """Internal: pull this provider's candidates through the uniform cache.

    The offline layer gets the first chance to answer. A live provider that
    raises is trapped: the failure is logged, recorded in ``sink``, and this
    returns ``[]``.
    """
    from metadatarr.offline import layer
    from metadatarr.resolve._cache import cached_candidates

    with trap(provider.name, "offline", sink):
        served = layer.front_candidates(provider.name, signals)
        if served is not None:
            return served
    with trap(provider.name, "candidates", sink):
        return layer.stamp_live(cached_candidates(provider, signals))
    return []


# Wall-clock budget for a single fan-out round (candidates/variants/enrich).
# A provider that black-holes on connect never raises, so `trap()` never sees
# it; without a deadline here `pool.map` (or `fut.result()`) waits forever and
# the sync FastAPI handlers calling into this hang on uvicorn's threadpool,
# eventually taking the whole process (incl. /healthz) down with them. This
# bounds the *whole round*, not any single provider's request timeout.
DEFAULT_FANOUT_DEADLINE: float = 20.0


def _run_pool(providers: List["MetadataProvider"],
              fn,
              max_workers: int,
              *,
              deadline: Optional[float] = DEFAULT_FANOUT_DEADLINE,
              sink: Optional[List[ProviderError]] = None,
              stage: str = "lookup",
              enough=None) -> list:
    """Bounded ThreadPoolExecutor wrapper with a wall-clock *deadline*.

    Behaves like ``pool.map`` when *deadline* is ``None`` (waits for every
    provider). When *deadline* is set, providers that haven't produced a
    result within the budget are dropped from the returned list; if *sink* is
    given, each dropped provider gets a :class:`ProviderError` (``stage`` /
    ``"TimeoutError"``) appended so it surfaces in ``ResolveResult.provider_errors``
    instead of the caller hanging indefinitely.

    *enough* takes the results that are in. When it is true and only
    :attr:`MetadataProvider.weak_evidence` providers are still running, they
    are not waited for and not listed in *sink*; a queued one is cancelled.

    The underlying threads for timed-out providers are not force-killed
    (Python threads can't be); the pool is shut down without waiting for them
    so this call returns promptly, at the cost of leaking those threads until
    their blocking call eventually returns or the process exits.
    """
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

    if not providers:
        return []
    workers = max(1, min(max_workers, len(providers)))
    pool = ThreadPoolExecutor(max_workers=workers)
    # dict preserves insertion order (py3.7+), so iterating `futures.items()`
    # below walks the futures in the same order as `providers` was given.
    # Each worker runs in a copy of the caller's context, so request-scoped
    # context variables (e.g. ``transport.bypass_cache``) reach the providers.
    futures = {pool.submit(contextvars.copy_context().run, fn, p): p for p in providers}
    results: list = []
    start = time.monotonic()
    limits = {fut: min((t for t in (deadline, p.timeout) if t is not None), default=None)
              for fut, p in futures.items()}
    try:
        def settled() -> bool:
            return enough is not None and enough(
                [f.result() for f in futures if f in done and not f.exception()])

        done, pending, skipped = set(), set(futures), set()
        while pending:  # all providers run at once, from `start`
            if all(futures[f].weak_evidence for f in pending) and settled():
                skipped = pending  # a timeout that already happened stays listed
                break
            ends = [start + limits[f] for f in pending if limits[f] is not None]
            left = max(0, min(ends) - time.monotonic()) if ends else None
            finished = wait(pending, timeout=left, return_when=FIRST_COMPLETED).done
            done |= finished
            now = time.monotonic()
            pending = {f for f in pending - finished
                       if limits[f] is None or now < start + limits[f]}
        # Iterate in *provider input order*, not `done`'s set-iteration
        # order — `wait()` returns unordered sets, and consolidate()/
        # candidates() do a stable sort on confidence, so equal-confidence
        # matches tie-break on this function's output order. Set iteration
        # order isn't guaranteed stable run-to-run, which would make that
        # tie-break (and therefore which match gets accepted vs. dropped in
        # conflict resolution) nondeterministic.
        for fut, provider in futures.items():
            if fut in done:
                try:
                    results.append(fut.result())
                except Exception as exc:  # pragma: no cover - defensive
                    # fn implementations trap their own exceptions; this is a
                    # last-resort net so one bad future never sinks the batch.
                    LOG.warning("provider %s failed during %s: %s",
                                provider.name, stage, exc)
                    if sink is not None:
                        sink.append(ProviderError(
                            provider=provider.name, stage=stage,
                            error_type=exc.__class__.__name__,
                            message=str(exc)[:500],
                        ))
            elif fut in skipped:
                LOG.info("provider %s not waited for: a catalogue answer is accepted",
                         provider.name)
            else:
                LOG.warning("provider %s exceeded %ss fan-out deadline during %s",
                            provider.name, limits[fut], stage)
                if sink is not None:
                    sink.append(ProviderError(
                        provider=provider.name, stage=stage,
                        error_type="TimeoutError",
                        message=f"provider exceeded {limits[fut]}s fan-out deadline",
                    ))
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return results


def candidates(signals: Signals, *, max_workers: int = 8,
               sink: Optional[List[ProviderError]] = None,
               deadline: Optional[float] = DEFAULT_FANOUT_DEADLINE,
               skip_weak: bool = False,
               ) -> List[ProviderMatch]:
    """Fan out to every active provider, return the ranked candidate union.

    The raw, *un-consolidated* counterpart to :func:`resolve`. Use this when
    you want to see every provider's vote individually — a disambiguation UI,
    a "did you mean…" list, or your own custom merge policy. Use
    :func:`resolve` instead when you just want the single merged record.

    With ``skip_weak=True`` a weak provider is not waited for when a catalogue
    match is accepted, as in :func:`resolve`.

    Same fan-out plumbing as :func:`resolve` (concurrent, cached, filtered
    by each provider's routing axes via :meth:`MetadataProvider.matches`) but emits the raw candidate list instead of
    consolidating into one record. Sorted by ``ProviderMatch.confidence``
    descending, ties broken by provider iteration order.

    .. code-block:: python

        # equivalent to resolve():
        consolidate(candidates(signals), signals)

        # top-N for a UI list:
        candidates(signals)[:5]
    """
    from metadatarr.offline import layer

    def accepted(batches) -> bool:
        found = [m for batch in batches for m in batch
                 if not (m.provider in _REGISTRY and _REGISTRY[m.provider].weak_evidence)]
        return bool(consolidate(found, signals).accepted)

    providers = _routed(active_providers(medium=signals.medium), signals)
    matches: List[ProviderMatch] = []
    for batch in _run_pool(providers,
                           lambda p: _gather_candidates(p, signals, sink),
                           max_workers,
                           deadline=deadline, sink=sink, stage="candidates",
                           **({"enough": accepted} if skip_weak else {})):
        matches.extend(batch)
    with trap("ledata", "offline", sink):
        matches.extend(layer.extra_candidates(signals))
    matches.sort(key=lambda m: m.confidence, reverse=True)
    return matches


def _gather_kind(provider: "MetadataProvider", kind: str, signals: Signals,
                 sink: Optional[List[ProviderError]] = None) -> List[SearchCandidate]:
    """Internal: one provider's search candidates of ``kind``. The default
    :meth:`MetadataProvider.search` goes through the cached title path; an
    override is called directly. A raising provider is trapped like in
    :func:`_gather_candidates`."""
    if type(provider).search is MetadataProvider.search:
        rows = [SearchCandidate.from_match(m, kind) for m in _gather_candidates(provider, signals, sink)]
    else:
        rows = []
        with trap(provider.name, "search", sink):
            rows = provider.search(kind, signals) or []
    return [r for r in rows if r.kind == kind]


def kind_candidates(kind: str, signals: Signals, *, max_workers: int = 8,
                    sink: Optional[List[ProviderError]] = None,
                    deadline: Optional[float] = DEFAULT_FANOUT_DEADLINE,
                    ) -> List[SearchCandidate]:
    """Fan a search for ``kind`` out to the providers that declare it.

    Only available providers listing ``kind`` in
    :attr:`MetadataProvider.search_kinds` are asked, and each still passes
    its three-axis routing against ``signals`` (a provider gated on a
    content genre answers only when the caller sent that genre). The union
    comes back sorted by confidence, ties in provider order, like
    :func:`candidates`.
    """
    providers = [p for p in _routed(active_providers(medium=signals.medium), signals)
                 if kind in p.search_kinds]
    rows: List[SearchCandidate] = []
    for batch in _run_pool(providers,
                           lambda p: _gather_kind(p, kind, signals, sink),
                           max_workers,
                           deadline=deadline, sink=sink, stage="search"):
        rows.extend(batch)
    rows.sort(key=lambda r: r.confidence, reverse=True)
    return rows


def search(signals: Signals, *, max_workers: int = 8) -> List[ProviderMatch]:
    """Deprecated alias for :func:`candidates`.

    Kept for backward compatibility; new code should call
    :func:`candidates`, which names the return value (ranked candidate
    matches) more clearly. Behaviour is identical.
    """
    warnings.warn(
        "search() is deprecated; use candidates() instead",
        DeprecationWarning,
        stacklevel=2,
    )
    return candidates(signals, max_workers=max_workers)


# Work/release-identity ExternalIds fields, in priority order.
#
# Variants are work-shaped entities (``EntityRole.OTHER``): they name a cut,
# edition, or release of a work, not a person, artist, label, or channel. The
# per-role ladder in ``entities._dominant_external_id`` is scoped to
# contribution roles and does not cover this shape, so variant keying gets
# its own, local, work-level ladder here instead of reusing that function.
_VARIANT_ID_FIELDS: Tuple[str, ...] = (
    "fanedit_id",                 # fan-edit / alternate-cut identifier
    "musicbrainz_release",        # a specific release: one edition of a release-group
    "musicbrainz_release_group",  # a release-group: a work grouping across editions
    "musicbrainz_recording",      # a specific recording: one take of a work
    "musicbrainz_work",           # the abstract musical work
    "imdb",                       # IMDb title id (movie / show / episode)
    "tmdb_movie",                 # TMDB movie id
    "tmdb_tv",                    # TMDB tv-show id
    "tvdb",                       # TheTVDB series/episode id
    "tvmaze",                     # TVmaze show id
    "trakt_id",                   # Trakt title id
    "discogs_release",            # a Discogs release: a specific pressing/edition
    "isbn_13",                    # book edition identifier
    "isbn_10",                    # book edition identifier (legacy format)
    "olid",                       # Open Library edition/work id
    "google_books_id",            # Google Books volume id
    "bluray_com_id",              # Blu-ray.com edition id
    "dvdcompare_id",              # DVDCompare edition id
    "audible_asin",               # Audible edition id
    "librivox_id",                # LibriVox recording id
    "podcast_index_id",           # Podcast Index feed id
    "apple_podcast_id",           # Apple Podcasts feed id
    "listen_notes_id",            # ListenNotes feed id
    "anilist_id",                 # AniList media id
    "mal_id",                     # MyAnimeList media id
    "anidb_id",                   # AniDB media id
    "audiodb_album_id",           # TheAudioDB album id
    "audiodb_track_id",           # TheAudioDB track id
    "metal_archives_release",     # Metal Archives release id
    "metal_archives_song",        # Metal Archives song id
    "opencritic_id",              # OpenCritic game id
    "rawg_id",                    # RAWG game id
    "igdb_id",                    # IGDB game id
    "iheart_podcast_id",          # iHeart podcast feed id
    "iheart_episode_id",          # iHeart episode id
    "iheart_track_id",            # iHeart track id
    "iheart_playlist_id",         # iHeart playlist id
)


def _variant_key(ent: ProviderEntity) -> object:
    """Identity key for deduplicating :class:`ProviderEntity` variants.

    A fan edit with no ``fanedit_id`` is keyed by its page address
    (``fanedit_url``), which every IFDB listing carries and no two edits share;
    one with a ``fanedit_id`` is keyed by that, so two records of one edit merge
    whether or not both carry the page address. Otherwise keys by the first
    populated field of :data:`_VARIANT_ID_FIELDS` (the work/release-identity
    ladder). If none of those is set but some other
    external id is populated, keys by the first populated field in the
    model's declared field order instead of collapsing to name;
    ``derived_from_imdb`` names the work a variant is derived from, shared by
    all its variants, so it never keys one. Only when the entity carries no
    other external ids does this fall back to the
    normalized name, reusing the same normalization
    :func:`metadatarr.resolve.entities.allocate_entity_id` uses for its
    name-seeded path.

    Two variants with different dominant-id fields that happen to share a
    secondary id remain distinct here — that overlap is a mappings concern,
    not this key's.
    """
    ids = ent.external_ids
    url = (ids.extra or {}).get("fanedit_url")
    if url and ids.fanedit_id is None:
        return ("fanedit_url", url)
    for field_name in _VARIANT_ID_FIELDS:
        value = getattr(ids, field_name, None)
        if value is not None:
            return (field_name, value)
    for field_name in type(ids).model_fields:
        if field_name in ("extra", "derived_from_imdb"):
            continue
        value = getattr(ids, field_name, None)
        if value is not None:
            return (field_name, value)
    return ("name", _normalize_name(ent.name))


def resolve(signals: Signals, *, max_workers: int = 8,
            deadline: Optional[float] = DEFAULT_FANOUT_DEADLINE) -> ResolveResult:
    """Fan out to all active providers that cover *signals.medium*, consolidate.

    Providers are filtered by :meth:`MetadataProvider.matches` (media,
    modality and genre axes) before calling ``lookup()`` so a music lookup
    never touches the TMDB movie provider and an ordinary movie lookup never
    touches an adult-genre provider. Lookups run
    concurrently (bounded by *max_workers*) and pass through a cache that
    memoises both hits and misses keyed by
    the provider name and the whole ``signals`` bag. Providers with an empty
    ``media`` set are always included (they declare no restriction).

    When ``signals.include_variants`` is True, every active provider's
    :meth:`MetadataProvider.list_variants` is called after consolidation and
    the collected :class:`ProviderEntity` records are stored in
    ``result.variants``.

    When a catalogue match is accepted, a
    :attr:`MetadataProvider.weak_evidence` provider that has not answered is not
    waited for: its matches are not in the result anyway.

    Returns a :class:`ResolveResult` regardless of how many providers matched.

    This is the **headline entry point**: it gives you one merged answer. When
    you need the individual provider votes instead (disambiguation UI, custom
    merge policy), call :func:`candidates`.
    """
    sink: List[ProviderError] = []
    result = consolidate(
        candidates(signals, max_workers=max_workers, sink=sink,
                   deadline=deadline, skip_weak=True), signals)
    # a copy: a provider that was not waited for can still report to the sink
    result.provider_errors = list(sink)
    if signals.include_variants:
        add_variants(result, signals, max_workers=max_workers, deadline=deadline)
    return result


def add_variants(result: ResolveResult, signals: Signals, *, max_workers: int = 8,
                 deadline: Optional[float] = DEFAULT_FANOUT_DEADLINE) -> None:
    """Fill ``result.variants`` from the accepted matches and every routed
    provider's :meth:`MetadataProvider.list_variants`; failures go to
    ``result.provider_errors``."""
    sink = result.provider_errors
    providers = _routed(active_providers(medium=signals.medium), signals)

    def _get_variants(p: "MetadataProvider") -> List[ProviderEntity]:
        with trap(p.name, "variants", sink):
            return p.list_variants(result.external_ids, signals) or []
        return []

    seen: dict = {}
    # Seed from any variants already present in accepted matches.
    for m in result.accepted:
        for ent in m.variants:
            seen.setdefault(_variant_key(ent), ent)
    for batch in _run_pool(providers, _get_variants, max_workers,
                           deadline=deadline, sink=sink, stage="variants"):
        for ent in batch:
            seen.setdefault(_variant_key(ent), ent)
    if seen:
        result.variants = list(seen.values())


def enrich(external_ids: ExternalIds, *,
           medium: Optional[MediaType] = None,
           apply_maps: bool = True,
           max_workers: int = 8,
           deadline: Optional[float] = DEFAULT_FANOUT_DEADLINE,
           sink: Optional[List[ProviderError]] = None) -> ExternalIds:
    """Given some IDs, derive more IDs by consulting every active provider.

    Each provider's :meth:`MetadataProvider.enrich` is called with
    *external_ids*. Non-None results are merged into the input via
    :meth:`ExternalIds.merge`, which is first-writer-wins — so the input's
    own IDs are preserved and providers only fill in missing slots.

    When ``apply_maps`` is true (the default), :func:`apply_all_mappings`
    runs after merging, as it does in :func:`consolidate`.

    Use cases:

    - You have an MBID and want the Wikidata Q-id and IMDb tt-id.
    - You have a TVDB id and want the IMDb id (via TVmaze's
      ``lookup_by_thetvdb``).
    - You have an ISBN and want the OpenLibrary OLID.

    A provider that fails is left out; give a *sink* list to receive one
    :class:`ProviderError` for each.
    """
    from metadatarr.offline import layer
    from metadatarr.resolve._cache import cached_enrich

    providers = active_providers(medium=medium)
    out = external_ids.model_copy(deep=True)
    sink = [] if sink is None else sink

    def _call(p: "MetadataProvider") -> Optional[ExternalIds]:
        with trap(p.name, "enrich", sink):
            served = layer.front_enrich(p, external_ids)
            return served if served is not None else cached_enrich(p, external_ids)
        return None

    for enrichment in _run_pool(providers, _call, max_workers,
                                deadline=deadline, sink=sink, stage="enrich"):
        if enrichment is not None:
            out = out.merge(enrichment)
    with trap("ledata", "enrich", sink):
        extra = layer.extra_enrich(external_ids)
        if extra is not None:
            out = out.merge(extra)

    if apply_maps:
        out = get_store().apply_overrides(apply_all_mappings(out))
    return out
