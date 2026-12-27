"""ValidityIndex: a document's validity on a date, what replaced it, and the check of an answer's citations.

Two profiles (docs/design.md §5.1):

- ``vileon``: ViLeOn's facts with the reference evaluation's rules, ported verbatim from the reference evaluation's ``kg.py`` (``end_date``,
  ``doc_state``, ``in_force``, ``successors``, ``current_successors``, ``amendments``, ``validity_text``,
  ``resolve_number``, ``resolve_document``) and the reference evaluation's ``tools.py`` (the badge). A conformance test outside this
  repository compares them with the reference evaluation on the real KG.
- ``vileon+vbpl``: ViLeOn and vbpl.vn metadata fused by the precedence of §5.3. When vbpl has nothing for a
  document, every branch reduces to the ``vileon`` rule (tests check this invariant). An act stored as several
  documents (a ViLeOn document and vbpl.vn records the crosswalk could not pair, or two vbpl.vn records of one law) is
  one act (§11.7): a number that names only its documents resolves to its canonical document, and each of its
  documents has the act's state, dates, partial flag, successors and amendments.

No LLM, no network.
"""

from __future__ import annotations

import bisect
import dataclasses
import functools
import itertools
import re
from array import array
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple

import polars as pl

from vn_legal_validity import article_events as AE
from vn_legal_validity.citations import (
    POINTS,
    CitedRef,
    _f_article,
    _f_clause,
    _f_point,
    answer_citations,
    ascii_digits,
    changed_articles,
    extract_text_citations,
    fused_citations,
    normalize_answer,
    parse_contract,
    split_provision,
    unit_name,
)
from vn_legal_validity.dates import add_days, as_date
from vn_legal_validity.issuers import issuer_key as _issuer_key
from vn_legal_validity.issuers import same_issuer as _same_issuer
from vn_legal_validity.pack import (
    AMENDMENT_PARSES,
    ARTICLE_EVENTS,
    DOC_COLUMNS,
    DOCUMENT_LINKS,
    META_COLUMNS,
    OPTIONAL_FILES,
    REPEAL_LINKS,
    LazyTables,
    PackError,
    find_pack,
    read_manifest,
    scan_optional_table,
)
from vn_legal_validity.pack import verify as verify_pack
from vn_legal_validity.types import (
    ARTICLE_OPS,
    OPEN_END,
    OPEN_START,
    AnnotatedHit,
    ArticleChange,
    ArticleValidity,
    CitationCheck,
    CitationReport,
    Event,
    Policy,
    Resolution,
    Segment,
    Source,
    Successor,
    Validity,
)
from vn_legal_validity.vendor import vnlegal_text as V

# --- the reference evaluation constants (the reference evaluation's kg.py), unchanged -----------------------------------------------------
SUPERSEDING = ("replaced", "repealed")
AMENDING = ("amended", "partially_repealed", "partially_expired")
IN_FORCE_AT_SNAPSHOT = {"in_force", "in_force_amended", "presumed_in_force_amended", "partially_expired"}
ENDED_AT_SNAPSHOT = {"expired", "superseded"}
NAME_TYPES = ("Bộ luật", "Luật", "Pháp lệnh", "Hiến pháp")
DOC_TYPES = ("Thông tư liên tịch", "Nghị quyết liên tịch", "Bộ luật", "Luật", "Nghị định", "Thông tư", "Nghị quyết",
             "Pháp lệnh", "Quyết định", "Hiến pháp")
_NUM_IN_TEXT = re.compile(r"(?<![\w/])(\d{1,5}[a-z]?\s*/\s*\d{4}\s*/\s*[A-ZĐa-zđ][A-ZĐa-zđ0-9]*(?:\s*[-/]\s*[A-ZĐa-zđ0-9]+)*"
                          r"|\d{1,5}\s*/\s*[A-ZĐ][A-ZĐ0-9]*-[A-ZĐa-z0-9]+(?:-[A-ZĐa-z0-9]+)*)(?![\w])")
_YEAR = re.compile(r"(?:\bnăm\s+)?\b((?:19|20)\d{2})\b\s*$")
_AMENDING_TITLE = re.compile(r"(?i)^(sửa đổi|bổ sung|về |quy định)")
STATE_VI = {
    "in_force": "còn hiệu lực",
    "ended": "không còn hiệu lực",
    "forthcoming": "chưa có hiệu lực",
    "not_issued": "chưa được ban hành",
    "conflict": "tình trạng hiệu lực mâu thuẫn giữa các nguồn",
    "unknown": "chưa xác định được hiệu lực",
    "suspended": "đang bị ngưng hiệu lực",          # vbpl.vn "Ngưng hiệu lực" (profile vileon+vbpl only)
}
# The line of a cited unit whose document is not in force on the date (fused profiles): the document's state, worded
# as a sentence about the document
_DOC_STATE_LINE = {
    "ended": "văn bản không còn hiệu lực",
    "forthcoming": "văn bản chưa có hiệu lực",
    "not_issued": "văn bản chưa được ban hành",
    "conflict": "văn bản có tình trạng hiệu lực mâu thuẫn giữa các nguồn",
    "unknown": "chưa xác định được hiệu lực của văn bản",
    "suspended": "văn bản đang bị ngưng hiệu lực",
}

# --- vbpl.vn statuses (tinh_trang_hieu_luc) ------------------------------------------------------------------
VBPL_ENDED = ("Hết hiệu lực toàn bộ", "Không còn phù hợp")
VBPL_SUSPENDED = ("Ngưng hiệu lực",)
VBPL_IN_FORCE = ("Còn hiệu lực", "Hết hiệu lực một phần", "Ngưng hiệu lực một phần")
VBPL_PARTIAL = ("Hết hiệu lực một phần", "Ngưng hiệu lực một phần")
VBPL_NOT_YET = ("Chưa có hiệu lực",)
AMENDED_VALIDITY = ("in_force_amended", "presumed_in_force_amended", "partially_expired")
DROPPED = ("ended", "not_issued", "suspended")     # the reference evaluation's retrieval_track.DROPPED + suspension
VERBS = {"replaced": "thay thế bởi", "repealed": "bãi bỏ bởi", "superseded": "hết hiệu lực theo"}
FLAG_OF_STATE = {"in_force": "ok", "ended": "ended", "not_issued": "not_issued", "forthcoming": "forthcoming",
                 "suspended": "suspended", "conflict": "conflict", "unknown": "unknown"}
_OF_ISSUER = re.compile(r"(?i)\bcủa\s+((?:ủy|uỷ|ubnd|hđnd|hội|bộ|chính phủ|thủ tướng|quốc hội|tòa|tand|viện|"
                        r"ngân hàng|kiểm toán|ban|văn phòng)[^,.;:()]{0,80})")
STALE_AFTER_DAYS = 30
# --- the document level of the fused profiles beside the statuses (D9; profile vileon never reads any of it) -------
# (a) a vbpl.vn "Bãi bỏ" link contradicts a record that says the act is wholly in force ("Hết hiệu lực một phần"
# already says a part of it ended, as a partial repeal would); (c) the events that end a document date a vbpl.vn end
# that has no date; (b) the words of a title that amends another act
VBPL_WHOLLY_IN_FORCE = ("Còn hiệu lực",)
ENDING = ("replaced", "repealed", "superseded")
_AMENDS_WORD = re.compile(r"(?i)\b(?:sửa\s+đổi|bổ\s+sung)\b")
_TITLE_DATE = re.compile(r"(?i)\s*,?\s*ngày\s+(\d{1,2})\s*(?:[/.-]|\s+tháng\s+)\s*(\d{1,2})\s*(?:[/.-]|\s+năm\s+)\s*(\d{4})")
LINK_NOTE = "bị bãi bỏ (toàn bộ hoặc một phần) bởi {act} từ {day}"
SPENT_NOTE = "chỉ sửa đổi, bổ sung {act}; {act} đã hết hiệu lực từ {day}"
DOCLEVEL_CACHE = 20_000            # acts and documents whose D9 facts are kept (cleared when full)

# --- article level (v0.4): the two optional pack files (names: pack.OPTIONAL_FILES; columns, operations and
# statuses: article_events.py, which writes them) ------------------------------------------------------------------
# The columns the index needs, and the optional ones it reads when present (docs/design.md §4; a pack without one reads as
# before it existed: a missing column or a null value is false, or no date): ``attached`` (D1), ``narrowed`` (a repeal
# or an amendment narrowed by content, scope or exception: never a rewrite, AO-5), ``evidence_only`` (a change no
# document-level event links: evidence, never a verdict, D10) and ``uncertain_from`` (the earlier of two dates the
# sources give the change: uncertain until ``effective_date``, D11). The files' other columns are the builder's.
ARTICLE_EVENT_FLAGS = ("attached", "narrowed", "evidence_only")
ARTICLE_EVENT_OPTIONAL = ("method", *ARTICLE_EVENT_FLAGS, "uncertain_from")
ARTICLE_EVENT_COLUMNS = tuple(c for c in AE.EVENT_COLUMNS if c not in ARTICLE_EVENT_OPTIONAL)
PARSE_COLUMNS = ("acting_doc_id", "affected_doc_id", "status")
# A regulation issued with a document ("Quy chế … ban hành kèm theo Quyết định …") is recorded under that document with
# the regulation's own article numbers (``attached``): its Điều 1-5 share their numbers with the document's own
# articles, so such a change never decides a repeal or a phantom there, only a caution (docs/design.md §11, D1).
ATTACHED_OWN_MAX = 5
_UNPLACED = "9999-12-31"           # the position of a change, or an amending act, that no date places
_ARTICLE_NO = re.compile(r"^(\d+)([a-zđ]*)$")
ARTICLE_FLAG_OF_STATE = {"in_force": "ok", "amended": "article_amended", "repealed": "article_repealed",
                         "not_yet": "phantom_article", "absent": "phantom_article", "unverified": "article_unverified"}
ARTICLE_ADVICE = {"article_repealed": ".", "article_amended": ": dẫn chiếu nội dung đã sửa đổi.",
                  "article_unverified": ": kiểm tra trước khi dẫn chiếu."}
# What a change no document-level event links says it does (D10's line), by operation
EVIDENCE_VERB = {"repealed": "bãi bỏ", "amended": "sửa đổi, bổ sung", "added": "bổ sung", "wording": "sửa đổi từ ngữ của"}
_NO_ACK: tuple[frozenset[str], frozenset[str]] = (frozenset(), frozenset())
MAX_ACTS_NAMED = 5                 # amending acts named in one line; the rest are counted
ROWS_CACHE = 50_000                # article events kept as Python rows across act groups (cleared when full: ~12 MiB)
_ISO_DAY = r"^\d{4}-\d{2}-\d{2}$"
# "(được sửa đổi, bổ sung bởi <document>)", ", đã được sửa đổi theo <document>", "(sửa đổi, bổ sung năm 2017)", and
# the forms an added unit takes: "(được bổ sung bởi/theo/tại <document>)", "(bổ sung năm 2024)", "(được bổ sung, sửa
# đổi bởi <document>)"
_ACK = re.compile(r"(?i)[\s,;:(\[–—-]*(?:(?:hiện|nay)\s+)?(?:(?:đã|vừa)\s+)?(?:được\s+)?"
                  r"(?:sửa\s+đổi(?:\s*,?\s*(?:và\s+)?bổ\s+sung)?|bổ\s+sung(?:\s*,?\s*(?:và\s+)?sửa\s+đổi)?)"
                  r"(?:\s+một\s+số\s+điều)?\s+(?:(?:bởi|theo|tại)\s+|(?=năm\b|\d{4}\b))")
_ACK_STOP = re.compile(r"[)\]\n;]|[.!?](?=\s|$)")
# What some vbpl.vn number fields carry before the number itself: the type ("Thông tư 55/2024/TT-BYT"), "số:" or both
_NUMBER_LEAD = re.compile(r"(?i)^[\s,.;:]*(?:(?:" + "|".join(DOC_TYPES) + r")\s+)?(?:số\s*:?\s*)?(?=\S)")
_LAW_TYPE = re.compile(r"(Bộ luật|Luật|Nghị định|Thông tư liên tịch|Thông tư|Nghị quyết liên tịch|Nghị quyết|"
                       r"Pháp lệnh|Quyết định|Hiến pháp)")


class _Row(NamedTuple):
    """One article-level change of a document, as the index holds it while answering (ordered by ``key``)."""

    key: tuple[str, str, str]      # (``when`` or "9999-12-31", acting issue date, change id)
    change_id: str
    acting: str
    affected: str
    article: str
    clause: str | None
    point: str | None
    op: str
    date: str | None               # the change's effective date
    acting_article: str | None
    when: str | None               # its date, else its act's effective date, else its act's issue date (None: none)
    attached: bool = False         # a unit of a regulation issued with the document (D1)
    narrowed: bool = False         # a repeal or amendment narrowed by content, scope or exception: never a rewrite (AO-5)
    evidence: bool = False         # D10: a change no document-level event links (evidence only, never a verdict)
    uncertain_from: str | None = None   # D11: the earlier of two dates the sources give it (certain from ``date``)
    unissued: bool = False         # D8: its act has no issue date in any source (perhaps a draft): never a verdict
    loose: bool = False            # D10: an evidence row whose unit the document's article lists cannot place


@dataclass(frozen=True, slots=True)
class _Fate:
    """How the changes to a cited unit end, in date order (docs/design.md §11, rule 4 of the evaluation)."""

    status: str = "untouched"      # untouched | alive (changed, exists) | dead (repealed) | uncertain | unplaced
    killer: _Row | None = None     # dead or uncertain: the repeal (of the outermost unit) it is dead by
    ending: _Row | None = None     # dead: the repeal that ended it, the first of its final dead stretch
    back_from: _Row | None = None  # alive after a repeal: the repeal (the first of that stretch) it came back from
    since: tuple[str, str, str] | None = None   # ... and the position from which it is alive again
    absorbed: frozenset[str] = frozenset()      # repeals an act made of a text it rewrote at the same time
    doubt: tuple[_Row, ...] = ()   # uncertain: the changes whose order against the repeal the data cannot tell


@dataclass(frozen=True, slots=True)
class _Eval:
    """One cited unit evaluated: the data's verdict, and what the flag and the suggestion follow (an acknowledgment in
    the answer changes those two only)."""

    av: ArticleValidity            # the data's verdict (``article_state``)
    state: str                     # the unit's state as if the document were in force (the data's)
    flag_state: str                # the state the flag follows: the data's, or what an acknowledgment leaves of it
    text: str                      # the line the suggestion starts with (for ``flag_state``)
    ending: _Row | None = None     # repealed: the repeal that ended the unit


class _Mentions:
    """What the mention rules read about an answer's citations, built once per answer (SEM-22: linear in the citations,
    not quadratic): where each citation starts, and the citations of each act."""

    def __init__(self, index: ValidityIndex, items: list) -> None:
        self.starts = sorted(it[1] for it in items if it[1] >= 0)
        self.by_act: dict[str, list[int]] = defaultdict(list)
        for j, it in enumerate(items):
            if it[1] >= 0 and it[4].doc_id is not None:
                self.by_act[index._act_id(it[4].doc_id)].append(j)
        self.successors: dict[str, set[str]] = {}

    def next_start(self, end: int, default: int) -> int:
        """Where the first citation starting at or after ``end`` starts."""
        k = bisect.bisect_left(self.starts, end)
        return self.starts[k] if k < len(self.starts) else default


def _typecode(top: int) -> str:
    """The smallest unsigned ``array`` type that holds every integer from 0 to ``top``."""
    for code in ("B", "H", "I", "L", "Q"):
        if top < 1 << (8 * array(code).itemsize):
            return code
    raise OverflowError(top)


class _Events:
    """The article events the index holds, in compact columns: rows grouped by the amended document (its rows in
    file order), the change ids in one string cut at offsets, and every other column as one code per row into that
    column's distinct values (one shared object each). No polars object and no per-row Python object outlives the
    load: :meth:`rows` makes the tuples of the rows asked for, in the order of the frame they were built from."""

    __slots__ = ("_columns", "_ends", "_ids")

    def __init__(self, ids: list[str], columns: Iterable[tuple[list[Any], array]]) -> None:
        self._ids = "".join(ids)
        self._ends = array(_typecode(len(self._ids)), itertools.accumulate(map(len, ids)))
        self._columns = tuple(columns)

    def __len__(self) -> int:
        return len(self._ends)

    def rows(self, start: int, end: int) -> Iterator[tuple[Any, ...]]:
        """Rows ``start`` to ``end`` (excluded): the change id, then the other columns' values."""
        ids, ends, columns = self._ids, self._ends, self._columns
        for i in range(start, end):
            yield (ids[ends[i - 1] if i else 0:ends[i]], *[values[codes[i]] for values, codes in columns])


_UNIT_PREFIX = re.compile(r"^(?:điều|khoản|điểm)\s+")


_LEADING_ZEROS = re.compile(r"^0+(?=\d)")


def _unit_value(v: Any) -> str | None:
    """An article, clause or point number as the pack writes it -> as the fused profiles' citations hold it (D14):
    "Điều 6A" -> "6a", "06" -> "6", "６" -> "6", "a)" -> "a", "ð" (U+00F0) -> "đ"; blank -> None."""
    if v is None:
        return None
    s = _UNIT_PREFIX.sub("", ascii_digits(V.nfc(str(v))).lower().replace("ð", "đ").strip()).strip(" .)")
    return _LEADING_ZEROS.sub("", s) or None


def _relation(a: str, c: str | None, p: str | None, art: str, cl: str | None, pt: str | None) -> int:
    """How a change's unit (art, cl, pt) relates to the cited unit (a, c, p): 1 ancestor or self (it contains the
    cited unit), 2 descendant (the cited unit contains it), 0 disjoint. A point directly under an article (a, None,
    p) is contained only by the article."""
    if art != a:
        return 0
    if cl is None and pt is None:
        return 1
    if cl is None:                              # (a, None, pt)
        if c is None and p is None:
            return 2
        return 1 if c is None and p == pt else 0
    if c is None:                               # the cited unit is the article, or a point directly under it
        return 2 if p is None else 0
    if cl != c:
        return 0
    if pt is None:
        return 1
    if p is None:
        return 2
    return 1 if pt == p else 0


def _unit_order(clause: str | None, point: str | None) -> tuple[int, str, int, str]:
    """Where a part of an article stands in it: clauses by number ("2" before "2a" before "10"), then points in the
    order of their letters ("a" ... "y", "a1" after "a")."""
    n, suffix = _article_number(clause) if clause else (0, "")
    letter, digit = (point[:1], point[1:]) if point else ("", "")
    return (n if n is not None else 10 ** 6, suffix, POINTS.index(letter) if letter in POINTS else -1 if not letter
            else len(POINTS), digit)


def _part_name(a: str, c: str | None, clause: str | None, point: str | None) -> str:
    """A part of the cited unit (article ``a``, clause ``c``) named within it: "khoản 2", "điểm b khoản 2" (within
    an article), "điểm b" (within the clause; a point directly under the article: "điểm b")."""
    if c is not None and clause == c:
        return f"điểm {point}" if point else unit_name(a, clause, None).rsplit(" Điều ", 1)[0]
    return " ".join(unit_name(a, clause, point).split()[:-2]) or unit_name(a, clause, point)


def _sentence(text: str) -> str:
    """A line that starts a sentence, its first letter in capitals ("khoản 2 Điều 6 …" -> "Khoản 2 Điều 6 …")."""
    return text[:1].upper() + text[1:]


def _contains(outer: _Row, inner: _Row) -> bool:
    """Whether ``outer``'s unit contains ``inner``'s unit, or is it."""
    return _relation(inner.article, inner.clause, inner.point, outer.article, outer.clause, outer.point) == 1


_NUMBER_YEAR = re.compile(r"/((?:19|20)\d{2})/")


def _number_year(number: str | None) -> str | None:
    """The first day of the year a document number gives ("40/2016/NĐ-CP" -> "2016-01-01"), or None."""
    m = _NUMBER_YEAR.search(number or "")
    return f"{m.group(1)}-01-01" if m else None


@functools.lru_cache(maxsize=8192)
def _article_number(a: str | None) -> tuple[int | None, str]:
    """An article number's integer and letter suffix: "12a" -> (12, "a"); unreadable -> (None, "") (cached: the
    article lists hold a few thousand distinct numbers)."""
    m = _ARTICLE_NO.match(a or "")
    return (int(m.group(1)), m.group(2)) if m else (None, "")


def _s(v) -> str | None:
    return None if v is None or v == "" else str(v)


def _event_rank(e: Event) -> tuple[bool, bool, str, str]:
    """Which of an acting act's events on the documents of one act speaks for it: ViLeOn's, a dated one, the earliest."""
    return e.source != "vileon", e.effective_date is None, e.effective_date or "", e.kind


@dataclass(frozen=True, slots=True)
class Doc:
    """One document as the active profile sees it (``v``: has ViLeOn facts; ``b``: has vbpl.vn facts)."""

    doc_id: str
    number: str | None
    number_key: str | None
    vbpl_key: str | None
    doc_type: str
    title: str
    title_core: str | None
    issuer: str | None
    scope: str | None
    v: bool
    v_issue: str | None
    v_effective: str | None
    v_expiry: str | None
    validity: str
    status_text_conflict: bool
    b: bool
    b_issue: str | None
    b_effective: str | None
    b_end: str | None
    b_status: str | None

    @property
    def label(self) -> str:
        """'Bộ luật Lao động (45/2019/QH14)' style label (the reference evaluation's ``Doc.label``)."""
        if self.number and self.number not in self.title:
            return f"{self.title} ({self.number})"
        return self.title


