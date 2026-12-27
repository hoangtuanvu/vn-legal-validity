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
               "not_found", "phantom_article", "superseded_mention", "article_repealed", "article_amended",
               "article_unverified"]
"""A citation's verdict in ``check_answer``. ``phantom_article``: the document exists but has no such article (or not
yet on the date). ``superseded_mention`` (v0.1 addition): an ended law mentioned as such, not cited as governing: an
end marker right after it ("<law> đã được thay thế bởi ...", "<law> (nay là ...)"), or one of its successors cited in
the same sentence after a transition word ("trước đây theo <law>, nay theo <successor>").

Article level (v0.4 addition, fused profiles, a citation that names an article of a document in force):
``article_repealed`` the cited unit was repealed (stale); ``article_amended`` it was amended, supplemented or reworded
(a caution: cite the amended content); ``article_unverified`` the document was partly changed and the data cannot tell
whether the cited unit was (a caution: check before citing)."""

STALE_FLAGS: frozenset[str] = frozenset({"ended", "not_issued", "suspended"})
"""Document-level stale flags (the reference evaluation's stale-citation metric); unchanged by the article level."""
ARTICLE_STALE_FLAGS: frozenset[str] = frozenset({"article_repealed"})
"""Article-level stale flags: the cited provision no longer exists on the date."""
CAUTION_FLAGS: frozenset[str] = frozenset({"article_amended", "article_unverified"})
"""Cautions: the citation may hold, but its content changed or cannot be verified article by article."""

ArticleState = Literal["in_force", "amended", "repealed", "not_yet", "absent", "unverified", "not_applicable"]
"""A cited unit's state on a date (``ValidityIndex.article_state``; fused profiles only).

- ``in_force``: unchanged on the date, verified (every amending act parsed article by article, or none at all).
- ``amended``: the unit or a part of it was amended, supplemented, reworded or added; it exists.
- ``repealed``: the unit was repealed, and nothing in the data brought it back (no later change to it, to a part of
  it, or another act's rewrite of a unit containing it).
- ``not_yet``: the unit is added by an amendment that takes effect after the date.
- ``absent``: the document has no such article, and no known amendment adds it.
- ``unverified``: the data cannot tell: the document was partly changed and this unit may have been, or a repeal of
  the unit cannot be ordered against another change to it (same day and issue date, or a change without a date), or
  the change is to an article of a regulation issued with the document whose number the document's own articles share
  (Điều 1-5).
- ``not_applicable``: the document is not in force on the date; its own state decides.
"""

ARTICLE_OPS: tuple[str, ...] = ("amended", "added", "repealed", "wording")
"""What an article-level change does to its unit (``ArticleChange.op``): the one list the parser
(``amendments.OPS``), the pack's ``article_events.parquet`` and the index share."""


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
    """How a written reference resolved. ``doc_id`` is None when unresolved or ambiguous (never a guess).

    Fused profiles (v0.4): an act stored as several pack documents (twin records of one law) resolves when every
    candidate is one of its documents: ``method`` ends with ``_act_group`` (number_act_group, number+type_act_group,
    number+issuer_act_group, ..., name+year_act_group), ``doc_id`` is the act's canonical document (its ViLeOn one when
    it has one) and ``candidates`` lists all its documents, the canonical one first. Candidates of two acts stay
    ambiguous."""

    doc_id: str | None
    method: str                 # the reference evaluation's: number, number+type, name+year, name+in_force_on_date, ...,
                                # no_number, number_not_in_kg, name_not_in_kg, number_ambiguous; plus doc_id,
                                # number+issuer, number+date, number+issuer+date (ValidityIndex.resolve); fused
                                # profile: title_ambiguous, name+version_on_date (latest version by the date),
                                # <method>_act_group (v0.4: one act stored as several documents)
    candidates: tuple[str, ...] = ()    # ambiguous: the documents that fit; ..._act_group: the act's documents


@dataclass(frozen=True)
class Successor:
    doc_id: str
    kind: str                   # replaced | repealed
    hops: int
    effective_date: str | None
    label: str


OPEN_START = "0001-01-01"
"""``Segment.valid_from`` of a document's first segment: since always."""
OPEN_END = "9999-12-31"
"""``Segment.valid_to`` of a document's last segment: open. Sentinels, never None, so ``valid_from <= d < valid_to`` selects a
segment's dates in Python and in SQL alike (a NULL bound would silently drop rows)."""


