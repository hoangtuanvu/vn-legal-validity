"""Public types of vn-legal-validity: what every adapter may rely on (contract v0.1, docs/design.md §5).

Dates are ISO strings ("YYYY-MM-DD"). Texts meant for an agent or a user are Vietnamese. Nothing here calls an LLM
or the network.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Literal, Protocol, runtime_checkable

State = Literal["not_issued", "forthcoming", "in_force", "ended", "suspended", "conflict", "unknown"]
"""A document's state on a date.

- ``not_issued``: issued after the date (citing it is an anachronism).
- ``forthcoming``: issued, not yet effective (kept: adopted law the question may be about).
- ``in_force``; ``ended`` (expired, replaced or repealed); ``suspended`` (ngưng hiệu lực).
- ``conflict``: the sources disagree (e.g. a status says in force, a dated event says ended). Never resolved silently.
- ``unknown``: the data cannot tell. Unknown is never "in force".
"""

Policy = Literal["annotate_only", "demote", "filter"]
"""What ``annotate`` does to the order of hits: keep it, move ended / not-issued documents last (stable), or drop
them. Forthcoming, unknown and conflict documents are never dropped."""

Flag = Literal["ok", "ended", "not_issued", "forthcoming", "suspended", "conflict", "unknown", "ambiguous",
               "not_found", "phantom_article", "superseded_mention"]
"""A citation's verdict in ``check_answer``. ``phantom_article``: the document exists but has no such article.
``superseded_mention`` (v0.1 addition): an ended law mentioned as such, not cited as governing: an end marker right
after it ("<law> đã được thay thế bởi ...", "<law> (nay là ...)"), or one of its successors cited in the same sentence
after a transition word ("trước đây theo <law>, nay theo <successor>")."""

STALE_FLAGS: frozenset[str] = frozenset({"ended", "not_issued", "suspended"})


@dataclass(frozen=True)
class Source:
    """Provenance of one fact behind a verdict."""

    source: str                 # "vileon" | "vbpl"
    field: str                  # e.g. "expiry_date", "status", "event:replaced"
    value: str | None
    as_of: str | None           # snapshot date of that source
    event_id: str | None = None
    evidence: str | None = None  # only in packs built with --evidence


@dataclass(frozen=True)
class Resolution:
    """How a written reference resolved. ``doc_id`` is None when unresolved or ambiguous (never a guess)."""

    doc_id: str | None
    method: str                 # the reference evaluation's: number, number+type, name+year, name+in_force_on_date, ...,
                                # no_number, number_not_in_kg, name_not_in_kg, number_ambiguous; plus doc_id,
                                # number+issuer, number+date, number+issuer+date (ValidityIndex.resolve); fused
                                # profile: title_ambiguous, name+version_on_date (latest version by the date)
    candidates: tuple[str, ...] = ()


@dataclass(frozen=True)
class Successor:
    doc_id: str
    kind: str                   # replaced | repealed
    hops: int
    effective_date: str | None
    label: str


@dataclass(frozen=True)
class Event:
    event_id: str
    source: str
    kind: str                   # replaced | repealed | amended | partially_repealed | partially_expired | ...
    acting_doc_id: str | None
    affected_doc_id: str
    effective_date: str | None
    evidence: str | None = None


@dataclass(frozen=True)
class Validity:
    """A document's validity on a date, with everything needed to show or audit it."""

    doc_id: str
    label: str                  # e.g. "Bộ luật Lao động 10/2012/QH13"
    on: str
    state: State
    start: str | None
    end: str | None
    partial: bool               # amended / partly repealed or ended: check the cited article
    successors: tuple[Successor, ...]
    sources: tuple[Source, ...]
    pack: str
    data_as_of: str             # latest snapshot among the sources used
    stale_data: bool            # the date asked is more than 30 days after data_as_of
    text: str                   # one Vietnamese line (profile "vileon": identical to the reference evaluation's validity_text)
    issued: str | None = None   # issue date (v0.1 addition, last so positional construction keeps working)

    @property
    def in_force(self) -> bool | None:
        if self.state == "in_force":
            return True
        if self.state in ("not_issued", "forthcoming", "ended", "suspended"):
            return False
        return None


@dataclass(frozen=True)
class AnnotatedHit:
    hit: Any
    resolution: Resolution
    validity: Validity | None
    badge: str                  # "[Hiệu lực tại <date>: <text>]"; unresolved hits get a badge that says so
    rank: int                   # 1-based position after the policy


@dataclass(frozen=True)
class CitationCheck:
    text: str                   # the reference as written in the answer
    start: int                  # span in the answer
    end: int
    article: str | None
    resolution: Resolution
    validity: Validity | None
    flag: Flag
    suggestion: str | None      # Vietnamese: what to cite instead, when the data knows


@dataclass(frozen=True)
class CitationReport:
    on: str
    citations: tuple[CitationCheck, ...]

    @property
    def stale(self) -> tuple[CitationCheck, ...]:
        return tuple(c for c in self.citations if c.flag in STALE_FLAGS)

    @property
    def ok(self) -> bool:
        return not self.stale and not any(c.flag == "phantom_article" for c in self.citations)


@runtime_checkable
class ValidityIndexProtocol(Protocol):
    """What adapters call. ``vn_legal_validity.ValidityIndex`` implements it; tests may use a fake."""

    name: str

    def resolve(self, ref: str, *, on: str | None = None, issuer: str | None = None) -> Resolution: ...

    def state(self, doc_id: str, on: str | None = None) -> Validity: ...

    def lookup(self, ref: str, on: str | None = None) -> tuple[Resolution, Validity | None]: ...

    def successors(self, doc_id: str, *, on: str | None = None) -> list[Successor]: ...

    def amendments(self, doc_id: str, *, after: str | None = None, until: str | None = None) -> list[Event]: ...

    def annotate(self, hits: Iterable[Any], on: str | None = None, *,
                 ref_of: Callable[[Any], str | tuple[str, str | None]] | None = None,
                 policy: Policy = "annotate_only") -> list[AnnotatedHit]: ...
    """``ref_of(hit)`` returns a pack doc_id, a reference string, or ``(reference, issuer)``."""

    def check_answer(self, text: str, on: str | None = None) -> CitationReport: ...

    def repair_prompt(self, report: CitationReport) -> str | None: ...

    def changes_since(self, since: str, *, until: str | None = None) -> list[Event]: ...

    def info(self) -> dict[str, Any]: ...