@dataclass(frozen=True, slots=True)
class Meta:
    """An adopter's validity facts for one document (docs/metadata-source.md), as of ``as_of``."""

    status: str                # in_force | ended | partly_ended | suspended | not_yet_effective | unknown
    issue: str | None
    effective: str | None
    end: str | None
    as_of: str
    meta_id: str | None


META_LABEL = "dữ liệu bổ sung"     # how texts name the adopter's own source


@dataclass(frozen=True, slots=True)
class _Act:
    """An act stored as several documents (fused profiles; docs/design.md §11.7): its documents, the canonical one
    first, and the facts its document-level state is decided on, as one document (``doc``, with the canonical
    document's id): ViLeOn's from its ViLeOn document, vbpl.vn's from the record that speaks for vbpl.vn."""

    members: tuple[str, ...]
    doc: Doc
    b_ends: tuple[str, ...]     # every dated end its vbpl.vn records give (two or more: the dates between are a conflict)
    b_split: bool               # its vbpl.vn records say suspended and in force, and none says ended
    partial: bool = False       # a document's own status says the act was partly changed (:meth:`_partial`)
    first_amend: str | None = None   # the earliest dated amending event from another act on any of its documents


# A group key that is a document number. "KHONGSO" (không số: no number) is a placeholder that documents without a
# number share: such documents issued on one day are not one act.
_ACT_KEY = re.compile(r"\d")
def _two_acts(titles: Iterable[str]) -> bool:
    """Whether the titles of one act group's documents name two acts: the pack builder's rule
    (article_events.two_acts at ONE_ACT_SHARE: two Vietnamese titles of three subject words or more that share at most
    a third of the shorter one's), so the index and the builder partition acts alike (FIX-BLD-1)."""
    return AE.two_acts(titles, AE.ONE_ACT_SHARE)