@dataclass(frozen=True)
class Segment:
    """A document's validity over a span of dates (``ValidityIndex.timeline``, v0.5): ``state`` and ``partial`` are what
    ``ValidityIndex.state`` returns on every date of ``[valid_from, valid_to)``, and the neighbouring segments differ."""

    valid_from: str             # ISO date; OPEN_START for "since always"
    valid_to: str               # ISO date, exclusive; OPEN_END for "open"
    state: State
    partial: bool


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
class ArticleChange:
    """One article-level change an amending document made (v0.4): numbers, an operation and a date, never text."""

    change_id: str
    acting_doc_id: str
    acting_label: str           # short label of the amending document, e.g. "Nghị định 168/2024/NĐ-CP"
    acting_article_no: str | None   # the article of the amending document that makes the change ("52")
    affected_doc_id: str
    article_no: str
    clause: str | None
    point: str | None
    op: str                     # amended | added | repealed | wording
    effective_date: str | None
    attached: bool = False      # a unit of a regulation issued with the document ("Quy chế … ban hành kèm theo …")


@dataclass(frozen=True)
class ArticleValidity:
    """A cited unit (article, clause?, point?) of a document on a date (v0.4)."""

    doc_id: str
    article: str
    clause: str | None
    point: str | None
    on: str
    state: ArticleState
    changes: tuple[ArticleChange, ...]  # the changes relevant to the unit, effective by the date, oldest first
    complete: bool              # every amending act effective by the date is known article by article
    unparsed: tuple[str, ...]   # amending documents (doc_ids) not known article by article
    document: Validity
    text: str                   # one Vietnamese line


@dataclass(frozen=True)
class AnnotatedHit:
    hit: Any
    resolution: Resolution
    validity: Validity | None
    badge: str                  # "[Hiệu lực tại <date>: <text>]"; unresolved hits get a badge that says so
    rank: int                   # 1-based position after the policy
    article_validity: ArticleValidity | None = None   # v0.4: a hit naming an article ("Điều 6 …"), fused profiles
                                                      # with the article level; the badge carries its line too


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
    clause: str | None = None   # v0.4 additions, last so positional construction keeps working
    point: str | None = None
    article_validity: ArticleValidity | None = None


@dataclass(frozen=True)
class CitationReport:
    on: str
    citations: tuple[CitationCheck, ...]

    @property
    def stale(self) -> tuple[CitationCheck, ...]:
        """Stale citations: the document-level flags (``STALE_FLAGS``) and, since v0.4, ``article_repealed``."""
        return tuple(c for c in self.citations if c.flag in STALE_FLAGS or c.flag in ARTICLE_STALE_FLAGS)

    @property
    def cautions(self) -> tuple[CitationCheck, ...]:
        """Citations to check, never stale on their own: ``article_amended`` and ``article_unverified``."""
        return tuple(c for c in self.citations if c.flag in CAUTION_FLAGS)

    @property
    def ok(self) -> bool:
        return not self.stale and not any(c.flag == "phantom_article" for c in self.citations)


@runtime_checkable
class ValidityIndexProtocol(Protocol):
    """What adapters call. ``vn_legal_validity.ValidityIndex`` implements it; tests may use a fake. These are v0.3's
    members, unchanged: an index written for v0.3 still satisfies it (the article level is
    :class:`ArticleIndexProtocol`, which the adapters use when an index has it)."""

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


@runtime_checkable
class ArticleIndexProtocol(ValidityIndexProtocol, Protocol):
    """v0.4: an index with the article level (``vn_legal_validity.ValidityIndex`` implements it). The adapters call these
    members only when an index has them, so a v0.3 index keeps working without the article lines."""

    def article_state(self, doc_id: str, article: str, *, clause: str | None = None, point: str | None = None,
                      on: str | None = None) -> ArticleValidity: ...
    """A cited unit's state on a date (KeyError for a document not in the pack; ValueError for an unreadable number,
    or for profile ``vileon``, which has no article level)."""

    def article_changes(self, doc_id: str, *, acting_doc_id: str | None = None,
                        until: str | None = None) -> list[ArticleChange]: ...

    def article_coverage(self, doc_id: str, acting_doc_id: str) -> str | None: ...