class ValidityIndex:
    """Read-only validity index over a data pack. Construct with :meth:`load`."""

    def __init__(self, pack_dir: Path, manifest: dict[str, Any], tables: Mapping[str, pl.DataFrame], profile: str):
        if profile not in manifest.get("profiles", []):
            raise PackError(f"profile {profile!r} not in pack {manifest.get('name')} ({manifest.get('profiles')})")
        self.pack_dir = Path(pack_dir)
        self.manifest = manifest
        self.profile = profile
        self.fused = profile != "vileon"          # vileon+vbpl, vileon+metadata, vileon+vbpl+metadata
        self.name = str(manifest.get("name", self.pack_dir.name))
        self.as_of: dict[str, str] = dict(manifest.get("snapshots", {}))
        self.snapshot = self.as_of.get("vileon", "2026-11-08")      # the reference evaluation's VALIDITY_AS_OF
        self._superseding = (*SUPERSEDING, "superseded") if self.fused else SUPERSEDING
        self.docs: dict[str, Doc] = {}
        self.by_key: dict[str, list[str]] = defaultdict(list)
        self.by_name: dict[tuple[str, str], list[str]] = defaultdict(list)
        # One object per distinct value of the low-cardinality columns (types, statuses, scopes, issuers, dates,
        # event kinds): the per-row strings of a naive load held most of the index's memory.
        self._shared: dict[str, str] = {}
        self._meta: dict[str, Meta] = {}            # the adopter's facts, only for the documents that have them
        self._acts: dict[str, _Act | None] = {}     # act group -> its fused facts, built on first use (fused profiles)
        self._load_documents(tables["documents"])
        self.changes_in: dict[str, list[Event]] = defaultdict(list)
        self.changes_out: dict[str, list[Event]] = defaultdict(list)
        self.events: list[Event] = []
        self._load_events(tables["events"])
        self._load_links(tables)
        self._load_articles(tables["articles"])
        self._load_article_level(tables)
        del self._shared

    # ---------------------------------------------------------------------------------------------- building
    def _share(self, values: list, *, blank: Any = None) -> list:
        """``values`` with one shared object per distinct string; None and "" become ``blank`` (``_s`` semantics)."""
        shared = self._shared
        out = []
        for x in values:
            if x is None or x == "":
                out.append(blank)
                continue
            s = x if type(x) is str else str(x)
            o = shared.get(s)
            if o is None:
                shared[s] = o = s
            out.append(o)
        return out

    def _load_documents(self, docs: pl.DataFrame) -> None:
        if not self.fused:
            docs = docs.filter(pl.col("vileon_id").is_not_null())
        share = self._share
        has_v = docs["vileon_id"].is_not_null().to_list()
        has_b = docs["vbpl_id"].is_not_null().to_list() if self.fused else [False] * docs.height
        c = {name: share(docs[name].to_list()) for name in (
            "number", "number_key", "vbpl_key", "title_core", "issuer", "scope", "vileon_issue_date",
            "vileon_effective_date", "vileon_expiry_date", "vileon_validity", "vbpl_issue_date", "vbpl_effective_date",
            "vbpl_end_date", "vbpl_status")}
        doc_type = share(docs["doc_type"].to_list(), blank="")
        doc_ids = [str(x) for x in docs["doc_id"].to_list()]
        titles = docs["title"].to_list()
        conflicts = docs["vileon_status_text_conflict"].to_list()
        unknown = share(["unknown"])[0]
        meta = {name: share(docs[name].to_list()) for name in META_COLUMNS} \
            if self.fused and "meta_status" in docs.columns else None
        for i, doc_id in enumerate(doc_ids):
            v = has_v[i]
            b = has_b[i]
            m_only = meta is not None and not v and not b and meta["meta_status"][i] is not None
            title = titles[i] or ""
            if not v and not title:
                title = " ".join(x for x in (doc_type[i], c["number"][i]) if x) or doc_id
            d = Doc(doc_id=doc_id, number=c["number"][i], number_key=c["number_key"][i],
                    vbpl_key=c["vbpl_key"][i] if b else None, doc_type=doc_type[i], title=title,
                    title_core=c["title_core"][i], issuer=c["issuer"][i] if b or m_only else None,
                    scope=c["scope"][i] if b else None, v=v, v_issue=c["vileon_issue_date"][i],
                    v_effective=c["vileon_effective_date"][i], v_expiry=c["vileon_expiry_date"][i],
                    validity=(c["vileon_validity"][i] or unknown) if v else unknown,
                    status_text_conflict=bool(conflicts[i]) if v else False,
                    b=b, b_issue=c["vbpl_issue_date"][i] if b else None,
                    b_effective=c["vbpl_effective_date"][i] if b else None,
                    b_end=c["vbpl_end_date"][i] if b else None, b_status=c["vbpl_status"][i] if b else None)
            self.docs[doc_id] = d
            if meta is not None and meta["meta_status"][i] is not None:
                self._meta[doc_id] = Meta(meta["meta_status"][i], meta["meta_issue_date"][i],
                                          meta["meta_effective_date"][i], meta["meta_end_date"][i],
                                          meta["meta_as_of"][i], meta["meta_id"][i])
            if d.number_key:
                self.by_key[d.number_key].append(doc_id)
            if d.vbpl_key and d.vbpl_key != d.number_key:
                self.by_key[d.vbpl_key].append(doc_id)
            if d.v and d.doc_type in NAME_TYPES and d.title_core and not _AMENDING_TITLE.match(d.title_core):
                self.by_name[(d.doc_type, V.name_key(d.title_core))].append(doc_id)
        self._groups = self._act_groups() if self.fused else AE.ActGroups({}, {}, 0)

    def _act_groups(self) -> AE.ActGroups:
        """Acts of several documents (fused profiles): the partition the pack builder used for the article files
        (article_events.act_groups), from the same facts: the number key (ViLeOn's, else vbpl.vn's) and issue date
        (ViLeOn's, else vbpl.vn's) that two or more documents share, their issuers, types and titles (titles that name
        two acts keep a set apart, as the builder does). An adopter's metadata changes none of these, and its own
        documents have no such issue date. Built from ``by_key`` in plain Python:
        a polars pass here would keep ~40 MiB of the allocator's for good."""
        cands = []
        for key, ids in self.by_key.items():
            if len(ids) < 2:
                continue
            by_day: dict[str, list[Doc]] = defaultdict(list)
            for x in ids:
                d = self.docs[x]
                day = d.v_issue or d.b_issue
                if day and (d.number_key or d.vbpl_key) == key:
                    by_day[day].append(d)
            for day, ds in by_day.items():
                if len(ds) > 1:
                    ds.sort(key=lambda d: d.doc_id)
                    cands.append((key, day, [d.doc_id for d in ds], [d.issuer for d in ds],
                                  [d.doc_type or None for d in ds], [d.title for d in ds]))
        return AE.groups_of(sorted(cands, key=lambda c: (c[0], c[1])))

    def _doc_id_object(self, x: Any) -> str:
        """The document's own id object when the pack knows it (so events share it), else a shared string."""
        s = str(x)
        d = self.docs.get(s)
        return d.doc_id if d is not None else self._share([s])[0]

    def _load_events(self, ev: pl.DataFrame) -> None:
        if not self.fused:
            ev = ev.filter(pl.col("source") == "vileon")
        share = self._share
        event_ids = ev["event_id"].to_list()
        sources = share([str(x) for x in ev["source"].to_list()])
        kinds = share([str(x) for x in ev["kind"].to_list()])
        acting = [self._doc_id_object(x) for x in ev["acting_doc_id"].to_list()]
        affected = [self._doc_id_object(x) for x in ev["affected_doc_id"].to_list()]
        dates = share(ev["effective_date"].to_list())
        evidence = ev["evidence"].to_list() if "evidence" in ev.columns else [None] * ev.height
        for i in range(ev.height):
            e = Event(event_id=str(event_ids[i]), source=sources[i], kind=kinds[i], acting_doc_id=acting[i],
                      affected_doc_id=affected[i], effective_date=dates[i], evidence=_s(evidence[i]))
            self.events.append(e)
            self.changes_in[e.affected_doc_id].append(e)
            self.changes_out[e.acting_doc_id].append(e)
        for evs in self.changes_in.values():
            evs.sort(key=lambda e: (e.effective_date or "9999", e.acting_doc_id, e.kind))

    def _load_links(self, tables: Mapping[str, pl.DataFrame]) -> None:
        """The document links of the fused profiles (D9 a, pack.LINKS_FILE): vbpl.vn "Bãi bỏ" relationships that are
        no event, as affected document -> acting documents (pack doc ids; a row naming a document the pack does not
        hold, or one document twice, is left out). A pack without the file has none; profile vileon never reads it."""
        self._links_in: dict[str, tuple[str, ...]] = {}
        self._links_out: dict[str, tuple[str, ...]] = {}
        self._link_pairs: frozenset[tuple[str, str]] = frozenset()
        self._link_cache: dict[str, tuple[tuple[str, str], ...]] = {}       # act -> (date, repealing act), D9 (a)
        self._spent_cache: dict[str, tuple[str, str] | None] = {}          # act -> (the act it amends, its end), D9 (b)
        if not self.fused:
            return
        lf = self._optional_table(tables, DOCUMENT_LINKS, ("acting_doc_id", "affected_doc_id"), ("relationship",))
        if lf is None:
            return
        try:
            df = lf.collect()
        except pl.exceptions.PolarsError as e:
            raise PackError(f"{self.pack_dir}: the document links cannot be read ({e})") from None
        rels = df["relationship"].cast(pl.Utf8).to_list() if "relationship" in df.columns else [None] * df.height
        into: dict[str, list[str]] = defaultdict(list)
        out: dict[str, list[str]] = defaultdict(list)
        pairs: set[tuple[str, str]] = set()
        for a, x, r in zip(df["acting_doc_id"].cast(pl.Utf8).to_list(), df["affected_doc_id"].cast(pl.Utf8).to_list(),
                           rels, strict=True):
            da, dx = self.docs.get(str(a).strip()), self.docs.get(str(x).strip())
            if da is None or dx is None or da is dx or (r is not None and r not in REPEAL_LINKS):
                continue
            if (da.doc_id, dx.doc_id) not in pairs:
                pairs.add((da.doc_id, dx.doc_id))
                into[dx.doc_id].append(da.doc_id)
                out[da.doc_id].append(dx.doc_id)
        self._links_in = {x: tuple(sorted(v)) for x, v in into.items()}
        self._links_out = {a: tuple(sorted(v)) for a, v in out.items()}
        self._link_pairs = frozenset(pairs)

    def _load_articles(self, arts: pl.DataFrame) -> None:
        """Articles in a compact layout: rows sorted by (document, position); per document its row range; per
        row the article number (one object per distinct number) and whether it is in the main body; ids are
        computed from the ``<doc>::dieu-<no>`` pattern, and only the ids outside it are stored. ``article_ids``
        and ``doc_articles`` (the per-row layout's dicts, which conformance compares) are built on first use."""
        arts = arts.select(pl.col("article_id").cast(pl.Utf8), pl.col("doc_id").cast(pl.Utf8),
                           pl.col("article_no").cast(pl.Utf8), pl.col("segment").cast(pl.Utf8),
                           pl.col("position")).sort(["doc_id", "position"], maintain_order=True)
        self._art_count = arts["article_id"].n_unique()
        shared = self._shared
        self._art_no: list[str] = [shared.setdefault(s, s) for s in (str(x) for x in arts["article_no"].to_list())]
        self._art_main = bytearray(arts["segment"].eq("main").fill_null(False).to_list())
        self._art_low: dict[str, str] = {}
        for no in set(self._art_no):
            low = no.lower()
            self._art_low[no] = self._shared.setdefault(low, low)
        runs = (arts.with_row_index("row").group_by("doc_id", maintain_order=True)
                .agg(pl.col("row").min().alias("start"), pl.len().alias("n")))
        self._art_doc: dict[str, tuple[int, int]] = {
            self._doc_id_object(d): (s, s + n) for d, s, n in zip(runs["doc_id"].to_list(), runs["start"].to_list(),
                                                                  runs["n"].to_list(), strict=True)}
        odd = (arts.with_row_index("row")
               .filter(pl.col("segment").eq("main").fill_null(False)
                       & pl.col("article_id").ne(pl.col("doc_id") + pl.lit("::dieu-") + pl.col("article_no"))
                       .fill_null(True))
               .select("row", "article_id"))
        self._art_odd: dict[int, str] = dict(zip(odd["row"].to_list(), odd["article_id"].to_list(), strict=True))
        self._article_ids_cache: dict[tuple[str, str], str] | None = None
        self._doc_articles_cache: dict[str, list[tuple[str, str]]] | None = None

    def _article_id_at(self, row: int, doc_id: str) -> str:
        return self._art_odd[row] if row in self._art_odd else f"{doc_id}::dieu-{self._art_no[row]}"

    @property
    def article_ids(self) -> dict[tuple[str, str], str]:
        """(document, article number lower-cased) → article id; the first main-body article wins (the reference evaluation)."""
        if self._article_ids_cache is None:
            out: dict[tuple[str, str], str] = {}
            for doc_id, (start, end) in self._art_doc.items():
                for row in range(start, end):
                    if self._art_main[row]:
                        out.setdefault((doc_id, self._art_low[self._art_no[row]]), self._article_id_at(row, doc_id))
            self._article_ids_cache = out
        return self._article_ids_cache

    @property
    def doc_articles(self) -> dict[str, list[tuple[str, str]]]:
        """document → its main-body articles as (number, id), in position order."""
        if self._doc_articles_cache is None:
            self._doc_articles_cache = {d: pairs for d in self._art_doc if (pairs := self._main_articles(d))}
        return self._doc_articles_cache

    def _main_articles(self, doc_id: str) -> list[tuple[str, str]]:
        start, end = self._art_doc.get(doc_id, (0, 0))
        return [(self._art_no[row], self._article_id_at(row, doc_id)) for row in range(start, end) if self._art_main[row]]

    def _load_article_level(self, tables: Mapping[str, pl.DataFrame]) -> None:
        """The optional article-level files (v0.4): ``article_events`` (one row per change an amending document made
        to an article, clause or point) and ``amendment_parses`` (per amending/amended pair, whether the amending
        text was read article by article). Fused profiles only: profile ``vileon`` ignores them. A pack without them
        is answered at Layer 1 (``article_level`` False). The two come together; a bad column is a PackError.

        Memory: the file is read once; values are normalised once per distinct value (a few thousand); the events
        are then held in compact columns (:class:`_Events`) with each amended document's row range, and rows become
        Python objects only for the documents asked about. No polars frame stays: a polars query leaves memory in its
        allocator's per-thread arenas that an idle service never gets back, so each one at load costs resident memory
        for good (measured in a Linux container with 18 CPUs and the 2026-12 pack's 82,595 changes: the earlier
        frame, categorical columns and a scan per column cost 82 MiB settled over Layer 1, these columns 44 MiB).
        """
        self.article_level = False
        self._ae: _Events | None = None
        self._ae_doc: dict[str, tuple[int, int]] = {}
        self._parses: dict[str, dict[str, str]] = {}          # amended document -> amending document -> status
        self._article_stats: dict[str, Any] = {}
        self._rows_cache: dict[tuple[str, ...], list[_Row]] = {}
        self._rows_cached = 0
        if not self.fused:
            return
        ev = self._optional_table(tables, ARTICLE_EVENTS, ARTICLE_EVENT_COLUMNS, ARTICLE_EVENT_OPTIONAL)
        parses = self._optional_table(tables, AMENDMENT_PARSES, PARSE_COLUMNS)
        if ev is None and parses is None:
            return
        if ev is None or parses is None:
            missing = OPTIONAL_FILES[0] if ev is None else OPTIONAL_FILES[1]
            raise PackError(f"{self.pack_dir}: {missing} missing ({' and '.join(OPTIONAL_FILES)} come together)")
        try:
            self._build_article_level(ev, parses)
        except pl.exceptions.PolarsError as e:
            raise PackError(f"{self.pack_dir}: the article-level files cannot be read ({e})") from None

    def _build_article_level(self, ev: pl.LazyFrame, parses: pl.LazyFrame) -> None:
        raw = ev.collect()          # one read of a small file; every query below runs on this frame
        names, n_in = raw.columns, raw.height

        def counts(col: str) -> list[tuple[Any, int]]:          # (distinct value, rows)
            return raw.group_by(col).len().rows()

        maps: dict[str, dict[Any, str | None]] = {c: {v: _unit_value(v) for v, _ in counts(c)}
                                                   for c in ("article_no", "clause", "point", "acting_article_no")}
        op_counts = counts("op")
        # an operation this build does not know is a change of unknown nature: a caution, never ok or repealed
        maps["op"] = {v: (o if (o := str(v).strip().lower()) in ARTICLE_OPS else "amended") for v, _ in op_counts}
        unknown_ops = sum(n for v, n in op_counts if v is None or str(v).strip().lower() not in ARTICLE_OPS)
        date_counts = counts("effective_date")
        maps["effective_date"] = {v: (d if re.match(_ISO_DAY, d := str(v).strip()) else None)
                                  for v, _ in date_counts if v is not None}
        bad_dates = sum(n for v, n in date_counts if v is not None and maps["effective_date"][v] is None)
        # D11: the earlier of two dates the sources give a change (a date that cannot be read is none: certain from
        # ``effective_date``, as in a pack without the column)
        maps["uncertain_from"] = {v: (d if re.match(_ISO_DAY, d := str(v).strip()) else None)
                                  for v, _ in counts("uncertain_from") if v is not None} if "uncertain_from" in names \
            else {}
        methods = sorted({str(v) for v, _ in counts("method") if v is not None}) if "method" in names else []

        def mapped(col: str) -> pl.Expr:
            return pl.col(col).replace_strict(maps[col], default=None, return_dtype=pl.Utf8).alias(col)

        def flag(col: str) -> pl.Expr:
            """An optional boolean column (D1 ``attached``, ``narrowed``, D10 ``evidence_only``): the builder writes a
            boolean; any true-like spelling is read as true, a missing column or value as false."""
            if col not in names:
                return pl.lit(False).alias(col)
            return (pl.col(col).cast(pl.Utf8).str.strip_chars().str.to_lowercase().is_in(["true", "1", "t", "yes"])
                    .fill_null(False).alias(col))

        uncertain = mapped("uncertain_from") if "uncertain_from" in names else pl.lit(None, pl.Utf8).alias(
            "uncertain_from")
        df = (raw.select(pl.col("change_id").cast(pl.Utf8),
                         *[pl.col(c).cast(pl.Utf8).str.strip_chars().alias(c) for c in ("acting_doc_id", "affected_doc_id")],
                         *[mapped(c) for c in ("article_no", "clause", "point", "op", "effective_date",
                                               "acting_article_no")],
                         *[flag(c) for c in ARTICLE_EVENT_FLAGS], uncertain)
              .filter(pl.col("article_no").is_not_null() & pl.col("acting_doc_id").is_not_null()
                      & pl.col("affected_doc_id").is_not_null()))
        if df["change_id"].null_count():          # a change without an id gets one (never expected from the builder)
            df = df.with_row_index("_row").with_columns(pl.col("change_id").fill_null(
                pl.col("acting_doc_id").cast(pl.Utf8) + pl.lit(":row") + pl.col("_row").cast(pl.Utf8))).drop("_row")
        evidence = int(df["evidence_only"].sum())         # D10: evidence rows, never counted among the changes
        self._ae = self._events(df)
        del df
        kept = len(self._ae)
        for acting, affected, status in parses.select(
                pl.col("acting_doc_id").cast(pl.Utf8).str.strip_chars(),
                pl.col("affected_doc_id").cast(pl.Utf8).str.strip_chars(),
                pl.col("status").cast(pl.Utf8).str.strip_chars().str.to_lowercase()).collect().iter_rows():
            if not acting or not affected:
                continue
            per = self._parses.setdefault(self._doc_id_object(affected), {})
            acting = self._doc_id_object(acting)
            # a pair listed twice keeps the less certain status: "parsed" only when every row says so
            if per.get(acting) in (None, AE.PARSED):
                per[acting] = self._share([status or "unknown"])[0]
        self._article_stats = {"article_events": kept - evidence, "evidence_rows": evidence,
                               "amendment_parses": sum(len(v) for v in self._parses.values()),
                               "dropped_rows": n_in - kept, "bad_dates": bad_dates, "unknown_ops": unknown_ops,
                               "methods": methods}
        self.article_level = True

    def _events(self, df: pl.DataFrame) -> _Events:
        """The normalised events (``change_id`` first) as :class:`_Events`, and each amended document's row range in
        ``_ae_doc``. Rows of a document the pack does not hold are never read, so they are not kept; the others are
        grouped by that document, each document's rows in file order."""
        held = [d for d in df["affected_doc_id"].unique().to_list() if d in self.docs and d != ""]
        df = df.filter(pl.col("affected_doc_id").is_in(held)).sort("affected_doc_id", maintain_order=True,
                                                                   multithreaded=False)
        names = [c for c in df.columns if c != "change_id"]
        columns = [self._event_column(df[c], doc_ids=c in ("acting_doc_id", "affected_doc_id")) for c in names]
        events = _Events(df["change_id"].to_list(), columns)
        docs, codes = columns[names.index("affected_doc_id")]       # document id objects; one code per row
        start = 0
        for row, code in enumerate(itertools.chain(codes, (None,))):
            if row and code != codes[start]:
                self._ae_doc[docs[codes[start]]] = (start, row)
                start = row
        return events

    def _event_column(self, s: pl.Series, *, doc_ids: bool) -> tuple[list[Any], array]:
        """One column of the events as (its distinct values, one shared object each; a code per row into them). A
        document id is the pack's document's own id object when the pack holds that document."""
        distinct = s.unique(maintain_order=True).to_list()
        code_of = {v: i for i, v in enumerate(distinct)}
        codes = array(_typecode(max(len(distinct) - 1, 0)), map(code_of.__getitem__, s.to_list()))
        shared, docs = self._shared, self.docs
        values: list[Any] = []
        for v in distinct:
            if type(v) is str:
                d = docs.get(v) if doc_ids else None
                v = d.doc_id if d is not None else shared.setdefault(v, v)
            values.append(v)
        return values, codes

    def _optional_table(self, tables: Mapping[str, pl.DataFrame], name: str, required: tuple[str, ...],
                        optional: tuple[str, ...] = ()) -> pl.LazyFrame | None:
        """An optional table, lazily: from ``tables`` when it holds it (a mapping built in memory), else the pack's
        file when the manifest lists it (pack.scan_optional_table: a stray file beside the pack is never read, as it
        is never checksummed; only ``required`` and ``optional`` columns are read); None when absent. A listed file
        that is missing, cannot be read or lacks a required column is a PackError."""
        if not isinstance(tables, LazyTables) and name in tables:
            lf, present = tables[name].lazy(), set(tables[name].columns)
        else:
            scanned = scan_optional_table(self.pack_dir, name, manifest=self.manifest)
            if scanned is None:
                return None
            lf, present = scanned, set(scanned.collect_schema().names())
        missing = [c for c in required if c not in present]
        if missing:
            raise PackError(f"{self.pack_dir}: {name}.parquet lacks column(s) {', '.join(missing)}")
        return lf.select([c for c in (*required, *optional) if c in present])

    # ---------------------------------------------------------------------------------------------- loading
    @classmethod
    def load(cls, pack: str | Path | None = None, *, profile: str | None = None, verify: bool = False) -> ValidityIndex:
        """Load a pack (a path, a name in the packs directory, ``$VN_LEGAL_VALIDITY_PACK``, or the newest one).
        ``verify`` checks every file's checksum against the manifest first."""
        pack_dir = find_pack(pack)
        manifest = read_manifest(pack_dir)
        if verify:
            problems = verify_pack(pack_dir)
            if problems:
                raise PackError(f"{pack_dir}: " + "; ".join(problems))
        profile = profile or manifest.get("default_profile") or manifest["profiles"][0]
        return cls(pack_dir, manifest, LazyTables(pack_dir, cls.columns_used(manifest)), profile)

    @staticmethod
    def columns_used(manifest: dict[str, Any]) -> dict[str, list[str]]:
        """The columns the index reads from each table: no article headings; evidence only when the pack has it."""
        events = ["event_id", "source", "kind", "acting_doc_id", "affected_doc_id", "effective_date"]
        if manifest.get("evidence_included"):
            events.append("evidence")
        return {"documents": [c for c in (*DOC_COLUMNS, *META_COLUMNS) if c != "source"], "events": events,
                "articles": ["article_id", "doc_id", "article_no", "segment", "position"]}

    def info(self) -> dict[str, Any]:
        return {"name": self.name, "profile": self.profile, "profiles": self.manifest.get("profiles"),
                "documents": len(self.docs), "events": len(self.events), "articles": self._art_count,
                "snapshots": self.as_of, "data_as_of": max(self.as_of.values()) if self.as_of else None,
                "evidence_included": self.manifest.get("evidence_included", False),
                "sources": [{k: s.get(k) for k in ("name", "dataset", "version", "revision", "licence", "attribution")}
                            for s in self.manifest.get("sources", [])],
                "pack_dir": str(self.pack_dir),
                "article_level": self.article_level,
                "article_events": self._article_stats.get("article_events")}

    # ---------------------------------------------------------------------------------------------- validity
    def doc(self, doc_id: str) -> Doc | None:
        return self.docs.get(str(doc_id))

    def _require(self, doc_id: str) -> Doc:
        d = self.docs.get(str(doc_id))
        if d is None:
            raise KeyError(f"{doc_id}: not in pack {self.name}")
        return d

    def _v_end(self, d: Doc) -> str | None:
        """the reference evaluation's ``end_date`` on ViLeOn's facts: the curated expiry date wins; else a dated superseding event,
        only when all such events agree (several dates usually mean a number collision)."""
        if not d.v:
            return None
        if d.v_expiry:
            return d.v_expiry
        ends = {e.effective_date for e in self.changes_in.get(d.doc_id, ())
                if e.source == "vileon" and e.kind in SUPERSEDING and e.effective_date}
        return next(iter(ends)) if len(ends) == 1 else None

    def _b_end(self, d: Doc) -> str | None:
        """vbpl.vn's end: the record's end date when its status says it ended. Fused profiles (D9 c): a record that
        says it ended but gives no date takes the earliest dated ending event on it (:meth:`_event_end`), unless
        ViLeOn dates the end; an act stored as several documents has its date from any of its records already
        (:meth:`_build_act`)."""
        if not (d.b and d.b_status in VBPL_ENDED):
            return None
        if d.b_end:
            return d.b_end
        dates = self._own_event_ends(d)
        return dates[0] if dates else None

    def _own_event_ends(self, d: Doc) -> tuple[str, ...]:
        """D9 (c) for a document that is no act of several documents (an act's dates: :meth:`_build_act`): the dates
        of the ending events that date its vbpl.vn record's dateless end (:meth:`_event_ends`), when ViLeOn dates no
        end; empty otherwise, and always in profile vileon."""
        if not self.fused or d.b_end or not (d.b and d.b_status in VBPL_ENDED) or self.docs.get(d.doc_id) is not d \
                or self._v_end(d):
            return ()
        return self._event_ends((d,), (d.doc_id,), self._issue(d))

    def _event_ends(self, records: Iterable[Doc], own: Iterable[str], issue: str | None) -> tuple[str, ...]:
        """D9 (c): the distinct dates, oldest first, of the ending events (replaced, repealed, superseded) on
        ``records`` from an act outside ``own`` (the act's documents), dated on or before vbpl.vn's snapshot (the
        records' status is as of then) and not before the act's issue date, by an act issued after it (REAL-8).
        ViLeOn's events are left out: they speak through ViLeOn's own end (:meth:`_v_end`, when they agree). A date
        before which another act amended the act is no end either: an act is amended only while it is in force, so
        such an ending event ended a part of it, or names another act (in the 2026-12 pack: a land price table
        "replaced" in 2022 and amended each year to 2025; a circular "superseded" in 2019 and amended in 2020 and
        2024). An amendment that takes effect the same day does not count (acts often take effect together, and
        ViLeOn reads some replacements as amendments). The earliest date left is the end; dates that disagree leave a
        conflict between the earliest and the latest (an early event may have ended a part only)."""
        own = set(own)
        b_as = self.as_of.get("vbpl", self.snapshot)
        dates: set[str] = set()
        amended: list[str] = []
        for m in own:
            for e in self.changes_in.get(m, ()):
                if e.kind in AMENDING and e.effective_date and e.acting_doc_id not in own \
                        and not self._earlier_act(e.acting_doc_id, m, e.effective_date):
                    amended.append(e.effective_date)
        last_amended = max(amended, default="")
        for r in records:
            for e in self.changes_in.get(r.doc_id, ()):
                day = e.effective_date
                if e.kind not in ENDING or e.source == "vileon" or not day or day > b_as or e.acting_doc_id in own \
                        or (issue and day < issue) or day < last_amended or day in dates:
                    continue
                if not self._earlier_act(e.acting_doc_id, r.doc_id, day):
                    dates.add(day)
        return tuple(sorted(dates))

    def _m_end(self, d: Doc) -> str | None:
        m = self._meta.get(d.doc_id)
        return m.end if m is not None and m.status == "ended" else None

    def _issue(self, d: Doc) -> str | None:
        if not self.fused:
            return d.v_issue
        m = self._meta.get(d.doc_id)
        return d.v_issue or d.b_issue or (m.issue if m is not None else None)

    def _effective(self, d: Doc) -> str | None:
        if not self.fused:
            return d.v_effective
        m = self._meta.get(d.doc_id)
        return d.v_effective or d.b_effective or (m.effective if m is not None else None)

    def end_date(self, doc_id: str) -> str | None:
        """First date the document is known not to be in force (profile vileon: the reference evaluation's ``end_date``; an act
        stored as several documents: the act's)."""
        d = self.docs.get(str(doc_id))
        return None if d is None else self._end(self._facts(d))

    def _end(self, f: Doc) -> str | None:
        """:meth:`end_date` on the facts a document's validity is decided on (:meth:`_facts`)."""
        return self._v_end(f) or ((self._b_end(f) or self._m_end(f)) if self.fused else None)

    def doc_state(self, doc_id: str, on: str) -> str:
        """The document's state on ``on`` (types.State); "unknown" for a document not in the pack. ``on``: any
        date form :func:`vn_legal_validity.dates.as_date` reads (default today). In the fused profiles, every document
        of an act stored as several documents has the act's state (:meth:`_state_act`), and an in-force state is
        weighed against what the sources say beside the statuses (:meth:`_judged`, D9)."""
        on = as_date(on)
        d = self.docs.get(str(doc_id))
        if d is None:
            return "unknown"
        if not self.fused:
            return self._state_vileon(d, on)
        return self._judged(d, on)[0]

    def _base_state(self, d: Doc, on: str) -> str:
        """Fused profiles: §5.3 on the facts of ``d`` (its act's when the act is stored as several documents), a
        dateless vbpl.vn end dated by an ending event included (D9 c): the sources' statuses and dates alone."""
        act = self._act(d.doc_id)
        return self._state_fused(d, on) if act is None else self._state_act(act, on)

    def _judged(self, d: Doc, on: str) -> tuple[str, tuple[str, str, str] | None]:
        """Fused profiles: the state on ``on`` and, when D9 changed it, why, as (rule, act, date). An in-force state
        resting only on vbpl.vn's records that a vbpl.vn "Bãi bỏ" link contradicts is ``conflict`` (``("link",
        repealing act, its date)``, D9 a); an act whose content only amends an act that has ended is ``unknown`` from
        that end (``("spent", the act it amends, its end)``, D9 b). Neither ever makes a document ``ended``."""
        st = self._base_state(d, on)
        if st != "in_force":
            return st, None
        link = self._repeal_link(d, on)
        if link is not None:
            return "conflict", ("link", *link)
        spent = self._spent(d, on)
        if spent is not None:
            return "unknown", ("spent", *spent)
        return st, None

    # ---------------------------------------------------------------------------------------------- D9 (a)
    def _repeal_link(self, d: Doc, on: str) -> tuple[str, str] | None:
        """D9 (a): (repealing act, date) of the earliest document link that contradicts ``d``'s in-force state on
        ``on`` (:meth:`_link_candidates`), else None."""
        if not self._links_in:
            return None
        for day, acting in self._link_candidates(d):
            return (acting, day) if day <= on else None
        return None

    def _link_candidates(self, d: Doc) -> tuple[tuple[str, str], ...]:
        """:meth:`_find_link_candidates` for ``d``'s act, kept per act (only acts with a link get an entry)."""
        members = self._fusion_members(d.doc_id)
        if not any(m in self._links_in for m in members):
            return ()
        key = members[0]
        found = self._link_cache.get(key)
        if found is None:
            found = self._find_link_candidates(members)
            if len(self._link_cache) >= DOCLEVEL_CACHE:
                self._link_cache.clear()          # bounded; a dict clear is atomic, so threads may share the index
            self._link_cache[key] = found
        return found

    def _find_link_candidates(self, members: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
        """(date, repealing act) of each act whose document link would contradict an in-force state of the act of
        ``members``, oldest first (D9 a). The state must rest only on vbpl.vn's records: the record that speaks for
        vbpl.vn says the act is wholly in force ("Còn hiệu lực"), ViLeOn is silent or says "unknown" and dates no
        end, and no in-force status of ViLeOn's or claim of an adopter's was made at or after the link's date. A link
        counts from its acting act's effective date, when that date is not before the document's issue date, that act
        was in force on that date by its own sources (no link of its own decides that), was issued after the document
        (REAL-8), and makes no event on this act: such
        an event says what the link means (an amendment: a partial repeal), except a replacement the build turned
        into a partial change because the record says in force, which a link of the same pair stands beside."""
        f = self._facts(self.docs[members[0]])
        if not (f.b and f.b_status in VBPL_WHOLLY_IN_FORCE) or self._v_end(f):
            return ()
        v_claim = f.v and (f.validity in IN_FORCE_AT_SNAPSHOT or f.validity == "not_yet_effective")
        if f.v and f.validity != "unknown" and not v_claim:
            return ()
        v_as = self.as_of.get("vileon", self.snapshot)
        m = self._meta.get(f.doc_id)
        m_as = m.as_of if m is not None and m.status in ("in_force", "partly_ended", "not_yet_effective") else None
        issued = self._issue(f) or ""
        group = set(members)
        best: dict[str, str] = {}
        for x in members:
            for a in self._links_in.get(x, ()):
                if a in group:
                    continue
                day = self._effective(self._facts(self.docs[a]))
                # a repeal never takes effect before the act is issued: such a link names another act of the number
                if day is None or day < issued or (v_claim and v_as >= day) or (m_as is not None and m_as >= day):
                    continue
                if self._earlier_act(a, x, day) or self._explained(members, a) \
                        or self._base_state(self.docs[a], day) != "in_force":
                    continue
                key = self._act_id(a)
                if key not in best or day < best[key]:
                    best[key] = day
        return tuple(sorted((day, a) for a, day in best.items()))

    def _explained(self, members: tuple[str, ...], acting: str) -> bool:
        """Whether an act (``acting``'s) makes an event on the act of ``members`` that is not a link's own pair (a
        pair with a link holds an event only when the build made a replacement a partial change, D9 a)."""
        own = set(self._fusion_members(acting))
        return any(e.acting_doc_id in own and (e.acting_doc_id, x) not in self._link_pairs
                   for x in members for e in self.changes_in.get(x, ()))

    # ---------------------------------------------------------------------------------------------- D9 (b)
    def _spent(self, d: Doc, on: str) -> tuple[str, str] | None:
        """D9 (b): (the act ``d``'s act only amends, its end) when that act has ended by ``on`` (:meth:`_amends_only`),
        else None."""
        info = self._amends_only(d)
        if info is None or info[1] > on:
            return None
        return info if self._base_state(self.docs[info[0]], on) == "ended" else None

    def _amends_only(self, d: Doc) -> tuple[str, str] | None:
        """:meth:`_find_amends_only` for ``d``'s act, kept per act (only acts that make events get an entry)."""
        members = self._fusion_members(d.doc_id)
        if not any(self.changes_out.get(m) for m in members):
            return None
        key = members[0]
        if key in self._spent_cache:
            return self._spent_cache[key]
        info = self._find_amends_only(members)
        if len(self._spent_cache) >= DOCLEVEL_CACHE:
            self._spent_cache.clear()
        self._spent_cache[key] = info
        return info

    def _find_amends_only(self, members: tuple[str, ...]) -> tuple[str, str] | None:
        """D9 (b): (X, X's end) when the act of ``members`` records nothing but amendments of one act X (every event it
        makes on another act amends X, and it links no other act), a title of its says it amends X (an amending word,
        then X's number first), X has a dated end, and no source affirms the act in force after that end: ViLeOn's
        explicit in-force status or an adopter's in-force claim made after it, a dated end of the act's own after it,
        or another act's change to it dated after it. Else None (also when one of its amendments of X is dated after
        X's end: the data disagree with themselves). A link recorded the wrong way round (REAL-8) is not its content."""
        group = set(members)
        target, dates = None, []
        for m in members:
            for e in self.changes_out.get(m, ()):
                if e.affected_doc_id in group or self._earlier_act(m, e.affected_doc_id, e.effective_date):
                    continue
                x = self._act_id(e.affected_doc_id)
                if e.kind not in AMENDING or (target is not None and x != target):
                    return None
                target = x
                dates.append(e.effective_date)
        if target is None or any(x not in group and self._act_id(x) != target
                                 for m in members for x in self._links_out.get(m, ())):
            return None
        if not self._title_amends(members, self._fusion_members(target)):
            return None
        end = self.end_date(target)
        if end is None or any(day and day > end for day in dates):
            return None
        f = self._facts(self.docs[members[0]])
        if f.v and f.validity in IN_FORCE_AT_SNAPSHOT and f.validity != "presumed_in_force_amended" \
                and self.as_of.get("vileon", self.snapshot) > end:
            return None
        meta = self._meta.get(f.doc_id)
        if meta is not None and meta.status in ("in_force", "partly_ended") and meta.as_of > end:
            return None
        own = self._end(f)
        if own is not None and own > end:
            return None
        if any(e.effective_date and e.effective_date > end and e.acting_doc_id not in group
               for m in members for e in self.changes_in.get(m, ())):
            return None
        return target, end

    def _title_amends(self, members: tuple[str, ...], targets: tuple[str, ...]) -> bool:
        """Whether a title of the act of ``members`` says it amends the act of ``targets``: an amending word ("sửa
        đổi", "bổ sung"), and the first document number after it is that act's ("Đ" and "Ð" alike); when the title
        gives that number's issue date ("… số 3/2008/QĐ-UBND ngày 15/01/2008"), it is the act's: local numbers are
        reused, and a link between two provinces' acts of one number is the data's error (in the 2026-12 pack: one
        province's decision linked as amending another's)."""
        keys = {k for t in targets for k in (self.docs[t].number_key, self.docs[t].vbpl_key) if k}
        issued = {day for t in targets for day in (self.docs[t].v_issue, self.docs[t].b_issue) if day}
        for m in members:
            title = V.nfc(self.docs[m].title or "").replace("Ð", "Đ").replace("ð", "đ")
            verb = _AMENDS_WORD.search(title)
            num = _NUM_IN_TEXT.search(title, verb.end()) if verb is not None else None
            if num is None or V.docnum_key(num.group(1)) not in keys:
                continue
            dated = _TITLE_DATE.match(title, num.end())
            day = V.mkdate(*dated.groups()) if dated is not None else None
            if day is None or day in issued:
                return True
        return False

    # ---------------------------------------------------------------------------------------------- acts
    def _act(self, doc_id: str) -> _Act | None:
        """The act ``doc_id`` belongs to, when that act is stored as several documents (fused profiles; docs/design.md
        §11.7): the builder's act group (:meth:`act_group`) whose key is a document number. None otherwise: profile
        vileon, a document of its own, and a group keyed by a placeholder ("KHONGSO": documents without a number that
        only share their issue day are not one act)."""
        if not self.fused:
            return None
        gid = self._groups.of.get(doc_id)
        if gid is None:
            return None
        if gid not in self._acts:        # built once per act (a race builds it twice, the same way)
            key = gid[2:].split("|", 1)[0]
            self._acts[gid] = self._build_act(self._groups.members[gid]) if _ACT_KEY.search(key) else None
        return self._acts[gid]

    def _build_act(self, members: tuple[str, ...]) -> _Act | None:
        """The act's facts as one document. ViLeOn's: its ViLeOn document (when it has several, the first with a
        validity, then the smallest id). vbpl.vn's: the record :meth:`_record_rank` puts first. When vbpl.vn lists one
        act twice and one record says it ended while another says it is in force, ViLeOn's explicit claim decides, and
        without one the ended record speaks: the in-force record is a copy vbpl.vn did not update (in the 2026-12 pack
        ViLeOn sides with the ended record in 91 of the 93 such acts it makes an explicit claim on, with the same date in
        67). The canonical document: the ViLeOn one, else that record. Dates: ViLeOn's, else that record's (its
        effective date, else the earliest its other records give); a record that speaks for an end without a date
        takes the earliest dated ending event on any of the act's records (D9 c, :meth:`_event_end`), unless ViLeOn
        dates the end. Two acts sharing a number and a day never reach here: the groups (:meth:`_act_groups`) keep
        apart the documents whose titles name two acts (:func:`_two_acts`), so the titles are not compared again
        (DOC-4: that comparison was most of a cold ``state`` of an act's document)."""
        ds = [self.docs[m] for m in members if m in self.docs]
        vdocs = [d for d in ds if d.v]
        vdoc = min(vdocs, key=lambda d: (d.validity == "unknown", len(d.doc_id), d.doc_id)) if vdocs else None
        records = [d for d in ds if d.b]
        live = [d for d in records if d.b_status in VBPL_IN_FORCE]
        if vdoc is not None and live and vdoc.validity in IN_FORCE_AT_SNAPSHOT \
                and vdoc.validity != "presumed_in_force_amended" and not self._v_end(vdoc):
            # ViLeOn's explicit in-force claim sides with the in-force records: an end another record gives by ViLeOn's
            # snapshot is the copy's (2 of the 93 acts above; in both nothing in the texts ends the act)
            v_as = self.as_of.get("vileon", self.snapshot)
            records = [d for d in records if not (d.b_status in VBPL_ENDED and (d.b_end or "") <= v_as)]
        rep = min(records, key=self._record_rank) if records else None
        canon = vdoc or rep
        if canon is None or len(ds) < 2:      # every member has an issue date from a source; kept for safety
            return None
        others = sorted((d for d in ds if d is not canon), key=lambda d: (len(d.doc_id), d.doc_id))
        b_eff = None
        if rep is not None:
            b_eff = rep.b_effective or min((d.b_effective for d in records if d.b_effective), default=None)
        doc = Doc(doc_id=canon.doc_id, number=canon.number, number_key=canon.number_key, vbpl_key=canon.vbpl_key,
                  doc_type=canon.doc_type, title=canon.title, title_core=canon.title_core,
                  issuer=next((d.issuer for d in (canon, *others) if d.issuer), None),
                  scope=next((d.scope for d in (canon, *others) if d.scope), None),
                  v=vdoc is not None, v_issue=vdoc.v_issue if vdoc else None,
                  v_effective=vdoc.v_effective if vdoc else None, v_expiry=vdoc.v_expiry if vdoc else None,
                  validity=vdoc.validity if vdoc else canon.validity,
                  status_text_conflict=vdoc.status_text_conflict if vdoc else False,
                  b=rep is not None, b_issue=rep.b_issue if rep else None, b_effective=b_eff,
                  b_end=rep.b_end if rep else None, b_status=rep.b_status if rep else None)
        dated: tuple[str, ...] = ()
        if rep is not None and rep.b_status in VBPL_ENDED and not rep.b_end and not self._v_end(doc):
            dated = self._event_ends([d for d in ds if d.b], members, self._issue(doc))
            if dated:
                doc = dataclasses.replace(doc, b_end=dated[0])
        ends = tuple(sorted({d.b_end for d in records if d.b_status in VBPL_ENDED and d.b_end} | set(dated)))
        split = (not any(d.b_status in VBPL_ENDED for d in records)
                 and any(d.b_status in VBPL_SUSPENDED for d in records)
                 and any(d.b_status in VBPL_IN_FORCE for d in records))
        ids = (canon.doc_id, *(d.doc_id for d in others))
        first_amend = min((e.effective_date for m in ids for e in self.changes_in.get(m, ())
                           if e.kind in AMENDING and e.effective_date and e.acting_doc_id not in ids), default=None)
        return _Act(ids, doc, ends, split, any(self._partial_status(d) for d in ds), first_amend)

    def _record_rank(self, d: Doc) -> tuple[int, str, int, int, str]:
        """Which vbpl.vn record speaks for an act vbpl.vn lists more than once: an end first (the earliest dated one,
        then one without a date), then a suspension, a partial status, in force, not yet in force, anything else; then
        the record with the most links (amending and replacing events), then the smallest id."""
        s = d.b_status
        rank = (0 if s in VBPL_ENDED else 1 if s in VBPL_SUSPENDED else 2 if s in VBPL_PARTIAL
                else 3 if s in VBPL_IN_FORCE else 4 if s in VBPL_NOT_YET else 5)
        links = len(self.changes_in.get(d.doc_id, ())) + len(self.changes_out.get(d.doc_id, ()))
        return rank, (d.b_end or "9999-12-31") if rank == 0 else "", -links, len(d.doc_id), d.doc_id

    def _facts(self, d: Doc) -> Doc:
        """The facts a document's validity is decided on: its act's when the act is stored as several documents."""
        act = self._act(d.doc_id) if self.fused else None
        return d if act is None else act.doc

    def _act_id(self, doc_id: str) -> str:
        """The canonical document of ``doc_id``'s act (fused profiles), else ``doc_id``."""
        act = self._act(doc_id) if self.fused else None
        return doc_id if act is None else act.members[0]

    def _fusion_members(self, doc_id: str) -> tuple[str, ...]:
        """The documents of ``doc_id``'s act, canonical first (fused profiles), else ``(doc_id,)``."""
        act = self._act(doc_id) if self.fused else None
        return (doc_id,) if act is None else act.members

    def _state_act(self, act: _Act, on: str) -> str:
        """§5.3 on the act's facts as one document, with one difference: vbpl.vn's in-force status of an act it lists
        more than once is a presumption, like ViLeOn's ``presumed_in_force_amended``: it loses to a dated end ViLeOn
        gives instead of making a conflict (vbpl.vn's copies keep the status they were made with: in the 21 such acts of
        the 2026-12 pack whose records all say in force while ViLeOn gives a dated end, nothing contradicts ViLeOn's end,
        17 name the replacing act and the texts confirm it where checked). Then what its several vbpl.vn records add,
        as §5.3's conflicts would: a
        suspension against an in-force status (nothing decides between them) from vbpl.vn's snapshot on, and the
        dates between dated ends that disagree (ViLeOn's and the records', row 17)."""
        d = act.doc
        v_end = self._v_end(d)
        if v_end and on >= v_end and d.b_status in VBPL_IN_FORCE:
            d = dataclasses.replace(d, b_status=None)
        st = self._state_fused(d, on)
        if st in ("not_issued", "forthcoming", "conflict"):
            return st
        if act.b_split and on >= self.as_of.get("vbpl", self.snapshot):
            return "conflict"
        ends = sorted({x for x in (v_end, *act.b_ends) if x})
        if len(ends) > 1 and ends[0] <= on < ends[-1]:
            return "conflict"
        return st

    def _state_fused(self, d: Doc, on: str) -> str:
        """§5.3 for ViLeOn and vbpl, then the adopter's metadata on top (docs/metadata-source.md): it fills what the
        other sources cannot tell; a newer end beats an older in-force claim; an end contradicted by an explicit
        in-force claim made at or after it, either way round, is ``conflict``; a presumption never beats an
        explicit status; a conflict is never resolved silently. Without metadata this is :meth:`_state_vb`."""
        base = self._state_vb(d, on)
        m = self._meta.get(d.doc_id)
        return base if m is None else self._with_meta(d, m, on, base)

    def _meta_state(self, d: Doc, m: Meta, on: str) -> str:
        """The adopter's facts alone on ``on`` (with the combined issue and effective dates)."""
        start = self._effective(d) or self._issue(d)
        if m.status == "ended":
            if m.end:
                return "ended" if on >= m.end else ("in_force" if start else "unknown")
            return "ended" if on >= m.as_of else "unknown"
        if m.status == "suspended":
            return "suspended" if on >= m.as_of else "unknown"
        if m.status in ("in_force", "partly_ended"):
            return "in_force" if (start or on >= m.as_of) else "unknown"
        if m.status == "not_yet_effective":
            eff = self._effective(d)
            return "in_force" if eff and on >= eff else "unknown"
        return "unknown"

    def _explicit_live_as_of(self, d: Doc) -> list[str]:
        """Snapshots at which ViLeOn or vbpl explicitly said "in force" (ViLeOn's presumption is not a claim)."""
        out = []
        if d.v and d.validity in IN_FORCE_AT_SNAPSHOT and d.validity != "presumed_in_force_amended":
            out.append(self.as_of.get("vileon", self.snapshot))
        if d.b and d.b_status in VBPL_IN_FORCE:
            out.append(self.as_of.get("vbpl", self.snapshot))
        return out

    def _base_end(self, d: Doc, on: str) -> str | None:
        """The earliest end on or before ``on`` that ViLeOn or vbpl gives (a dateless one counts from its snapshot)."""
        v_as, b_as = self.as_of.get("vileon", self.snapshot), self.as_of.get("vbpl", self.snapshot)
        ends = [e for e in (self._v_end(d), self._b_end(d)) if e and e <= on]
        if d.v and (d.validity in ENDED_AT_SNAPSHOT or d.validity == "not_applicable") and not self._v_end(d) \
                and on >= v_as:
            ends.append(v_as)
        if d.b and (d.b_status in VBPL_SUSPENDED or (d.b_status in VBPL_ENDED and not d.b_end)) and on >= b_as:
            ends.append(b_as)
        return min(ends) if ends else None

    def _with_meta(self, d: Doc, m: Meta, on: str, base: str) -> str:
        if base in ("not_issued", "forthcoming"):
            return base                     # dates: ViLeOn, then vbpl, then the metadata (gaps only)
        mine = self._meta_state(d, m, on)
        if mine in ("unknown", base):
            return base
        if base == "unknown":
            return mine                     # fills what the other sources cannot tell
        if base == "conflict":
            return "conflict"               # never resolved silently
        out = ("ended", "suspended")
        if mine in out and base == "in_force":
            m_end = m.end if (m.status == "ended" and m.end) else m.as_of
            return "conflict" if any(as_of >= m_end for as_of in self._explicit_live_as_of(d)) else mine
        if mine == "in_force" and base in out:
            base_end = self._base_end(d, on)
            explicit = m.status in ("in_force", "partly_ended")
            return "conflict" if explicit and base_end is not None and m.as_of >= base_end else base
        if mine in out and base in out:     # both out of force: the newer snapshot says which
            olds = [self.as_of.get(s, self.snapshot) for s, has in (("vileon", d.v), ("vbpl", d.b)) if has]
            return mine if m.as_of >= max(olds, default="") else base
        return "conflict"

    def _state_vileon(self, d: Doc, on: str) -> str:
        # the reference evaluation's LegalKG.doc_state, verbatim
        if d.v_issue and on < d.v_issue:
            return "not_issued"
        if d.v_effective and on < d.v_effective:
            return "forthcoming"
        start = d.v_effective or d.v_issue
        end = self._v_end(d)
        status_in_force = d.validity in IN_FORCE_AT_SNAPSHOT
        if end and on >= end:
            return "conflict" if status_in_force else "ended"
        if status_in_force:
            return "in_force" if (start or on >= self.snapshot) else "unknown"
        if d.validity in ENDED_AT_SNAPSHOT or d.validity == "not_applicable":
            if end:
                return "in_force" if start else "unknown"
            return "ended" if on >= self.snapshot else "unknown"
        if d.validity == "not_yet_effective":
            return "in_force" if d.v_effective and on >= d.v_effective else "unknown"
        if end:  # unknown validity, replaced or repealed at a known later date: in force until then
            return "in_force" if start else "unknown"
        return "unknown"

    def _state_vb(self, d: Doc, on: str) -> str:
        """docs/design.md §5.3. Without vbpl facts every branch reduces to :meth:`_state_vileon`."""
        v_as, b_as = self.as_of.get("vileon", self.snapshot), self.as_of.get("vbpl", self.snapshot)
        issue, eff = self._issue(d), self._effective(d)
        if issue and on < issue:                                               # row 1
            return "not_issued"
        if eff and on < eff:                                                   # row 2
            return "forthcoming"
        start = eff or issue
        v_end = self._v_end(d)
        b_end = self._b_end(d)
        v_live = d.v and d.validity in IN_FORCE_AT_SNAPSHOT          # ViLeOn's status, presumption included
        v_explicit = v_live and d.validity != "presumed_in_force_amended"
        v_ended_status = d.v and (d.validity in ENDED_AT_SNAPSHOT or d.validity == "not_applicable")
        b_ended_status = d.b and d.b_status in VBPL_ENDED
        b_susp = d.b and d.b_status in VBPL_SUSPENDED
        b_live = d.b and d.b_status in VBPL_IN_FORCE
        # the two sources' dated ends disagree, and the date falls between them                          row 17
        if v_end and b_end and v_end != b_end and min(v_end, b_end) <= on < max(v_end, b_end):
            return "conflict"
        # so do the ending events that date a record's dateless end (D9 c)
        if b_ended_status and not d.b_end and (dates := self._own_event_ends(d)) and dates[0] <= on < dates[-1]:
            return "conflict"
        ev = v_end if v_end and on >= v_end else (v_as if v_ended_status and not v_end and on >= v_as else None)
        eb = b_end if b_end and on >= b_end else (
            b_as if ((b_ended_status and not b_end) or b_susp) and on >= b_as else None)
        if ev or eb:
            # ViLeOn's own status against its own dated end (the reference evaluation's conflict); a presumption loses when
            # vbpl corroborates the end                                                                 rows 6, 14
            if ev and v_end and v_live and (v_explicit or not eb):
                return "conflict"
            # an explicit in-force claim made at or after the other source's end                         rows 3, 5, 9b
            if eb and v_explicit and v_as >= eb:
                return "conflict"
            if ev and b_live and b_as >= ev:
                return "conflict"
            if eb and b_susp and not ev:                                       # row 9
                return "suspended"
            return "ended"                                                     # rows 4, 6, 7, 8, 16
        if v_live:
            return "in_force" if (start or on >= v_as) else "unknown"
        if b_live:                                                             # rows 10, 11
            return "in_force" if (start or on >= b_as) else "unknown"
        if v_ended_status or b_ended_status or b_susp:
            if v_end or b_end:
                return "in_force" if start else "unknown"
            return "unknown"                                                   # rows 8, 9, 16 before the snapshot
        if (d.v and d.validity == "not_yet_effective") or (d.b and d.b_status in VBPL_NOT_YET):   # row 15
            return "in_force" if eff and on >= eff else "unknown"
        if v_end or b_end:                                                     # row 12
            return "in_force" if start else "unknown"
        return "unknown"                                                       # row 13

    def in_force(self, doc_id: str, on: str) -> bool | None:
        """True, False, or None when the data cannot tell (the reference evaluation's ``in_force``; suspended is False)."""
        state = self.doc_state(doc_id, on)
        if state == "in_force":
            return True
        if state in ("not_issued", "forthcoming", "ended", "suspended"):
            return False
        return None

    def _partial(self, d: Doc, on: str) -> bool:
        """Partly changed by ``on``: its own status says so, or an amending event took effect. An act stored as several
        documents: any of its documents (an event from the act itself is source noise)."""
        act = self._act(d.doc_id) if self.fused else None
        if act is not None:         # its documents' statuses and earliest amendment, read once (:meth:`_build_act`)
            return act.partial or (act.first_amend is not None and act.first_amend <= on)
        if self._partial_status(d):
            return True
        return any(e.kind in AMENDING and e.effective_date and e.effective_date <= on
                   for e in self.changes_in.get(d.doc_id, ()))

    # ---------------------------------------------------------------------------------------------- successors
    def _successor_walk(self, doc_id: str, max_hops: int = 5) -> list[tuple[str, str, int, str | None]]:
        """Replacements followed forward (the reference evaluation's ``successors``). Fused profiles: an act stored as several
        documents is walked from all of them, and a successor act is named once, by its canonical document."""
        out: list[tuple[str, str, int, str | None]] = []
        start = self._fusion_members(str(doc_id))
        seen = {self._act_id(x) for x in start}
        frontier = list(start)
        for hop in range(1, max_hops + 1):
            nxt: list[str] = []
            for d in frontier:
                for e in self.changes_in.get(d, ()):
                    if e.kind not in self._superseding:
                        continue
                    s = self._act_id(e.acting_doc_id)
                    if s in seen:
                        continue
                    seen.add(s)
                    out.append((s, e.kind, hop, e.effective_date))
                    if e.kind == "replaced":
                        nxt.extend(self._fusion_members(s))
            frontier = nxt
            if not frontier:
                break
        return out

    def successor_tuples(self, doc_id: str, *, max_hops: int = 5) -> list[tuple[str, str, int]]:
        """(doc_id, kind, hops), the reference evaluation's ``successors`` format: replacements followed forward."""
        return [(s, k, h) for s, k, h, _ in self._successor_walk(doc_id, max_hops)]

    def successors(self, doc_id: str, *, on: str | None = None) -> list[Successor]:
        """Every document that replaced or repealed ``doc_id`` (replacements followed forward). ``on`` is accepted
        for the protocol; which successor is in force on a date is :meth:`current_successors`. KeyError when the
        document is not in the pack."""
        self._require(doc_id)
        return [Successor(s, k, h, eff, self.docs[s].label if s in self.docs else s)
                for s, k, h, eff in self._successor_walk(doc_id)]

    def current_successors(self, doc_id: str, on: str | None = None) -> list[str]:
        """Successors through ``replaced`` events in force on ``on`` (default: the ViLeOn snapshot); when none is,
        the last replacements in the chain (the reference evaluation's ``current_successors``)."""
        on = as_date(on) if on else self.snapshot
        chain = [(s, h) for s, k, h in self.successor_tuples(doc_id) if k == "replaced"]
        current = [s for s, _ in chain if self.in_force(s, on)]
        if current:
            return current
        if not chain:
            return []
        last = max(h for _, h in chain)
        return [s for s, h in chain if h == last]

    def predecessors(self, doc_id: str) -> list[Event]:
        """The superseding events the document made. Fused profiles, an act stored as several documents: those of all
        its documents, one per (replaced act, kind)."""
        act = self._act(str(doc_id)) if self.fused else None
        if act is None:
            return [e for e in self.changes_out.get(str(doc_id), ()) if e.kind in self._superseding]
        out, seen = [], set()
        for m in act.members:
            for e in self.changes_out.get(m, ()):
                key = (self._act_id(e.affected_doc_id), e.kind)
                if e.kind in self._superseding and e.affected_doc_id not in act.members and key not in seen:
                    seen.add(key)
                    out.append(e)
        return out

    def _act_events(self, act: _Act, kinds: tuple[str, ...]) -> list[Event]:
        """The events of ``kinds`` on an act's documents, one per acting act (ViLeOn's event first, then a dated one,
        then the earliest), oldest first; an event from the act itself is source noise and left out."""
        best: dict[str | None, Event] = {}
        for m in act.members:
            for e in self.changes_in.get(m, ()):
                if e.kind not in kinds or e.acting_doc_id in act.members:
                    continue
                key = self._act_id(e.acting_doc_id)
                cur = best.get(key)
                if cur is None or _event_rank(e) < _event_rank(cur):
                    best[key] = e
        return sorted(best.values(), key=lambda e: (e.effective_date or "9999", e.acting_doc_id or "", e.kind))

    def amendments(self, doc_id: str, *, after: str | None = None, until: str | None = None) -> list[Event]:
        """Amending events (the reference evaluation's ``amendments``), oldest first; an act stored as several documents (fused
        profiles): those of all its documents, one per amending act. KeyError when the document is not in the pack."""
        self._require(doc_id)
        after, until = (as_date(after) if after else None), (as_date(until) if until else None)
        act = self._act(str(doc_id)) if self.fused else None
        evs = [e for e in self.changes_in.get(str(doc_id), ()) if e.kind in AMENDING] if act is None \
            else self._act_events(act, AMENDING)
        if after:
            evs = [e for e in evs if e.effective_date and e.effective_date > after]
        if until:
            evs = [e for e in evs if e.effective_date and e.effective_date <= until]
        return evs

    def changes_since(self, since: str, *, until: str | None = None) -> list[Event]:
        """Change events effective in [since, until], oldest first (cache invalidation, answer-bank audits)."""
        since, until = as_date(since), (as_date(until) if until else "9999-12-31")
        evs = [e for e in self.events if e.effective_date and since <= e.effective_date <= until]
        return sorted(evs, key=lambda e: (e.effective_date, e.affected_doc_id, e.kind, e.acting_doc_id or ""))

    # ---------------------------------------------------------------------------------------------- text
    def validity_text(self, doc_id: str, on: str) -> str:
        """One line in Vietnamese: the document's validity on ``on``, with its dates and successors."""
        on = as_date(on)
        d = self.docs.get(str(doc_id))
        if d is None:
            return "không có trong dữ liệu"
        f = self._facts(d)              # an act stored as several documents: the act's facts
        state, note = self._judged(d, on) if self.fused else (self._state_vileon(d, on), None)
        return self._text(d, f, on, state, note, self._end(f), self.fused and state == "in_force" and self._partial(d, on),
                          self._successor_walk(d.doc_id))

    def _text(self, d: Doc, f: Doc, on: str, state: str, note: tuple[str, str, str] | None, end: str | None,
              partial: bool, walk: list[tuple[str, str, int, str | None]]) -> str:
        """:meth:`validity_text` from what :meth:`state` computes once: ``f`` the facts, ``note`` why D9 changed the
        state (:meth:`_judged`), ``partial`` the fused profiles' partial flag, ``walk`` the successors."""
        parts = [f"{STATE_VI[state]} tại ngày {on}"]
        issue = self._issue(f)
        if state == "not_issued" and issue:
            parts.append(f"ban hành ngày {issue}")
        start = self._effective(f) or issue
        if start:
            parts.append(f"hiệu lực từ {start}")
        if end:
            parts.append(f"hết hiệu lực từ {end}")
        if self.fused and partial:
            parts.append("đã được sửa đổi, bổ sung hoặc bãi bỏ một phần")
        direct = [(s, k) for s, k, h, _ in walk if h == 1 and s in self.docs]
        if direct:
            parts.append("; ".join(f"{VERBS[k]} {self.docs[s].label}" for s, k in direct))
        if self.fused and state == "conflict":
            parts.append(self._conflict_detail(d, note))
        if note is not None and note[0] == "spent":          # D9 (b)
            parts.append(SPENT_NOTE.format(act=self.short_label(note[1]), day=note[2]))
        if self.fused and not f.v and f.b:
            parts.append(f"nguồn: vbpl.vn, dữ liệu đến {self.as_of.get('vbpl')}")
        if self.fused and not f.v and not f.b and f.doc_id in self._meta:
            parts.append(f"nguồn: {META_LABEL}, dữ liệu đến {self._meta[f.doc_id].as_of}")
        return "; ".join(parts)

    def _records(self, d: Doc) -> list[Doc]:
        """The documents carrying the vbpl.vn facts behind ``d``'s state: its act's records, the one that speaks for
        vbpl.vn first, when the act is stored as several documents; else ``d`` when vbpl.vn lists it."""
        act = self._act(d.doc_id) if self.fused else None
        if act is None:
            return [d] if d.b else []
        return sorted((self.docs[m] for m in act.members if self.docs[m].b), key=self._record_rank)

    def _conflict_detail(self, d: Doc, note: tuple[str, str, str] | None = None) -> str:
        """What the sources say that disagrees; a document link that made the conflict (D9 a) is named last."""
        f = self._facts(d)
        bits = []
        if f.v:
            v_end = self._v_end(f)
            bits.append(f"ViLeOn: {f.validity}" + (f", hết hiệu lực từ {v_end}" if v_end else ""))
        records = self._records(d)
        if records:
            said = dict.fromkeys(f"{r.b_status or 'không rõ'}" + (f", hết hiệu lực từ {r.b_end}" if r.b_end else "")
                                 for r in records)
            bits.append(("vbpl.vn" if len(records) == 1 else f"vbpl.vn ({len(records)} bản ghi)") + ": "
                        + "; ".join(said))
        m = self._meta.get(f.doc_id)
        if m is not None:
            bits.append(f"{META_LABEL} ({m.as_of}): {m.status}" + (f", hết hiệu lực từ {m.end}" if m.end else ""))
        if note is not None and note[0] == "link":
            bits.append(LINK_NOTE.format(act=self.short_label(note[1]), day=note[2]))
        return "các nguồn ghi khác nhau (" + "; ".join(bits) + ")"

    def badge(self, doc_id: str, on: str) -> str:
        """``[Hiệu lực tại <date>: <validity_text>]`` (the reference evaluation's ``tools._validity_badge``)."""
        on = as_date(on)
        return f"[Hiệu lực tại {on}: {self.validity_text(doc_id, on)}]"

    def _sources(self, d: Doc, note: tuple[str, str, str] | None = None) -> tuple[Source, ...]:
        """The facts behind the state. An act stored as several documents: ViLeOn's, the superseding events of all
        its documents (one per acting act) and every vbpl.vn record's status and end date (each value once). A
        document link that made the state a conflict (``note``, D9 a): vbpl.vn's relationship, naming its act."""
        v_as, b_as = self.as_of.get("vileon"), self.as_of.get("vbpl")
        act = self._act(d.doc_id) if self.fused else None
        f = d if act is None else act.doc
        out: list[Source] = []
        if f.v:
            out.append(Source("vileon", "validity", f.validity, v_as))
            if f.v_expiry:
                out.append(Source("vileon", "expiry_date", f.v_expiry, v_as))
        evs = self.changes_in.get(d.doc_id, ())[:6] if act is None else self._act_events(act, self._superseding)[:6]
        for e in evs:
            if e.kind in self._superseding:
                s = self._act_id(e.acting_doc_id) if act is not None else e.acting_doc_id
                label = self.docs[s].label if s in self.docs else s
                out.append(Source(e.source, f"event:{e.kind}", label, self.as_of.get(e.source), e.event_id,
                                  e.evidence))
        said: set[tuple[str, str | None]] = set()
        for r in self._records(d):
            for fld, value in (("status", r.b_status), ("end_date", r.b_end)):
                if (fld == "status" or value) and (fld, value) not in said:
                    said.add((fld, value))
                    out.append(Source("vbpl", fld, value, b_as))
        if note is not None and note[0] == "link":
            out.append(Source("vbpl", f"relationship:{REPEAL_LINKS[0]}", self.docs[note[1]].label, b_as))
        m = self._meta.get(f.doc_id)
        if m is not None:
            out.append(Source("metadata", "status", m.status, m.as_of, m.meta_id))
            if m.end:
                out.append(Source("metadata", "end_date", m.end, m.as_of, m.meta_id))
        return tuple(out)

    def state(self, doc_id: str, on: str | None = None) -> Validity:
        """Everything about the document's validity on ``on`` (default today). KeyError when not in the pack. In the
        fused profiles a document of an act stored as several documents gets the act's validity, labelled as the act's
        canonical document (its ``doc_id`` stays the one asked)."""
        on = as_date(on)
        d = self._require(doc_id)
        f = self._facts(d)
        st, note = self._judged(d, on) if self.fused else (self._state_vileon(d, on), None)
        issue = self._issue(f)
        sources = self._sources(d, note)
        used = {s.source for s in sources if s.source in self.as_of}
        data_as_of = max((self.as_of[s] for s in used), default=self.snapshot)
        end, partial, walk = self._end(f), st == "in_force" and self._partial(d, on), self._successor_walk(d.doc_id)
        return Validity(doc_id=d.doc_id, label=f.label, on=on, state=st, start=self._effective(f) or issue,
                        end=end, partial=partial,
                        successors=tuple(Successor(s, k, h, eff, self.docs[s].label if s in self.docs else s)
                                         for s, k, h, eff in walk), sources=sources, pack=self.name,
                        data_as_of=data_as_of, stale_data=on > add_days(data_as_of, STALE_AFTER_DAYS),
                        text=self._text(d, f, on, st, note, end, partial, walk), issued=issue)

    def timeline(self, doc_id: str) -> list[Segment]:
        """The document's validity as segments (docs/design.md §12.2): the maximal spans ``[valid_from, valid_to)`` in
        which ``state(doc_id, d).state`` and ``.partial`` do not change, from OPEN_START to OPEN_END without a gap.
        KeyError when not in the pack, as :meth:`state`. The rules are never restated: the rules compare a date only
        with dates the data give, so the state can change only on such a date or the day after it; each of those days
        is a probe, and a segment holds what :meth:`state` computes on its first probe."""
        d = self._require(doc_id)
        days = self._state_dates(d)
        if self.fused:      # D9 reads two more: a repealing act's date (_repeal_link), an amended act's end (_spent)
            days.update(day for day, _ in self._link_candidates(d))
            spent = self._amends_only(d)
            if spent is not None:       # the end of the act it only amends, and that act's own state
                days |= {spent[1], *self._state_dates(self.docs[spent[0]])}
        # no segment starts on the open end: [OPEN_END, OPEN_END) would hold no date
        probes = sorted({OPEN_START, *days, *(add_days(c, 1) for c in days if c < OPEN_END)} - {OPEN_END})
        segs: list[Segment] = []
        for p in probes:
            st = self.doc_state(d.doc_id, p)
            partial = st == "in_force" and self._partial(d, p)          # exactly what state() computes
            if segs and (segs[-1].state, segs[-1].partial) == (st, partial):
                continue
            if segs:
                segs[-1] = dataclasses.replace(segs[-1], valid_to=p)
            segs.append(Segment(p, OPEN_END, st, partial))
        return segs

    def _state_dates(self, d: Doc) -> set[str]:
        """The dates the state rules compare a date with for ``d``: the snapshots; the dates of ``d``, of the facts its
        state is decided on (:meth:`_facts`) and of its act's documents; the adopter's dates for them; the effective
        dates of the events on them and by them; the act's dated ends and earliest amendment."""
        members = self._fusion_members(d.doc_id)
        out: set[str | None] = {self.snapshot, *self.as_of.values()}
        for f in (self._facts(d), *(self.docs[m] for m in members)):
            out.update((f.v_issue, f.v_effective, f.v_expiry, f.b_issue, f.b_effective, f.b_end))
        for m in members:
            meta = self._meta.get(m)
            if meta is not None:
                out.update((meta.issue, meta.effective, meta.end, meta.as_of))
            out.update(e.effective_date for e in self.changes_in.get(m, ()))
            out.update(e.effective_date for e in self.changes_out.get(m, ()))
        act = self._act(d.doc_id) if self.fused else None
        if act is not None:
            out.update((*act.b_ends, act.first_amend))
        out.discard(None)
        return out

    # ---------------------------------------------------------------------------------------------- resolution
    def resolve_number(self, text: str) -> Resolution:
        # the reference evaluation's LegalKG.resolve_number, verbatim
        text = V.nfc(text or "")
        m = _NUM_IN_TEXT.search(text)
        if not m:
            return Resolution(None, "no_number")
        key = V.docnum_key(m.group(1))
        cands = self.by_key.get(key or "", [])
        if len(cands) == 1:
            return Resolution(cands[0], "number")
        if not cands:
            return Resolution(None, "number_not_in_kg")
        typ = next((t for t in DOC_TYPES if text.lower().startswith(t.lower())), None)
        if typ:
            typed = [c for c in cands if self.docs[c].doc_type == typ]
            if len(typed) == 1:
                return Resolution(typed[0], "number+type")
        return Resolution(None, "number_ambiguous", tuple(cands))

    def resolve_document(self, ref: str, on: str | None = None) -> Resolution:
        """the reference evaluation's LegalKG.resolve_document, verbatim in profile ``vileon``. In the fused profile a guard never
        guesses: a name + year shared by several documents is ``title_ambiguous`` (with the candidates), and a name
        without a year gives the latest version that had taken effect by the date, as ``<method>+version_on_date``
        (its validity is not part of resolution: ``state`` gives it)."""
        text = " ".join(V.nfc(ref or "").split())
        if not text:
            return Resolution(None, "empty")
        r = self.resolve_number(text)
        if r.method != "no_number":
            return r
        typ = next((t for t in NAME_TYPES if text.lower().startswith(t.lower() + " ")), None)
        if typ is None:
            return Resolution(None, "no_number_no_name")
        rest = text[len(typ):].strip()
        year = None
        ym = _YEAR.search(rest)
        if ym:
            year = ym.group(1)
            rest = rest[: ym.start()].strip()
        rest = re.sub(r"(?i)\s+(số|hiện hành|này)$", "", rest).strip()
        key = V.name_key(rest)
        cands = self.by_name.get((typ, key), [])
        method = "name"
        if not cands and len(key) >= 4:
            pref = {k for k in self.by_name if k[0] == typ and k[1].startswith(key)}
            if len({k[1] for k in pref}) == 1:
                cands = self.by_name[next(iter(pref))]
                method = "name_prefix"
        if not cands:
            return Resolution(None, "name_not_in_kg")
        docs = [self.docs[c] for c in cands]
        if year:
            hit = [d for d in docs if (d.v_issue or "")[:4] == year] or \
                  [d for d in docs if (d.v_effective or "")[:4] == year]
            if hit:
                if self.fused and len(hit) > 1:
                    return Resolution(None, "title_ambiguous", tuple(d.doc_id for d in hit))
                return Resolution(hit[0].doc_id, f"{method}+year")
            return Resolution(None, f"{method}+year_not_found", tuple(cands))
        on = on or self.snapshot
        dated = [d for d in docs if (d.v_effective or d.v_issue or "9999") <= on]
        if dated:
            best = max(dated, key=lambda d: (d.v_effective or d.v_issue or ""))
            return Resolution(best.doc_id, f"{method}+version_on_date" if self.fused else f"{method}+in_force_on_date")
        if len(docs) == 1:
            return Resolution(docs[0].doc_id, f"{method}+only_version")
        return Resolution(None, f"{method}+no_version_on_date", tuple(cands))

    def resolve(self, ref: str, *, on: str | None = None, issuer: str | None = None) -> Resolution:
        """A reference as written (a number, a type + number, a law's name [+ year], or a pack doc_id) -> document.
        An ambiguous number is narrowed by ``issuer``, by an issuer named in the text ("... của UBND tỉnh X"), and by
        an issue date in the text ("ngày 30/10/2024", "ngày 30 tháng 10 năm 2024"); still ambiguous -> no guess.
        (``resolve_document`` is the reference evaluation's resolver, unchanged; this adds the narrowing.) ``ref`` may also be a
        ``(reference, issuer)`` pair, as ``annotate``'s ``ref_of`` returns."""
        if isinstance(ref, tuple):
            ref, issuer = ref[0], (ref[1] if len(ref) > 1 and ref[1] else issuer)
        ref = str(ref or "")
        if ref in self.docs:
            return Resolution(ref, "doc_id")
        r = self.resolve_document(ref, as_date(on) if on else None)
        if r.doc_id:
            return r
        if r.method == "title_ambiguous":       # the documents of one act share its name and year
            return self._one_act(r.candidates, "name+year") or r
        if r.method != "number_ambiguous":
            return r
        cands = list(r.candidates)
        act = self._one_act(cands, "number") or self._one_act(self._typed(ref, cands), "number+type")
        if act is not None:
            return act
        method = "number"
        who = issuer or self._issuer_in_text(ref)
        if who:
            k = _issuer_key(who)
            hit = [c for c in cands if self.docs[c].issuer and _same_issuer(k, _issuer_key(self.docs[c].issuer))]
            if len(hit) == 1:
                return Resolution(hit[0], "number+issuer")
            if hit:
                cands, method = hit, "number+issuer"
                if (act := self._one_act(hit, method)) is not None:
                    return act
        day = self._date_in_text(ref)
        if day:
            hit = [c for c in cands if self._issue(self.docs[c]) == day]
            if len(hit) == 1:
                return Resolution(hit[0], f"{method}+date")
            if (act := self._one_act(hit, f"{method}+date")) is not None:
                return act
        return Resolution(None, "number_ambiguous", tuple(cands))

    def _one_act(self, cands: Iterable[str], method: str) -> Resolution | None:
        """Candidates that are all documents of one act stored as several documents (fused profiles): that act, as
        ``<method>_act_group``, its canonical document as ``doc_id`` and all its documents as ``candidates``.
        Candidates from two acts (one number of two provinces, of a law and a resolution) stay ambiguous."""
        cands = list(cands)
        if not self.fused or len(cands) < 2:
            return None
        gid = self._groups.of.get(cands[0])         # one group, checked candidate by candidate (a number many
        if gid is None or any(self._groups.of.get(c) != gid for c in cands):     # provinces share stops at once)
            return None
        act = self._act(cands[0])
        return None if act is None else Resolution(act.members[0], f"{method}_act_group", act.members)

    def _typed(self, ref: str, cands: list[str]) -> list[str]:
        """The candidates of the document type the reference starts with (resolve_number's narrowing, kept when
        several remain)."""
        text = " ".join(V.nfc(ref or "").split()).lower()
        typ = next((t for t in DOC_TYPES if text.startswith(t.lower())), None)
        return [c for c in cands if self.docs[c].doc_type == typ] if typ else []

    @staticmethod
    def _issuer_in_text(ref: str) -> str | None:
        m = _OF_ISSUER.search(V.nfc(ref))
        return m.group(1).strip() if m else None

    @staticmethod
    def _date_in_text(ref: str) -> str | None:
        text = V.nfc(ref)
        m = V.DATE_VN.search(text)
        if m:
            return V.mkdate(m.group(1), m.group(2), m.group(3))
        m = re.search(r"ngày\s+(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*(\d{4})", text)
        return V.mkdate(m.group(1), m.group(2), m.group(3)) if m else None

    def lookup(self, ref: str, on: str | None = None) -> tuple[Resolution, Validity | None]:
        r = self.resolve(ref, on=on)
        return r, (self.state(r.doc_id, on) if r.doc_id else None)

    # ---------------------------------------------------------------------------------------------- articles
    def article_id(self, doc_id: str, article_no: str | None) -> str | None:
        """The first main-body article with this number (case-insensitive), without building ``article_ids``."""
        if not article_no:
            return None
        doc_id = str(doc_id)
        start, end = self._art_doc.get(doc_id, (0, 0))
        target = str(article_no).lower()
        for row in range(start, end):
            if self._art_main[row] and self._art_low[self._art_no[row]] == target:
                return self._article_id_at(row, doc_id)
        return None

    def articles_of(self, doc_id: str) -> list[tuple[str, str]]:
        return self._main_articles(str(doc_id))

    # ---------------------------------------------------------------------------------------------- article level
    def short_label(self, doc_id: str) -> str:
        """How a line names a document inline: its type and number ("Nghị định 100/2019/NĐ-CP"), with a code's or a
        law's own name ("Bộ luật Hình sự 100/2015/QH13"); the full label when the number is unknown. A number field
        that repeats the type or carries "số:" (some vbpl.vn records: "Thông tư 55/2024/TT-BYT", "Luật số:
        118/2025/QH15") is shown without them (DOC-11; display only, the pack's number is unchanged)."""
        d = self.docs.get(str(doc_id))
        if d is None:
            return str(doc_id)
        if not (d.number and d.doc_type):
            return d.label
        number = _NUMBER_LEAD.sub("", " ".join(d.number.split()))
        number = number if any(ch.isdigit() for ch in number) else d.number
        title, typ = " ".join(d.title.split()), d.doc_type
        if typ in NAME_TYPES and title.lower().startswith(typ.lower() + " ") and number not in title \
                and len(title) <= 60 and not _AMENDING_TITLE.match(title[len(typ):].strip()):
            return f"{title} {number}"
        return f"{typ} {number}"

    def act_group(self, doc_id: str) -> tuple[str, ...]:
        """The documents that are one act with ``doc_id``, the document first (fused profiles; ``(doc_id,)``
        otherwise). The rule is the pack builder's (article_events.act_groups), so the index finds the article events
        and coverage rows wherever the build recorded them: the same number key (ViLeOn's, else vbpl.vn's) and issue
        date (ViLeOn's, else vbpl.vn's), and issuers that do not name two bodies; a local number (…/QĐ-UBND,
        …/NQ-HĐND, which provinces reuse, sometimes on the same day) only when every document names the same body."""
        doc_id = str(doc_id)
        d = self.docs.get(doc_id)
        if d is None or not self.fused:
            return (doc_id,)
        members = self._groups.members.get(self._groups.of.get(d.doc_id, ""))
        if not members:
            return (d.doc_id,)
        return (d.doc_id, *(self.docs[m].doc_id for m in members if m != d.doc_id and m in self.docs))

    def _act_key(self, doc_id: str) -> str:
        """One key per act (its documents' smallest id): twin documents of an amending act count once."""
        return min(self.act_group(doc_id))

    def _issued_of(self, doc_id: str | None) -> str | None:
        d = self.docs.get(str(doc_id)) if doc_id else None
        return self._issue(d) if d is not None else None

    def _undated_when(self, acting: str | None) -> str | None:
        """Where a change or an amending event the data gives no date of its own takes effect: its act's effective date
        (ViLeOn's, vbpl.vn's, the adopter's metadata), else its act's issue date; None when the act has neither."""
        d = self.docs.get(str(acting)) if acting else None
        return (self._effective(d) or self._issue(d)) if d is not None else None

    def _earlier_act(self, acting: str | None, affected: str, date: str | None) -> bool:
        """An act that was issued, and took effect, before the document it is linked to as amending it: a link vbpl.vn
        records the wrong way round (REAL-8). It cannot amend that document, so its event and its changes are left
        out. Either side's issue date can be a typo (a 2025 decision "issued" 2001-01-01; a 2002 decision whose vbpl.vn
        record says 2022), so the act's latest date (its issue date, the event's or change's own date or else its
        effective date, the year its number gives) must precede the document's earliest (its issue date, the year its
        number gives)."""
        da = self.docs.get(str(acting)) if acting else None
        db = self.docs.get(str(affected))
        if da is None or db is None:
            return False
        a_issue, b_issue = self._issue(da), self._issue(db)
        if a_issue is None or b_issue is None or a_issue >= b_issue:
            return False
        floor = min(x for x in (b_issue, _number_year(db.number)) if x)
        latest = max(x for x in (a_issue, date or self._effective(da), _number_year(da.number)) if x)
        return latest < floor

    def _group_rows(self, group: tuple[str, ...]) -> list[_Row]:
        """The article events of every document of the group, oldest first: by date, an undated change by its acting
        document's effective date, else its issue date, an unplaceable one last (cached per group, ``ROWS_CACHE``
        rows at most)."""
        if self._ae is None:
            return []
        rows = self._rows_cache.get(group)
        if rows is not None:
            return rows
        rows, seen = [], set()
        # per acting document, once: its issue date, where its undated changes take effect, and whether no document of
        # its act has an issue date in any source (D8)
        acts: dict[str, tuple[str | None, str | None, bool]] = {}
        for m in group:
            span = self._ae_doc.get(m)
            if span is None:
                continue
            for (cid, acting, affected, art, cl, pt, op, date, a_art, attached, narrowed, evidence,
                 uncertain) in self._ae.rows(*span):
                if cid in seen:
                    continue
                seen.add(cid)
                act = acts.get(acting)
                if act is None:
                    issued = self._issued_of(acting)
                    act = acts[acting] = (issued, self._undated_when(acting), issued is None and all(
                        self._issued_of(x) is None for x in self.act_group(acting)))
                issued, undated, unissued = act
                when = date or undated
                # D11: a window only when it precedes the date the change is certain from
                window = uncertain if uncertain and date and uncertain < date else None
                rows.append(_Row((when or _UNPLACED, issued or "", cid), cid, acting, affected, art, cl, pt, op, date,
                                 a_art, when, attached, narrowed, evidence, window, unissued,
                                 evidence and op != "added" and self._existence(group, art) == "unlisted"))
        rows.sort(key=lambda r: r.key)
        if self._rows_cached + len(rows) > ROWS_CACHE:
            self._rows_cache.clear()          # bounded; a dict clear is atomic, so threads may share the index
            self._rows_cached = 0
        self._rows_cache[group] = rows
        self._rows_cached += len(rows)
        return rows

    def _amending_acts(self, group: tuple[str, ...], on: str) -> tuple[list[tuple[str, str | None, str]], bool]:
        """The acts amending the group by ``on`` (document-level events of AMENDING kinds; an undated one placed at its
        act's effective date, else its issue date, or, when the act has neither, at "9999-12-31": counted, never
        verified), one per act, oldest first, as (acting document, date, when); and whether the group has any
        amending event at all. An act never amends itself (source noise), nor a document issued after it (REAL-8: a
        link recorded the wrong way round; it explains no partial status either)."""
        acts: dict[str, tuple[str, str | None, str]] = {}
        any_event = False
        for m in group:
            issued = self._issued_of(m) or ""
            for e in self.changes_in.get(m, ()):
                if e.kind not in AMENDING or e.acting_doc_id in group:
                    continue
                if (e.effective_date is None or e.effective_date < issued) \
                        and self._earlier_act(e.acting_doc_id, m, e.effective_date):     # dated after: never earlier
                    continue
                any_event = True
                date = e.effective_date
                if date:
                    if date > on:
                        continue
                    when = date
                else:
                    placed = self._undated_when(e.acting_doc_id)
                    if placed is not None and placed > on:
                        continue
                    when = placed or _UNPLACED
                key = self._act_key(e.acting_doc_id)
                prev = acts.get(key)
                if prev is None or when < prev[2]:
                    acts[key] = (e.acting_doc_id, date, when)
        return sorted(acts.values(), key=lambda x: (x[2], x[0])), any_event

    def _covered(self, acting: str, group: tuple[str, ...]) -> bool:
        """Whether the act's changes to the group are known article by article: a pair of theirs was parsed and none
        only partly (twin documents of either act count as one)."""
        statuses = {s for a in self.act_group(acting) for g in group if (s := self._parses.get(g, {}).get(a))}
        return AE.PARSED in statuses and AE.PARTIAL not in statuses

    def article_coverage(self, doc_id: str, acting_doc_id: str) -> str | None:
        """How the pack knows one amending act's changes to the document: "parsed" (article by article), "partial",
        "no_items", "no_text", "unresolved" (``amendment_parses``), None when the pack has no row for the pair or no
        article-level data."""
        group = self.act_group(str(doc_id))
        if self._covered(str(acting_doc_id), group):
            return AE.PARSED
        statuses = [s for a in self.act_group(str(acting_doc_id)) for g in group if (s := self._parses.get(g, {}).get(a))]
        return next((s for s in statuses if s == AE.PARTIAL), statuses[0] if statuses else None)

    def _partial_status(self, d: Doc) -> bool:
        """The document's own status says it was partly changed (ViLeOn, vbpl.vn or the adopter's metadata)."""
        if d.v and d.validity in AMENDED_VALIDITY:
            return True
        if d.b and d.b_status in VBPL_PARTIAL:
            return True
        m = self._meta.get(d.doc_id)
        return m is not None and m.status == "partly_ended"

    def _existence(self, group: tuple[str, ...], article: str) -> str | None:
        """Whether the act's original text has the article, from its documents' article lists (any segment):
        "listed"; "gap", a plain number below the highest of a list that starts at Điều 1 or 2 (the text has it, the
        list missed it: 1,715 real documents' lists start at Điều 2); "suffix", a number with a letter whose base
        number is listed or a gap (an article an amendment may have added, which the parser can read without its
        letter); "unlisted"; None when no document of the act lists its articles (existence is then not judged)."""
        spans = [span for m in group if (span := self._art_doc.get(m))]
        if not spans:
            return None
        if any(self._art_low[self._art_no[row]] == article for span in spans for row in range(*span)):
            return "listed"
        bases: set[int] = set()
        low = {True: 10 ** 9, False: 10 ** 9}           # per kind of segment (main body, attachments)
        high = {True: 0, False: 0}
        for span in spans:
            for row in range(*span):
                n, _ = _article_number(self._art_low[self._art_no[row]])
                if n is None:
                    continue
                main = bool(self._art_main[row])
                bases.add(n)
                low[main], high[main] = min(low[main], n), max(high[main], n)
        n, suffix = _article_number(article)
        if n is None:
            return "unlisted"
        gap = n >= 1 and any(low[k] <= 2 and n < high[k] for k in (True, False))
        if not suffix:
            return "gap" if gap else "unlisted"
        return "suffix" if gap or n in bases else "unlisted"

    def _new_unit(self, group: tuple[str, ...], r: _Row) -> bool:
        """Whether a unit an ``added`` change names is new: an article the original text does not have (unlisted, or
        lettered), or a clause or point (the pack has no clause lists)."""
        if r.clause is None and r.point is None:
            return self._existence(group, r.article) not in ("listed", "gap")
        return True

    def _excuser(self, ack: tuple[frozenset[str], frozenset[str]]) -> Callable[[str], bool]:
        """Whether an amending document is one the answer acknowledges ("được sửa đổi, bổ sung bởi <it>", or by its
        year): its changes other than repeals, and its gap in coverage, are then accounted for by the answer."""
        docs, years = ack
        if not docs and not years:
            return lambda acting: False

        def excused(acting: str) -> bool:
            if docs and any(x in docs for x in self.act_group(acting)):
                return True
            d = self.docs.get(acting)
            return bool(years) and d is not None and any(
                (x or "")[:4] in years for x in (self._issue(d), self._effective(d)))

        return excused

    def _change(self, r: _Row) -> ArticleChange:
        return ArticleChange(change_id=r.change_id, acting_doc_id=r.acting, acting_label=self.short_label(r.acting),
                             acting_article_no=r.acting_article, affected_doc_id=r.affected, article_no=r.article,
                             clause=r.clause, point=r.point, op=r.op, effective_date=r.date, attached=r.attached)

    def article_changes(self, doc_id: str, *, acting_doc_id: str | None = None,
                        until: str | None = None) -> list[ArticleChange]:
        """The article-level changes made to the document (all documents of its act), oldest first; ``acting_doc_id``
        keeps one amending act's (its twin documents too); ``until`` keeps those effective by then (an undated one
        when its act took effect, or else was issued, by then). A change by an act issued before the document is left
        out (it cannot amend it). Empty without article-level data. KeyError when the document is not in the pack."""
        d = self._require(doc_id)
        until = as_date(until) if until else None
        acts = set(self.act_group(str(acting_doc_id))) if acting_doc_id else None
        return [self._change(r) for r in self._group_rows(self.act_group(d.doc_id))
                if not r.evidence and (acts is None or r.acting in acts)          # D10: evidence is no change
                and (until is None or (r.when is not None and r.when <= until))
                and not self._earlier_act(r.acting, r.affected, r.date)]

    def article_state(self, doc_id: str, article: str | int, *, clause: str | int | None = None,
                      point: str | None = None, on: str | None = None) -> ArticleValidity:
        """A cited unit (article, clause?, point?) of a document on ``on`` (default today): whether it was repealed,
        amended, added later, never existed, or cannot be verified (types.ArticleState; docs/design.md). The
        document's own state comes first: not in force on the date -> ``not_applicable``. KeyError when the document
        is not in the pack; ValueError for a number that cannot be read ("6", "6a", "Điều 6"; "2"; "a"), and in
        profile ``vileon``, which has no article level (the reference evaluation's rules)."""
        if not self.fused:
            raise ValueError("profile 'vileon' has no article level (the reference evaluation's rules); use a fused profile")
        on = as_date(on)
        d = self._require(doc_id)
        a = _f_article(article)          # canonical numbers: "06", "６" and "6" are one article (D14)
        c = _f_clause(clause) if clause not in (None, "") else None
        p = _f_point(point) if point not in (None, "") else None
        if a is None or (clause not in (None, "") and c is None) or (point not in (None, "") and p is None):
            raise ValueError(f"unreadable provision: article {article!r}, clause {clause!r}, point {point!r}")
        return self._article_eval(self.state(d.doc_id, on), a, c, p, on).av

    def _article_eval(self, v: Validity, a: str, c: str | None, p: str | None, on: str,
                      ack: tuple[frozenset[str], frozenset[str]] = _NO_ACK) -> _Eval:
        """The article evaluation (docs/design.md §11, its rules in order): the amending acts and the coverage, the
        changes to the unit and their fate, the unit's existence, the regulation issued with the document, then the
        document's own state. The ArticleValidity is the data's; an acknowledgment in the answer (``ack``) changes
        only the state the flag follows and the suggestion's line."""
        u = (a, c, p)
        group = self.act_group(v.doc_id)
        acts, any_event = self._amending_acts(group, on)
        gaps = [(x, dt) for x, dt, when in acts if not self._covered(x, group) or when == _UNPLACED]
        unexplained = not any_event and any(self._partial_status(self.docs[m]) for m in group if m in self.docs)
        n, _ = _article_number(a)
        low = n is not None and n <= ATTACHED_OWN_MAX
        past: list[_Row] = []
        future: list[_Row] = []
        unplaced: list[_Row] = []
        attached: list[_Row] = []
        doubt: list[_Row] = []          # D8, D11: changes that may or may not hold on the date (never a verdict alone)
        evidence: list[_Row] = []       # D10: changes no event links, by the date (evidence, never a verdict)
        named = regulation = False
        for r in self._group_rows(group) if self.article_level else ():
            if r.article != a and not r.loose:      # neither relevant to the unit nor naming its article
                continue
            if self._earlier_act(r.acting, r.affected, r.date):     # an act before the document cannot amend it
                continue
            if r.evidence:              # D10: it may withhold a verified ok, never more (and never says "absent")
                named = named or r.article == a
                if (r.loose or _relation(a, c, p, r.article, r.clause, r.point)) and (r.when is None or r.when <= on):
                    evidence.append(r)
                continue
            named = True
            regulation = regulation or r.attached     # the regulation issued with the document has this article
            if not _relation(a, c, p, r.article, r.clause, r.point):
                continue
            if r.attached and low:      # the regulation issued with the document: its Điều 1-5 are not the document's
                if r.when is None or r.when <= on:
                    attached.append(r)
            elif r.when is None:        # no date places it: a coverage gap too
                unplaced.append(r)
            elif r.unissued:            # D8: an act the data cannot show was issued: a doubt by its date, never later
                if r.when <= on:
                    doubt.append(r)
            elif r.uncertain_from is not None and r.uncertain_from <= on < r.when:     # D11: the sources' window
                doubt.append(r)
            elif r.when <= on:
                past.append(r)
            else:
                future.append(r)
        complete = not gaps and not unexplained and not unplaced and all(r.when is not None for r in attached)
        # a change that may or may not hold on the date is ordered against nothing: the fate is uncertain wherever it
        # could change the answer (as a change no date places)
        fate = self._fate(u, past, unplaced + doubt)
        partial = bool(acts) or (fate.status == "untouched" and any(
            self._partial(self.docs[m], on) for m in group if m in self.docs))
        klass: str | None = None
        since: _Row | None = None
        if fate.status == "dead":
            state = "repealed"
        elif fate.status == "alive":
            state = "amended"
        elif fate.status != "untouched":                     # uncertain, or changed at an unknown date
            state = "unverified"
        else:
            klass = self._existence(group, a)
            # the first later change to the unit or a unit containing it adds a unit the original does not have (an
            # "added" change to a unit the original has adds content to it: SEM-2)
            ahead = [r for r in future if _relation(a, c, p, r.article, r.clause, r.point) == 1
                     and not (r.op == "added" and not self._new_unit(group, r))]
            if ahead and ahead[0].op == "added":
                state, since = "not_yet", ahead[0]
            elif klass == "unlisted":
                state = "absent" if complete and not named else "unverified"
            elif klass == "suffix":
                state = "unverified"                        # never absent, never verified (D2)
            else:
                state = "unverified" if partial and not complete else "in_force"
        text = self._unit_text(state, fate, v, u, on, past, gaps, unexplained, klass, since, acts, partial,
                               regulation)
        if state == "in_force" and evidence:                # D10: a verified ok the evidence withholds
            state, text = "unverified", self._evidence_text(v, evidence)
        if attached:                                        # D1: a caution, whatever the rest says
            line = self._attached_text(u, v, attached)
            text = line if state == "in_force" else f"{text}; {line}"
            state = "unverified"
        # the relevant changes effective by the date (for not_yet: the change that adds the unit), oldest first
        shown = [since] if since is not None else sorted(past + attached, key=lambda r: r.key)
        changes = tuple(self._change(r) for r in shown)
        flag_state, flag_text = state, text
        if ack is not _NO_ACK and v.state == "in_force":
            excused = self._excuser(ack)
            left = [(x, dt) for x, dt in gaps if not excused(x)]
            # evidence of an act no event links (D10) is accounted for only when the answer names that act and the
            # act repealed nothing; a change that may or may not hold (D8, D11) never is
            open_evidence = any(r.op == "repealed" or r.loose or not excused(r.acting) for r in evidence)
            gapped = state == "unverified" and fate.status == "untouched" and klass not in ("unlisted", "suffix") \
                and not attached and not open_evidence
            known = state == "amended" and fate.status == "alive" and not attached and not unplaced and not doubt \
                and all((r.op != "repealed" or r.change_id in fate.absorbed) and excused(r.acting) for r in past)
            if gapped or known:         # what the answer acknowledges is accounted for; a repeal never is
                flag_state = "unverified" if left or unexplained else "in_force"
                if flag_state == "unverified":
                    flag_text = (f"Văn bản đã được sửa đổi một phần{self._gaps_phrase(left, unexplained)}; dữ liệu "
                                 f"chưa cho biết {unit_name(a, c, p)} có bị thay đổi không")
        if v.state != "in_force":
            public = "not_applicable"
            word = "điểm" if p else "khoản" if c else "điều"
            shown_text = (f"{unit_name(a, c, p)} {self.short_label(v.doc_id)}: {_DOC_STATE_LINE[v.state]} tại ngày {on}, "
                          f"nên {word} này cũng theo hiệu lực của văn bản")
        else:
            public, shown_text = state, text
        av = ArticleValidity(doc_id=v.doc_id, article=a, clause=c, point=p, on=on, state=public, changes=changes, complete=complete, unparsed=tuple(dict.fromkeys(x for x, _ in gaps)),
                             document=v, text=shown_text)
        return _Eval(av, state, flag_state, flag_text, fate.ending if state == "repealed" else None)

    # ---------------------------------------------------------------------------------------------- the fate of a unit
    def _fate(self, u: tuple[str, str | None, str | None], past: list[_Row], unplaced: list[_Row]) -> _Fate:
        """How the changes to the cited unit ``u`` end (rule 4): instant by instant (one date and acting issue date: the
        act issued later decides between two of one date), then what the changes the data cannot place may do."""
        f = _Fate()
        i = 0
        while i < len(past):
            j = i + 1
            while j < len(past) and past[j].key[:2] == past[i].key[:2]:
                j += 1
            f = self._instant(u, f, past[i:j])
            i = j
        if not unplaced:
            return f
        a, c, p = u
        kills = [r for r in unplaced if r.op == "repealed" and _relation(a, c, p, r.article, r.clause, r.point) == 1]
        if f.status in ("alive", "untouched") and kills:    # a repeal of unknown date: maybe in force, maybe after
            return dataclasses.replace(f, status="uncertain", killer=kills[0], ending=kills[0],
                                       doubt=tuple(r for r in past if r.op != "repealed"))
        if f.status == "dead" and f.killer is not None:
            back = tuple(r for r in unplaced if self._revives(u, r, f.killer))
            if back:                                        # a change that may come after the repeal (SEM-6)
                return dataclasses.replace(f, status="uncertain", doubt=back)
        if f.status == "untouched":
            return dataclasses.replace(f, status="unplaced", doubt=tuple(unplaced))
        return f

    def _instant(self, u: tuple[str, str | None, str | None], f: _Fate, rows: list[_Row]) -> _Fate:
        """The changes of one instant. Several acts that take effect on one day and were issued on one day have no
        order the data can tell (SEM-20): every order is tried, and when they end differently the unit is uncertain."""
        by_act: dict[str, list[_Row]] = {}
        for r in rows:
            by_act.setdefault(self._act_key(r.acting), []).append(r)
        acts = list(by_act.values())
        if len(acts) == 1:
            return self._apply(u, f, acts[0])
        orders = itertools.permutations(acts) if len(acts) <= 6 else iter((acts, acts[::-1]))   # more: never seen
        outs = []
        for order in orders:
            g = f
            for rs in order:
                g = self._apply(u, g, rs)
            outs.append(g)
        mixed = len(acts) > 6 and any(self._kills(u, rs) for rs in acts) and not all(self._kills(u, rs) for rs in acts)
        if len({o.status for o in outs}) == 1 and not mixed:
            return outs[0]
        dead = next((o for o in outs if o.status in ("dead", "uncertain")), outs[0])
        k = dead.killer or next((r for rs in acts for r in rs if self._kills(u, [r])), None)
        doubt = tuple(r for r in rows if k is None or self._act_key(r.acting) != self._act_key(k.acting))
        return _Fate("uncertain", killer=k, ending=dead.ending or k, back_from=f.back_from, since=f.since,
                     absorbed=f.absorbed | dead.absorbed, doubt=doubt)

    @staticmethod
    def _kills(u: tuple[str, str | None, str | None], rows: list[_Row]) -> bool:
        a, c, p = u
        return any(r.op == "repealed" and _relation(a, c, p, r.article, r.clause, r.point) == 1 for r in rows)

    def _apply(self, u: tuple[str, str | None, str | None], f: _Fate, rows: list[_Row]) -> _Fate:
        """One act's changes at one instant (an act's twin documents are one act)."""
        a, c, p = u
        killers = [r for r in rows if r.op == "repealed" and _relation(a, c, p, r.article, r.clause, r.point) == 1]
        if killers:
            outer = next(k for k in killers if all(_contains(k, x) for x in killers))
            if any(r.op in ("amended", "added") and not r.narrowed and _contains(outer, r) for r in rows):
                # REAL-1: the act also rewrites what it repeals (its closing article repeals the text its own article
                # replaced): the unit exists in its new wording. A wording change is no rewrite: a blanket replacement
                # of words that also lists a unit the act repeals (ministry renamings) brings nothing back; nor is a
                # change narrowed by its content, a scope or an exception ("bãi bỏ quy định về … tại Điều N"): the
                # act's own repeal of the whole unit wins over it (AO-5).
                absorbed = f.absorbed | {k.change_id for k in killers}
                if f.status in ("dead", "uncertain"):
                    return _Fate("alive", back_from=f.ending or f.killer, since=rows[0].key, absorbed=absorbed)
                return _Fate("alive", back_from=f.back_from, since=f.since, absorbed=absorbed)
            ending = f.ending if f.status == "dead" else killers[0]
            parts = tuple(r for r in rows if r.op == "repealed" and _relation(a, c, p, r.article, r.clause, r.point) == 2)
            if parts:
                # the act repeals the unit and also repeals parts of it: an instruction read for the wrong target or a
                # renumbering read as a repeal (both seen in real texts), never plain drafting: a caution
                return _Fate("uncertain", killer=outer, ending=ending, back_from=f.back_from, since=f.since,
                             absorbed=f.absorbed, doubt=parts)
            return _Fate("dead", killer=outer, ending=ending, back_from=f.back_from, since=f.since, absorbed=f.absorbed)
        if f.status in ("dead", "uncertain"):
            if f.killer is not None and any(self._revives(u, r, f.killer) for r in rows):
                return _Fate("alive", back_from=f.ending or f.killer, since=rows[0].key, absorbed=f.absorbed)
            return f
        return _Fate("alive", back_from=f.back_from, since=f.since, absorbed=f.absorbed)

    def _revives(self, u: tuple[str, str | None, str | None], r: _Row, k: _Row) -> bool:
        """Whether a later change ``r`` relevant to the cited unit ``u`` brings it back after the repeal ``k``: a change
        to a part of it (the data contradicts the repeal), a change to the repealed unit or to a unit inside it that
        contains the cited one, or another act's rewrite of a unit containing the repealed one. Never a rewording of
        such a unit, nor the repealing act's own change to it, nor a repeal."""
        a, c, p = u
        if _relation(a, c, p, r.article, r.clause, r.point) == 2:
            return True
        if r.op == "repealed":
            return False
        if _contains(k, r):
            return True
        return r.op != "wording" and self._act_key(r.acting) != self._act_key(k.acting)

    # ---------------------------------------------------------------------------------------------- the unit's line
    def _acting_phrase(self, ch: ArticleChange) -> str:
        return f"Điều {ch.acting_article_no} {ch.acting_label}" if ch.acting_article_no else ch.acting_label

    def _when_phrase(self, changes: Iterable[ArticleChange]) -> str:
        """'từ 2025-01-01 (Điều 52 Nghị định 168/2024/NĐ-CP)', or '(A từ D1; B từ D2)' for several acts."""
        items = list(dict.fromkeys((self._acting_phrase(ch), ch.effective_date) for ch in changes))
        if len(items) == 1:
            act, day = items[0]
            return f"từ {day} ({act})" if day else f"({act}, chưa rõ ngày hiệu lực)"
        return self._acts_list([(act, day) for act, day in items])

    def _row_item(self, r: _Row) -> tuple[str, str | None, str]:
        """How a line names one change: (the acting act's phrase, its date, what the data cannot show about it). A
        change whose sources give two dates is named with both ("2025-10-31 hoặc từ 2026-01-01", D11); an act without
        an issue date in any source says so (D8)."""
        act = self._acting_phrase(self._change(r))
        day = f"{r.uncertain_from} hoặc từ {r.date}" if r.uncertain_from and r.date else r.date
        remark = ""
        if r.unissued:
            d = self.docs.get(r.acting)
            remark = (", chưa có ngày ban hành trong dữ liệu" if d is not None and d.number else
                      ", chưa có số hiệu và ngày ban hành trong dữ liệu") + ", có thể là dự thảo"
        return act, day, remark

    def _rows_phrase(self, rows: Iterable[_Row]) -> str:
        """:meth:`_when_phrase` of the rows' changes, each named with what the data cannot show about it
        (:meth:`_row_item`): 'từ 2025-01-01 (Điều 52 Nghị định 168/2024/NĐ-CP)', or '(A từ D1; B từ D2)'."""
        items = list(dict.fromkeys(self._row_item(r) for r in rows))
        if len(items) == 1:
            act, day, remark = items[0]
            return f"từ {day} ({act}{remark})" if day else f"({act}, chưa rõ ngày hiệu lực{remark})"
        shown = [f"{act} từ {day}{remark}" if day else f"{act}, chưa rõ ngày hiệu lực{remark}"
                 for act, day, remark in items[-MAX_ACTS_NAMED:]]
        more = len(items) - MAX_ACTS_NAMED
        return "(" + "; ".join(shown) + (f"; và {more} văn bản khác trước đó" if more > 0 else "") + ")"

    @staticmethod
    def _acts_list(items: list[tuple[str, str | None]], *, by_number: bool = False) -> str:
        """'(A từ D1; B, chưa rõ ngày hiệu lực; …)', oldest first: the ``MAX_ACTS_NAMED`` latest, the earlier ones
        counted (the latest say what the text is now). ``by_number``: an act the data lists twice under two records
        (the same number and date) is named once."""
        if by_number:
            seen: set[tuple[str, str | None]] = set()
            kept = []
            for act, day in items:
                m = _NUM_IN_TEXT.search(act)
                key = (V.docnum_key(m.group(1)) or act if m else act, day)
                if key not in seen:
                    seen.add(key)
                    kept.append((act, day))
            items = kept
        shown = [f"{act} từ {day}" if day else f"{act}, chưa rõ ngày hiệu lực" for act, day in items[-MAX_ACTS_NAMED:]]
        more = len(items) - MAX_ACTS_NAMED
        return "(" + "; ".join(shown) + (f"; và {more} văn bản khác trước đó" if more > 0 else "") + ")"

    def _gaps_phrase(self, gaps: list[tuple[str, str | None]], unexplained: bool) -> str:
        """The acts not known article by article, as a bracket after "đã được sửa đổi một phần"; a partial status that
        no amending act explains says so."""
        if gaps:
            return " " + self._acts_list([(self.short_label(x), day) for x, day in gaps], by_number=True)
        return " (không rõ văn bản sửa đổi)" if unexplained else ""

    def _unit_text(self, state: str, fate: _Fate, v: Validity, u: tuple[str, str | None, str | None], on: str,
                   past: list[_Row], gaps: list[tuple[str, str | None]], unexplained: bool, klass: str | None,
                   since: _Row | None, acts: list[tuple[str, str | None, str]], partial: bool,
                   regulation: bool = False) -> str:
        """The unit's line for the data's state. ``regulation``: a change names the article in the regulation issued
        with the document (D1), so the article is the regulation's, not missing from the original."""
        a, c, p = u
        un, s = unit_name(a, c, p), self.short_label(v.doc_id)
        if state == "repealed" and fate.ending is not None:
            return f"{un} {s} bị bãi bỏ {self._rows_phrase([fate.ending])}"
        if state == "amended":
            rows = [r for r in past if r.change_id not in fate.absorbed]
            if fate.back_from is not None and fate.since is not None:      # repealed, then brought back (SEM-12)
                live = [r for r in rows if r.key >= fate.since]
                return (f"{un} {s} bị bãi bỏ {self._rows_phrase([fate.back_from])}, sau đó "
                        + self._changed(u, live, again=True))
            return f"{un} {s} " + self._changed(u, rows, again=False)
        if state == "not_yet" and since is not None:
            return f"{un} {s} chưa có tại ngày {on}: được bổ sung {self._rows_phrase([since])}"
        if state == "absent":
            return f"{v.label} không có Điều {a}"
        if state == "unverified":
            if fate.status == "uncertain":
                k = fate.ending or fate.killer
                head = f"{un} {s} bị bãi bỏ {self._rows_phrase([k])}" if k is not None else f"{un} {s}"
                if fate.doubt:
                    return (f"{head}, nhưng cũng có thay đổi khác {self._rows_phrase(fate.doubt)};"
                            f" dữ liệu chưa cho biết {un} còn hiệu lực không")
                return f"{head}; dữ liệu chưa cho biết việc bãi bỏ đã có hiệu lực tại ngày {on} chưa"
            if fate.status == "unplaced":
                return (f"{un} {s} có thay đổi {self._rows_phrase(fate.doubt)}; dữ liệu chưa "
                        f"cho biết thay đổi này đã có hiệu lực tại ngày {on} chưa")
            if klass == "unlisted" and regulation:
                head = f"Điều {a} là điều của văn bản ban hành kèm theo {s}, không phải của chính {s}"
                if gaps or unexplained:
                    head += f"; văn bản đã được sửa đổi một phần{self._gaps_phrase(gaps, unexplained)}"
                return f"{head}; dữ liệu chưa cho biết {un} có bị thay đổi tại ngày {on} không"
            if klass == "unlisted":         # a document not partly changed by the date never says it was
                changed = f" và đã được sửa đổi một phần{self._gaps_phrase(gaps, unexplained)}" if partial else ""
                return (f"{s} không có Điều {a} trong văn bản gốc{changed}; dữ liệu chưa cho biết điều này có được "
                        "bổ sung không")
            if klass == "suffix":
                named = self._gaps_phrase([(x, dt) for x, dt, _ in acts], unexplained)
                lead = f"Văn bản đã được sửa đổi một phần{named}; d" if partial else "D"
                return f"{lead}ữ liệu chưa cho biết {s} có Điều {a} không"
            return (f"Văn bản đã được sửa đổi một phần{self._gaps_phrase(gaps, unexplained)}; dữ liệu chưa cho biết "
                    f"{un} có bị thay đổi không")
        return f"{un} {s} còn hiệu lực tại ngày {on}; không có sửa đổi, bổ sung hay bãi bỏ nào đối với {un} trong dữ liệu"

    def _changed(self, u: tuple[str, str | None, str | None], rows: list[_Row], *, again: bool) -> str:
        """What happened to a unit that exists: added, amended (itself or, after a repeal, a unit containing it), or
        parts of it changed."""
        a, c, p = u
        when = self._rows_phrase(rows)
        own = [r for r in rows if r.op != "repealed" and _relation(a, c, p, r.article, r.clause, r.point) == 1]
        if own:
            last = own[-1]
            other = again and (last.article, last.clause, last.point) != u
            unit = f"{unit_name(last.article, last.clause, last.point)} " if other else ""
            if last.op == "added":
                return f"{unit}được bổ sung{' lại' if again and not other else ''} {when}"
            # a change narrowed by its content, a scope or an exception (often "bãi bỏ quy định về … tại Điều N") is
            # no rewrite of the whole unit (AO-5)
            verb = "sửa đổi, bổ sung hoặc bãi bỏ một phần" if last.narrowed else "sửa đổi, bổ sung"
            return f"{unit}{'được' if again else 'đã được'} {verb} {when}"
        # the parts that changed, in their order in the unit, named within it ("khoản 2 Điều 17 … có điểm b, điểm e
        # đã được …": DOC-12)
        parts = sorted({(r.clause, r.point) for r in rows}, key=lambda cp: _unit_order(*cp))
        names = list(dict.fromkeys(_part_name(a, c, r_c, r_p) for r_c, r_p in parts))
        shown = ", ".join(names[:4]) + (", …" if len(names) > 4 else "")
        return f"có {shown} đã được sửa đổi, bổ sung hoặc bãi bỏ {when}"

    def _evidence_text(self, v: Validity, rows: list[_Row]) -> str:
        """D10: changes the parser read in an act that no document-level event links to the document. They decide
        nothing, but a unit they touch (every unit, when their own unit cannot be placed) is no verified ok: the line
        names each act and what its text says it changes, and that the data does not record it as an amending act."""
        s = self.short_label(v.doc_id)
        by_act: dict[str, list[_Row]] = {}
        for r in sorted(rows, key=lambda r: r.key):
            by_act.setdefault(self._act_key(r.acting), []).append(r)
        lines, acts = [], []
        for rs in by_act.values():
            x = self.short_label(rs[0].acting)
            acts.append(x)
            # what the text says it changes, by operation: its units the document has, else (its unit cannot be
            # placed) a part of the document
            by_op: dict[str, list[str]] = {}
            for r in rs:
                if not r.loose:
                    by_op.setdefault(r.op, []).append(unit_name(r.article, r.clause, r.point))
            what = [f"{EVIDENCE_VERB.get(op, 'sửa đổi')} {', '.join(list(dict.fromkeys(units))[:3])}"
                    + (", …" if len(dict.fromkeys(units)) > 3 else "") for op, units in by_op.items()]
            day = next((r.date for r in rs if r.date), None)
            lines.append(f"{x} có nội dung {' và '.join(what) or 'sửa đổi, bổ sung hoặc bãi bỏ một phần'} {s}"
                         + (f" từ {day}" if day else ""))
        whom = acts[0] if len(acts) == 1 else "các văn bản này"
        return "; ".join(lines) + f", nhưng dữ liệu chưa ghi nhận {whom} là văn bản sửa đổi {s}"

    def _attached_text(self, u: tuple[str, str | None, str | None], v: Validity, rows: list[_Row]) -> str:
        """D1: changes to a unit of a regulation issued with the document, whose number (Điều 1-5) the document's own
        articles share: the line says what changed there and asks which of the two units the citation means. It never
        says the document's own unit is unaffected: a title that issues a regulation marks units attached by rule, and
        the change may be the document's own."""
        a, c, p = u
        un, s = unit_name(a, c, p), self.short_label(v.doc_id)
        rows = sorted(rows, key=lambda r: r.key)
        placed = [r for r in rows if r.when is not None]
        fate = self._fate(u, placed, [r for r in rows if r.when is None])
        if fate.status == "dead" and fate.ending is not None:
            what = f"bị bãi bỏ {self._rows_phrase([fate.ending])}"
        elif fate.status == "alive":
            what = self._changed(u, [r for r in placed if r.change_id not in fate.absorbed], again=False)
        else:
            what = f"có thay đổi {self._rows_phrase(rows)}"
        return (f"{un} của văn bản ban hành kèm theo {s} {what}; cần xác định {un} được dẫn chiếu là "
                f"của chính {s} hay của văn bản ban hành kèm theo")

    # ---------------------------------------------------------------------------------------------- annotate
    def _hit_badge(self, r: Resolution, v: Validity | None, on: str, av: ArticleValidity | None = None) -> str:
        if v is not None and av is not None and av.state != "not_applicable":
            return f"[Hiệu lực tại {on}: {v.text}; {av.text}]"
        if v is not None:
            return f"[Hiệu lực tại {on}: {v.text}]"
        if r.method == "title_ambiguous":
            return f"[Hiệu lực tại {on}: tên và năm khớp nhiều văn bản, cần số hiệu]"
        if r.method.endswith("ambiguous"):
            return f"[Hiệu lực tại {on}: số hiệu trùng nhiều văn bản, cần cơ quan ban hành]"
        return f"[Hiệu lực tại {on}: không xác định được văn bản]"

    def annotate(self, hits: Iterable[Any], on: str | None = None, *,
                 ref_of: Callable[[Any], str | tuple[str, str | None]] | None = None,
                 policy: Policy = "annotate_only") -> list[AnnotatedHit]:
        """Each hit with its resolution, validity and badge; ``demote`` moves ended, not-yet-issued and suspended
        documents last (stable), ``filter`` drops them. Forthcoming, unknown and conflict stay in place. Fused
        profiles with the article level: a hit whose reference names an article ("Điều 6 Nghị định 100/2019/NĐ-CP")
        gets the article's verdict too (``article_validity``, and its line in the badge); the policy stays the
        document's."""
        if policy not in ("annotate_only", "demote", "filter"):
            raise ValueError(f"policy {policy!r}: annotate_only, demote or filter")
        on = as_date(on)
        cache: dict[tuple[str, str | None], tuple[Resolution, Validity | None, str, ArticleValidity | None]] = {}
        rows = []
        for hit in hits:
            ref = ref_of(hit) if ref_of else _default_ref(hit)
            ref, issuer = ref if isinstance(ref, tuple) else (ref, None if ref_of else _default_issuer(hit))
            key = (str(ref), issuer)
            if key not in cache:
                document, art, cl, pt = self._hit_provision(str(ref))
                r = self.resolve(document, on=on, issuer=issuer)
                v = self.state(r.doc_id, on) if r.doc_id else None
                av = self._article_eval(v, art, cl, pt, on).av if (v is not None and art) else None
                cache[key] = (r, v, self._hit_badge(r, v, on, av), av)
            rows.append((hit, *cache[key]))
        if policy != "annotate_only":
            keep = [x for x in rows if x[2] is None or x[2].state not in DROPPED]
            rows = keep if policy == "filter" else keep + [x for x in rows if x[2] is not None and x[2].state in DROPPED]
        return [AnnotatedHit(h, r, v, b, i, av) for i, (h, r, v, b, av) in enumerate(rows, 1)]

    def _hit_provision(self, ref: str) -> tuple[str, str | None, str | None, str | None]:
        """A hit's reference split into its document and the article, clause and point it names (O14), only where the
        article level answers (fused profiles with the article files); else the reference whole."""
        if not (self.fused and self.article_level) or ref in self.docs:
            return ref, None, None, None
        document, art, cl, pt = split_provision(ref)
        return (document, art, cl, pt) if art else (ref, None, None, None)

    # ---------------------------------------------------------------------------------------------- answers
    def check_answer(self, text: str, on: str | None = None, *, documents: bool = True) -> CitationReport:
        """Flag every citation of the answer on ``on`` (default today).

        - Default (``documents=True``): the answer's JSON citation block when it has one, else every law the text
          names, with or without an article ("Theo Bộ luật Lao động 10/2012/QH13", "Luật Đất đai 2013",
          "Điều N <law>"), and every bare document number. Real answers often cite a law without an article, so a
          guard must check those too.
        - ``documents=False``: only the provisions cited as "Điều N <law>" (or the JSON block), as the reference evaluation
          scores stale citations in its benchmark.
        - An ended law mentioned as such is flagged ``superseded_mention``, not stale: an end marker right after it
          ("<law> đã được thay thế bởi ...", "<law> (nay là ...)"), or a successor cited in the same sentence after
          a transition word ("trước đây theo <law>, nay theo <successor>"). A marker elsewhere never counts.
        - Any text is accepted (None, very long, lists); spans index the NFC-normalised text (-1 when unknown).
        """
        on = as_date(on)
        text = text if isinstance(text, str) else ("" if text is None else str(text))
        # the fused profiles read more citation forms (citations.fused_citations); profile vileon reads as the reference evaluation
        changed = changed_articles(self, on) if self.fused else None
        if self.fused:
            text = normalize_answer(text)        # "Ð" read as "Đ", one character for one: spans index the NFC text
        if documents:
            refs, ok = parse_contract(text, fused=self.fused)
            if not ok:
                refs = fused_citations(text, changed=changed) if self.fused else extract_text_citations(text)
                refs = refs + _bare_numbers(text, refs)
        else:
            refs, _ = answer_citations(text, fused=self.fused, changed=changed)
        body = V.nfc(text)
        spans = []
        pos = 0
        finder = _Finder(body)          # one per answer: no rescan of the answer per citation (FIX-CITE-1)
        for ref in refs:
            start, end, doc_start = _span(body, ref, pos, fused=self.fused, finder=finder)
            if start >= 0:
                pos = end
            spans.append((start, end, doc_start))
        starts = sorted(st for st, _, _ in spans if st >= 0)
        cache: dict[tuple[str, str | None, str | None], tuple[Resolution, Validity | None]] = {}
        items: list[tuple[CitedRef, int, int, int, Resolution, Validity | None]] = []
        for ref, (start, end, doc_start) in zip(refs, spans, strict=True):
            # an ambiguous number is narrowed only by an issuer or a date in its own clause: after the number, up to
            # the next citation or the end of the sentence (never a later sentence's "của Ủy ban ...")
            k = bisect.bisect_right(starts, start) if start >= 0 else len(starts)
            nxt = starts[k] if k < len(starts) else None
            window = _clause_after(body, end, nxt) if end > 0 else ""
            who = self._issuer_in_text(window) if window else None
            day = self._date_in_text(window) if window else None
            key = (ref.document, who and _issuer_key(who), day)
            if key not in cache:
                r = self.resolve(ref.document, on=on)
                if r.method == "number_ambiguous" and (who or day):
                    r2 = self.resolve(f"{ref.document} {window}", on=on)
                    if r2.doc_id:
                        r = r2
                cache[key] = (r, self.state(r.doc_id, on) if r.doc_id else None)
            items.append((ref, start, end, doc_start, *cache[key]))
        checks = []
        evals: dict[tuple[Any, ...], _Eval] = {}
        mentions: _Mentions | None = None
        for i, (ref, start, end, doc_start, r, v) in enumerate(items):
            ev = None
            if self.fused and v is not None and ref.article:     # the article level (profile vileon: never)
                ack = self._acknowledged(body, end, on) if end > 0 and v.state == "in_force" else _NO_ACK
                key = (v.doc_id, ref.article, ref.clause, ref.point, ack)
                ev = evals.get(key)
                if ev is None:
                    ev = evals[key] = self._article_eval(v, ref.article, ref.clause, ref.point, on, ack)
            flag = self._flag(r, v, ref, ev)
            if flag in ("ended", "article_repealed") and start >= 0:
                mentions = mentions or _Mentions(self, items)
                if flag == "ended" and self._superseded_mention(body, i, items, mentions):
                    flag = "superseded_mention"
                elif flag == "article_repealed" and ev is not None and self._repeal_mention(body, i, items, ev,
                                                                                            mentions):
                    flag = "superseded_mention"      # the answer says the unit was repealed: a mention, not stale
            written = " ".join(body[doc_start:end].split()) if doc_start >= 0 else ref.document
            # profile vileon reports what v0.3 reported: the article alone, never a clause or point (D4)
            checks.append(CitationCheck(written, start, end, ref.article, r, v, flag,
                                        self._suggestion(r, v, on, flag, ref, ev),
                                        ref.clause if self.fused else None, ref.point if self.fused else None,
                                        ev.av if ev is not None else None))
        return CitationReport(on, tuple(checks))

    def _acknowledged(self, body: str, end: int, on: str) -> tuple[frozenset[str], frozenset[str]]:
        """Amending documents the answer names right after a citation: "(được sửa đổi, bổ sung bởi <document>)",
        ", đã được sửa đổi theo <document>" (the documents, resolved), or "(sửa đổi, bổ sung năm 2017)" (the years)."""
        m = _ACK.match(body, end)
        if not m:
            return _NO_ACK
        rest = body[m.end(): m.end() + CLAUSE_CHARS]
        stop = _ACK_STOP.search(rest)
        window = rest[: stop.start()] if stop else rest
        docs: set[str] = set()
        for nm in _NUM_IN_TEXT.finditer(window):
            typ = None
            for tm in _LAW_TYPE.finditer(window[: nm.start()]):
                typ = tm.group(1)
            r = self.resolve(f"{typ} {nm.group(1)}" if typ else nm.group(1), on=on)
            docs.update([r.doc_id] if r.doc_id else r.candidates)
        years = frozenset() if docs else frozenset(re.findall(r"(?<![\d/])((?:19|20)\d{2})(?![\d/])", window))
        return (frozenset(docs), years) if docs or years else _NO_ACK

    def _superseded_mention(self, body: str, i: int, items: list, mentions: _Mentions | None = None) -> bool:
        """An ended law that is mentioned as such, not cited as governing:

        (a) an end marker predicates on the citation itself, right after it ("<law> đã được thay thế bởi ...",
            "<law> (nay là ...)", "<law> hiện đã hết hiệu lực từ ..."); or
        (b) the same sentence cites one of its successors, with a transition word between the two ("trước đây theo
            <law>, nay theo <successor>").

        A marker elsewhere in the sentence ("..., còn <other law> hết hiệu lực") never counts.
        """
        _, start, end, _, _, v = items[i]
        if v is None:
            return False
        mentions = mentions or _Mentions(self, items)
        if _END_MARKER.match(body[end:mentions.next_start(end, len(body))]):
            return True
        succ = mentions.successors.get(v.doc_id)
        if succ is None:                # canonical documents of the acts; once per document (SEM-22)
            succ = mentions.successors[v.doc_id] = {s for s, _, _ in self.successor_tuples(v.doc_id)}
        return self._transition_to(body, i, items, succ, mentions)

    def _repeal_mention(self, body: str, i: int, items: list, ev: _Eval, mentions: _Mentions) -> bool:
        """A repealed unit the answer says is repealed (SEM-5), as :meth:`_superseded_mention` reads an ended law: an
        end marker right after it ("Điều 6 <law> đã bị bãi bỏ từ …", "(đã bị bãi bỏ)", "hết hiệu lực từ …"), or the
        act that repealed it cited in the same sentence after a transition word."""
        _, start, end, _, _, _ = items[i]
        if _ARTICLE_END_MARKER.match(body[end:mentions.next_start(end, len(body))]):
            return True
        return ev.ending is not None and self._transition_to(body, i, items, {self._act_id(ev.ending.acting)},
                                                              mentions)

    def _transition_to(self, body: str, i: int, items: list, acts: set[str], mentions: _Mentions) -> bool:
        """Whether one of ``acts`` (canonical documents) is cited in the same sentence as citation ``i``, with a
        transition word between them; only those acts' citations are looked at (linear in the citations, SEM-22)."""
        _, start, end, _, _, _ = items[i]
        for s in acts:
            for j in mentions.by_act.get(s, ()):
                if j == i:
                    continue
                _, sj, ej, _, _, _ = items[j]
                lo, hi = (end, sj) if sj >= end else (ej, start)
                if lo <= hi and not _SENT_END.search(body[lo:hi]) and _TRANSITION.search(body[lo:hi]):
                    return True
        return False

    def _flag(self, r: Resolution, v: Validity | None, ref: CitedRef, ev: _Eval | None = None) -> str:
        """The document's flag; for a cited article of a document that may apply, ``phantom_article`` when it lacks
        the article (or not yet on the date), and, in force, the article's own verdict (``ev``: the article level,
        fused profiles; without it, profile vileon, the rule of v0.3)."""
        if v is None:
            return "ambiguous" if r.method.endswith("ambiguous") or r.candidates else "not_found"
        flag = FLAG_OF_STATE[v.state]
        if flag not in ("ok", "unknown", "conflict") or not ref.article:
            return flag
        if ev is None:
            return "phantom_article" if self._article_missing(v.doc_id, ref.article) else flag
        if ev.state in ("absent", "not_yet"):
            return "phantom_article"
        return ARTICLE_FLAG_OF_STATE[ev.flag_state] if flag == "ok" else flag

    def _article_missing(self, doc_id: str, article: str) -> bool:
        """The pack lists the document's articles (any segment, annexes included), the cited one is not among them,
        and no amendment could have inserted it (a document with amending events is never judged). Fused profiles:
        the documents of its act (:meth:`act_group`), as the article level reads them; profile vileon: the document."""
        group = self.act_group(doc_id)
        spans = [span for m in group if (span := self._art_doc.get(m))]
        if not spans:
            return False
        target = str(article).lower()
        if any(self._art_low[self._art_no[row]] == target for span in spans for row in range(*span)):
            return False
        return not any(e.kind in AMENDING for m in group for e in self.changes_in.get(m, ()))

    def _suggestion(self, r: Resolution, v: Validity | None, on: str, flag: str, ref: CitedRef,
                    ev: _Eval | None = None) -> str | None:
        if flag == "superseded_mention":
            return None
        # an article verdict's line starts the suggestion's sentence: its first letter in capitals (DOC-12)
        if ev is not None and flag in ARTICLE_ADVICE:
            return _sentence(ev.text) + ARTICLE_ADVICE[flag]
        if ev is not None and flag == "phantom_article" and ev.state == "not_yet":
            return _sentence(ev.text) + "."
        if v is None:
            if flag == "ambiguous" and r.method == "title_ambiguous":
                return "Tên và năm khớp nhiều văn bản: ghi rõ số hiệu."
            if flag == "ambiguous":
                return "Số hiệu trùng nhiều văn bản: ghi rõ cơ quan ban hành và ngày ban hành."
            return None
        if flag == "ended":
            cur = [s for s in self.current_successors(v.doc_id, on) if s in self.docs]
            live = [s for s in cur if self.in_force(s, on)]
            if live:
                return f"Văn bản thay thế còn hiệu lực tại ngày {on}: " + ", ".join(self.docs[s].label for s in live)
            if cur:   # the chain's last replacements, not in force on the date: name them with their own state
                return "Văn bản thay thế gần nhất: " + "; ".join(
                    f"{self.docs[s].label} ({self.validity_text(s, on)})" for s in cur)
            return f"Văn bản đã hết hiệu lực{f' từ {v.end}' if v.end else ''}; chưa xác định được văn bản thay thế."
        if flag == "not_issued":
            return f"Văn bản chưa được ban hành tại ngày {on}."
        if flag == "forthcoming":
            return f"Văn bản chưa có hiệu lực tại ngày {on}" + (f" (hiệu lực từ {v.start})." if v.start else ".")
        if flag == "suspended":
            return "Văn bản đang bị ngưng hiệu lực (theo vbpl.vn)."
        note = self._d9_note(v, on) if flag in ("conflict", "unknown") else None
        if note is not None:        # D9: the link or the ended act that made it a caution, named (FIX4-DOCLEVEL-2)
            if note[0] == "link":
                why = "Văn bản " + LINK_NOTE.format(act=self.short_label(note[1]), day=note[2])
                return why + " theo vbpl.vn, trong khi các nguồn khác ghi còn hiệu lực: kiểm tra trước khi dẫn chiếu."
            return ("Văn bản " + SPENT_NOTE.format(act=self.short_label(note[1]), day=note[2])
                    + ": kiểm tra xem văn bản còn được áp dụng hay không trước khi dẫn chiếu.")
        if flag == "conflict":
            return "Các nguồn ghi hiệu lực khác nhau: kiểm tra trên vbpl.vn trước khi dẫn chiếu."
        if flag == "phantom_article":
            return f"{v.label} không có Điều {ref.article}."
        return None

    def _d9_note(self, v: Validity, on: str) -> tuple[str, str, str] | None:
        """Why D9 made the document a caution on ``on`` ((rule, act, date): a "Bãi bỏ" link, or the ended act its
        content only amends), in the fused profiles; None otherwise (a report from another index included)."""
        if not self.fused or v.doc_id not in self.docs:
            return None
        return self._judged(self.docs[v.doc_id], on)[1]

    def _ending(self, av: ArticleValidity | None) -> ArticleChange | None:
        """The repeal that ended a repealed unit, as its line names it (SEM-11; the data's evaluation again). A unit
        this index cannot evaluate (a report from elsewhere): its last repeal of the unit or of a unit containing it."""
        if av is None:
            return None
        if self.fused and av.doc_id in self.docs:
            ending = self._article_eval(av.document, av.article, av.clause, av.point, av.on).ending
            if ending is not None:
                return self._change(ending)
        repeals = [ch for ch in av.changes if ch.op == "repealed" and _relation(
            av.article, av.clause, av.point, ch.article_no, ch.clause, ch.point) == 1]
        return repeals[-1] if repeals else None

    def repair_prompt(self, report: CitationReport) -> str | None:
        """One Vietnamese instruction to revise the answer to the law in force on the report's date; None when the
        report is ok. A repealed article is named with the act that repealed it and the date; cautions
        (``article_amended``, ``article_unverified``) never ask for a repair on their own."""
        bad = [c for c in report.citations
               if c.flag in ("ended", "not_issued", "suspended", "phantom_article", "article_repealed")]
        if not bad:
            return None
        articles = any(c.flag == "article_repealed" for c in bad)
        lines = [f"Kiểm tra hiệu lực tại ngày {report.on}: câu trả lời dẫn chiếu "
                 f"{'văn bản hoặc điều, khoản' if articles else 'văn bản'} không còn áp dụng được."]
        for c in bad:
            unit = unit_name(c.article, c.clause, c.point) if self.fused else f"Điều {c.article}"   # vileon: as v0.3
            what = f"{unit} {c.text}" if c.article else c.text
            # the repeal that ended the unit (the first of its final repealed stretch, as the suggestion names it)
            ending = self._ending(c.article_validity) if c.flag == "article_repealed" else None
            if ending is not None:
                lines.append(f"- {what}: bị bãi bỏ {self._when_phrase([ending])}.")
                continue
            state = c.validity.text if c.validity else c.flag
            lines.append(f"- {what}: {state}." + (f" {c.suggestion}" if c.suggestion else ""))
        lines.append(f"Hãy sửa câu trả lời: dẫn chiếu văn bản còn hiệu lực tại ngày {report.on}. Nếu sự việc xảy ra "
                     "khi văn bản cũ còn hiệu lực, hãy nói rõ vì sao văn bản cũ vẫn được áp dụng.")
        if articles:
            lines.append("Điều, khoản đã bị bãi bỏ: bỏ dẫn chiếu đó, hoặc dẫn chiếu quy định thay thế nếu có.")
        return "\n".join(lines)


PACK_ID_KEY = "vv_doc_id"          # the only field read as a pack id: a customer's own doc_id never is
REF_KEYS = ("ref", "reference", "number", "so_ky_hieu", "document")


def _default_ref(hit: Any) -> str:
    """What a hit names: a string is a reference; a mapping or object gives ``vv_doc_id`` (a pack id), else the first
    of ref, reference, number, so_ky_hieu, document, else its title. ``doc_id`` is never read: ViLeOn's ids are
    numeric strings, and so are many customers' own chunk ids."""
    if isinstance(hit, str):
        return hit

    def get(key: str) -> Any:
        return hit.get(key) if isinstance(hit, dict) else getattr(hit, key, None)

    for k in (PACK_ID_KEY, *REF_KEYS, "title"):
        if get(k):
            return str(get(k))
    return ""


def _default_issuer(hit: Any) -> str | None:
    if isinstance(hit, dict):
        return hit.get("issuer") or hit.get("co_quan_ban_hanh")
    return getattr(hit, "issuer", None)


@functools.lru_cache(maxsize=2048)
def _number_regex(number: str) -> re.Pattern[str]:
    """A document number as written anywhere in a text, spaces allowed around "/" and "-" (compiled once per number:
    the re module's own cache holds 512 patterns, fewer than the numbers a long audit meets)."""
    parts = re.split(r"\s*([/-])\s*", number)
    return re.compile(r"(?<![\w/])" + r"\s*".join(re.escape(x) for x in parts) + r"(?![\w])", re.I)


@functools.lru_cache(maxsize=4096)
def _words_regex(words: str, fused: bool) -> re.Pattern[str]:
    """A reference without a number as written in a text, its words apart by any blanks; in the fused profiles a year
    may follow "năm" ("Luật Mẫu năm 2017"). Compiled once per reference: the re module's own cache of 512 patterns
    is too small for an answer's references and articles, and compiling was most of a first check's time."""
    parts = [rf"(?:năm\s+)?{re.escape(t)}" if fused and re.fullmatch(r"(?:19|20)\d{2}", t) else re.escape(t)
             for t in words.split()]
    return re.compile(r"\s+".join(parts), re.I)


@functools.lru_cache(maxsize=4096)
def _article_regex(article: str, fused: bool) -> re.Pattern[str]:
    """ "Điều N" as written; the fused profiles read the number canonical, so "Điều 06" is Điều 6 there (D14)."""
    zeros = "0*" if fused and article[:1].isdigit() else ""
    return re.compile(rf"(?i)điều\s+{zeros}{re.escape(article)}(?![\w])")


_DIGIT_RUN = re.compile(r"(?<![\w/])[0-9]+")      # where a document number can begin (the number regex's own guard)
_LEAD_DIGITS = re.compile(r"[0-9]+")


class _Finder:
    """Where an answer's references sit, found without rescanning the answer for every citation (FIX-CITE-1: a list
    of articles that share one written law reference cost two scans of the whole answer per article). Every result
    is the one ``rx.search(body, pos) or rx.search(body)`` gives:

    - a search from a position is remembered with its match: a later search from a position up to that match's start
      gives the same match (a search finds the leftmost match), and one that found nothing finds nothing later on;
    - the search from the start is made once per regex;
    - a document number that starts with digits can only begin where a run of the same digits begins (the regex's
      own guard: no letter or "/" before it), so it is looked for there, from an index of the answer's digit runs
      built once, and confirmed by the regex itself (a few positions; past :data:`PROBES` the regex searches on)."""

    PROBES = 32

    __slots__ = ("_after", "_first", "_runs", "body")

    def __init__(self, body: str) -> None:
        self.body = body
        self._after: dict[tuple[str, int], tuple[int, re.Match[str] | None]] = {}
        self._first: dict[tuple[str, int], re.Match[str] | None] = {}
        self._runs: dict[str, list[int]] | None = None

    def _from(self, rx: re.Pattern[str], pos: int, digits: str | None) -> re.Match[str] | None:
        """``rx.search(body, pos)``."""
        if digits is None:
            return rx.search(self.body, pos)
        if self._runs is None:
            runs: dict[str, list[int]] = defaultdict(list)
            for m in _DIGIT_RUN.finditer(self.body):
                runs[m.group()].append(m.start())
            self._runs = runs
        starts = self._runs.get(digits, [])
        i = bisect.bisect_left(starts, pos)
        for k in range(i, min(i + self.PROBES, len(starts))):
            if (m := rx.match(self.body, starts[k])) is not None:
                return m
        return rx.search(self.body, starts[i + self.PROBES]) if i + self.PROBES < len(starts) else None

    def search(self, rx: re.Pattern[str], pos: int, digits: str | None = None) -> re.Match[str] | None:
        """``rx.search(body, pos) or rx.search(body)``; ``digits``: the digits a number regex starts with, if any."""
        key = (rx.pattern, rx.flags)
        seen = self._after.get(key)
        if seen is not None and seen[0] <= pos and (seen[1] is None or seen[1].start() >= pos):
            m = seen[1]
        else:
            m = self._from(rx, pos, digits)
            self._after[key] = (pos, m)
        if m is None:
            if key not in self._first:
                self._first[key] = self._from(rx, 0, digits)
            m = self._first[key]
        return m


def _span(body: str, ref: CitedRef, pos: int, *, fused: bool = False,
          finder: _Finder | None = None) -> tuple[int, int, int]:
    """Where the reference sits in the (NFC) text: anchored on its document number when it has one (the extracted
    reference may drop the law's name: "Bộ luật 45/2019/QH14"), else on its words. Returns (start, end, doc_start):
    the span widened back to its "Điều N", and where the document reference as written begins (-1s: not found).
    ``fused`` (the fused profiles): a law named with "năm" before its year ("Luật Mẫu năm 2017", extracted as "Luật
    Mẫu 2017") is found too, and an article number written with leading zeros ("Điều 06", read as 6: D14); profile
    vileon keeps v0.3's spans. ``finder`` (one per answer) finds the same matches faster."""
    num = _NUM_IN_TEXT.search(ref.document)
    digits = None
    if num:
        number = " ".join(num.group(1).split())
        rx = _number_regex(number)
        lead = _LEAD_DIGITS.match(number)
        digits = lead.group() if lead else None
    else:
        toks = ref.document.split()
        if not toks:
            return -1, -1, -1
        rx = _words_regex(" ".join(toks), fused)
    m = finder.search(rx, pos, digits) if finder is not None else (rx.search(body, pos) or rx.search(body))
    if not m:
        return -1, -1, -1
    doc_start = m.start()
    if num:   # back to the law's type when only its name stands between ("Bộ luật Lao động 45/2019/QH14")
        typ = None
        lo = max(0, m.start() - 120)
        for tm in re.finditer(r"(Bộ luật|Luật|Nghị định|Thông tư liên tịch|Thông tư|Nghị quyết liên tịch|Nghị quyết|"
                              r"Pháp lệnh|Quyết định|Hiến pháp)", body[lo:m.start()]):
            typ = tm
        if typ is not None and not any(ch in body[lo + typ.start():m.start()] for ch in "()[]\n;,."):
            doc_start = lo + typ.start()
    start = doc_start
    if ref.article:
        lo = max(0, doc_start - 240)
        last = None
        for am in _article_regex(ref.article, fused).finditer(body[lo:doc_start]):
            last = am
        if last is not None:
            start = lo + last.start()
    return start, m.end(), doc_start

# a sentence ends at . ! ? followed by a space or the end (not after "TP.", "TX.", "TT.", "Q.", "P."), at ; or \n
_SENT_END = re.compile(r"(?<!\bTP)(?<!\bTp)(?<!\bTX)(?<!\bTT)(?<!\bQ)(?<!\bP)[.!?](?=\s|$)|[;\n]")
CLAUSE_CHARS = 160


def _clause_after(body: str, end: int, next_start: int | None, limit: int = CLAUSE_CHARS) -> str:
    """The text right after a citation: up to the next citation or the end of the sentence, at most ``limit``."""
    stop = min(len(body), end + limit)
    if next_start is not None and end <= next_start < stop:
        stop = next_start
    seg = body[end:stop]
    m = _SENT_END.search(seg)
    return seg[: m.start()] if m else seg


# (a) right after the citation: a little filler ("(", "hiện", "nói trên", ...) then one of the end markers
_END_MARKER = re.compile(
    r"(?i)^[\s(\[\"“”'—–-]*(?:(?:nói trên|nêu trên|vừa nêu|này|cũ|hiện nay|hiện)[\s,]+)?(?:\(\s*)?"
    r"(?:đã\s+được\s+thay\s+thế|được\s+thay\s+thế\s+bởi|bị\s+thay\s+thế\s+bởi|đã\s+hết\s+hiệu\s+lực|"
    r"hết\s+hiệu\s+lực\s+(?:từ|kể\s+từ)|không\s+còn\s+hiệu\s+lực|đã\s+bị\s+bãi\s+bỏ|nay\s+là)")
# (b) between the old law and its successor, in one sentence
_TRANSITION = re.compile(r"(?i)\b(?:nay|thay\s+thế|thay\s+bằng|trước\s+đây)\b")
# A repealed article the answer says is repealed (fused profiles, SEM-5): (a) above plus the forms a provision takes
# ("Điều 6 <law> bị bãi bỏ từ …", "(đã được bãi bỏ)", "nay đã bị bãi bỏ"); never a partial repeal or expiry
_ARTICLE_END_MARKER = re.compile(
    r"(?i)^[\s,(\[\"“”'—–-]*(?:(?:nói trên|nêu trên|vừa nêu|này|cũ|hiện nay|hiện|nay)[\s,]+)?(?:\(\s*)?"
    r"(?:đã\s+được\s+thay\s+thế|được\s+thay\s+thế\s+bởi|bị\s+thay\s+thế\s+bởi|"
    r"(?:đã\s+)?hết\s+hiệu\s+lực(?!\s+(?:thi\s+hành\s+)?một\s+phần)|không\s+còn\s+hiệu\s+lực|"
    r"(?:đã\s+)?(?:bị|được)\s+bãi\s+bỏ(?!\s+một\s+phần)|nay\s+là)")


def _bare_numbers(text: str, refs: list[CitedRef]) -> list[CitedRef]:
    """Document numbers in the text that no extracted reference covers (tool output: "(45/2019/QH14)")."""
    seen = set()
    for r in refs:
        m = _NUM_IN_TEXT.search(r.document)
        if m:
            seen.add(V.docnum_key(m.group(1)))
    out = []
    for m in _NUM_IN_TEXT.finditer(V.nfc(text)):
        k = V.docnum_key(m.group(1))
        if k and k not in seen:
            seen.add(k)
            out.append(CitedRef(document=" ".join(m.group(1).split()), source="text"))
    return out
