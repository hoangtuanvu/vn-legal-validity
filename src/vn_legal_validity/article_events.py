"""Article-level change events: which article, clause and point of a document an amending document changes, and from
when, parsed from the amending documents' texts while a pack is built (``pack build --texts``).

Inputs: the pack's documents and events tables as built from ViLeOn and vbpl.vn (before an adopter's metadata, so
that ``pack overlay`` over such a pack equals ``pack build --metadata`` from the same sources), and a texts dataset in
the Hugging Face layout of tmquan/thuvienphapluat-vn-vbpl: shards ``documents-NNNNN-of-MMMMM.parquet`` whose ``id``
is the pack doc_id of a ViLeOn document and whose ``vn_text`` is the raw text. The texts are read one shard at a time;
each text is parsed and dropped at once, so the build never holds the texts.

Which text is an acting document's (:data:`ROUTES`, counted in ``stats.articles.texts.routes``):

- ``by_id``: the row whose id is its doc_id (a ViLeOn document);
- ``by_twin``: an amending act without one (a vbpl.vn row, say) takes the text of a ViLeOn document of its act group;
- ``by_crosswalk``: else the one text whose header (:func:`header_facts`: "Số: …", "…, ngày … tháng … năm …", the type
  line, the issuing body) gives the act's number, issue date, type and issuer (:class:`Crosswalk`);
- ``ambiguous``: different texts fit, or the text fits two acts, or it is another pack document's own text: none;
- ``none``: no text (an acting document without an amending event is not looked up: its changes could only be
  anchored by a whole replacement or repeal).

One text is parsed once per act: the changes are recorded under one acting document of the act (the holder: the
document whose own text it is, else the act's smallest acting id); its other acting documents take their coverage
statuses from the same parse.

Outputs hold ids, numbers, operation codes, dates and flags only, never text (NOTICE.md):

- ``article_events``: one row per kept change (:data:`EVENT_COLUMNS`, then the optional columns of
  :data:`OPTIONAL_EVENT_COLUMNS`: ``attached``, the unit is one of a regulation issued with the affected document,
  whose numbers the document's own first articles share; ``narrowed``, a change narrowed by its content, a scope or
  an exception; ``evidence_only`` and ``uncertain_from``, below), then, per acting document, its evidence rows;
- ``amendment_parses``: coverage, one row per (acting, affected) pair where the acting document has a document-level
  amending event on the affected one, or the parser produced kept changes for it, with a status (:data:`STATUSES`);
- the manifest's ``stats.articles``: counts, and every dropped change by reason (nothing is dropped silently).

Precision first: a parsed change is a change only when its target resolves to a pack document and a document-level
change event (any kind, either source) links the acting document's act group to that document's act group. A change
whose target resolves but that no event links is kept as an evidence row (``evidence_only``, D10) unless the text's
own facts of the target (issue date, type, and for a local number the issuing body) show another document: never a
change, never counted among them, never in a pair's coverage. A pair is ``parsed`` only when every instruction of the text for
its target was read and none of the text's instructions lost its target (AO-1). A change dated by its acting document
(not by an instruction's own date) whose text gives another whole-document effect date is certain only from the later
of the two dates, and ``uncertain_from`` holds the earlier one (D11, :func:`_dated`).

The parser is injectable (``parse``); the default is ``vn_legal_validity.amendments.parse_document``, whose results
this module reads by attribute (:class:`ParseResultLike`), so a stand-in with the same shape works too.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import polars as pl

from vn_legal_validity.issuers import bodies, is_local_number, same_body
from vn_legal_validity.pack import (
    AMENDING,
    AMENDMENT_PARSES,
    ARTICLE_EVENTS,
    PackError,
    read_table,
    sha256_file,
)
from vn_legal_validity.types import ARTICLE_OPS
from vn_legal_validity.vendor import vnlegal_text as V

# The article-level files' contract (their names: pack.OPTIONAL_FILES): this module writes them, the index reads
# them, and both take the columns, operations and statuses from here.
EVENT_COLUMNS = ("change_id", "acting_doc_id", "affected_doc_id", "article_no", "clause", "point", "op",
                 "effective_date", "acting_article_no", "method")
PARSE_COLUMNS = ("acting_doc_id", "affected_doc_id", "status", "n_changes", "method")
# Columns this build writes that older packs lack (format_version stays 1): a reader takes a missing column, or a
# null value, as its default (false, or none for a date).
# - ``attached`` (D1): the changed unit belongs to a regulation issued with the affected document ("Quy chế … ban
#   hành kèm theo …"), whose articles share their numbers with the document's own first articles (the parser's
#   ParsedChange.attached; read with getattr, so a parser without the field gives false).
# - ``narrowed`` (AO-5, D12): the parser read the change as narrowed by its content, a scope or an exception (a
#   repeal of part of what the unit says, stored as ``amended``): it tells such a change apart from a rewrite, so a
#   whole repeal of the unit by the same act is never absorbed by it (ParsedChange.narrowed, read with getattr).
# - ``evidence_only`` (D10): a change the parser read whose target is a pack document that no document-level event
#   links to the acting act, unless the facts the text writes of the target show another document
#   (_Resolver.contradicts).
#   Kept as evidence that the act may have changed the unit, never as a change: never counted among the changes
#   (stats.articles.evidence_only counts it apart), never in a pair's coverage, never a verdict of its own (a reader
#   may only withhold a verified ``ok`` by it).
# - ``uncertain_from`` (D11): the acting text's own whole-document effect date (ParseResult.effective_from) and the
#   date the build would use otherwise disagree; ``effective_date`` is the later one (from which the change is
#   certain) and ``uncertain_from`` the earlier one: between the two the change is uncertain (a caution).
ATTACHED, NARROWED, EVIDENCE_ONLY, UNCERTAIN_FROM = "attached", "narrowed", "evidence_only", "uncertain_from"
OPTIONAL_EVENT_COLUMNS: dict[str, Any] = {ATTACHED: pl.Boolean, NARROWED: pl.Boolean, EVIDENCE_ONLY: pl.Boolean,
                                          UNCERTAIN_FROM: pl.Utf8}
SCHEMAS: dict[str, dict[str, Any]] = {
    ARTICLE_EVENTS: {**{c: pl.Utf8 for c in EVENT_COLUMNS}, **OPTIONAL_EVENT_COLUMNS},
    AMENDMENT_PARSES: {"acting_doc_id": pl.Utf8, "affected_doc_id": pl.Utf8, "status": pl.Utf8,
                       "n_changes": pl.Int64, "method": pl.Utf8},
}
OPS = ARTICLE_OPS
PARSED, PARTIAL = "parsed", "partial"
STATUSES = (PARSED, PARTIAL, "no_items", "no_text", "unresolved")
ID_COLUMNS = frozenset({"change_id", "acting_doc_id", "affected_doc_id"})     # pack doc ids, checked as such
NULLABLE = frozenset({"clause", "point", "effective_date", "acting_article_no", UNCERTAIN_FROM})
MAX_VALUE_CHARS = 40          # the text guard: every other string is a number, a code or a date
# The form of every value that is not a doc id (the builder keeps only such values; publishing checks them again).
FORMS = {
    "article_no": r"^[0-9]{1,4}[a-zđ]?$",
    "clause": r"^[0-9]{1,4}[a-zđ]?$",
    "point": r"^[a-zđ][0-9]{0,2}$",
    "acting_article_no": r"^[0-9]{1,4}[a-zđ]?$",
    "op": "^(" + "|".join(OPS) + ")$",
    "status": "^(" + "|".join(STATUSES) + ")$",
    "effective_date": r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
    UNCERTAIN_FROM: r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
    "method": r"^[A-Za-z0-9][A-Za-z0-9._-]{0,39}$",
}
# A parser's reason for an instruction whose target document it could not name (contract §4): such an instruction
# belongs to no pair, so it leaves every pair of its acting act short of ``parsed`` (AO-1, D10).
NO_TARGET = "no_target_doc"
SELF_REFERENCE = "self_reference"     # the acting text's own units: never another document's change
# What may tell an evidence row's document apart from the one its text names (_Resolver.contradicts): a written issue
# date this far from the recorded one is another document's (records are sometimes off by a day or a few); from the day
# Vietnam's provinces merged (63 became 34), a province's act may change an act of a province it absorbed.
DATE_SLACK_DAYS = 31
PROVINCES_MERGED = "2025-07-01"
TEXTS_DATASET = "tmquan/thuvienphapluat-vn-vbpl"
# The dataset card licenses its metadata under CC BY 4.0 and says the document bodies are © thuvienphapluat.vn; the
# build parses the bodies (vn_text) and keeps only what it derives from them (NOTICE.md).
TEXTS_LICENCE = ("CC BY 4.0 for the dataset's metadata (its card); the document bodies are © thuvienphapluat.vn: the "
                 "pack keeps only numbers, operation codes, dates and ids derived from them, never their text")
TEXTS_ATTRIBUTION = ("TMQuan, Vietnamese Legal Documents (thuvienphapluat-vn-vbpl), via Hugging Face "
                     f"{TEXTS_DATASET}; texts from thuvienphapluat.vn (THƯ VIỆN PHÁP LUẬT). The pack keeps the "
                     "article-level changes parsed from them (numbers, operation codes, dates), never their text")
ROUTES = ("by_id", "by_twin", "by_crosswalk", "ambiguous", "none")
TEXTS_NOTE = ("How texts were matched to acting documents (stats.articles.texts.routes): by_id, the row whose id is "
              "the document's doc_id (ViLeOn's documents); by_twin, an amending act without one takes the text of a "
              "ViLeOn document of its act group; by_crosswalk, else the one text whose header (\"Số: …\", \"…, ngày … "
              "tháng … năm …\", the type line, the issuing body) gives the act's number key and issue date, the same "
              "type family and, for a local number, the same issuing body as vbpl.vn's row; ambiguous, different "
              "texts fit, or the text fits two acts or is another document's own: no text; none, no text (an "
              "acting document without an amending event is not looked up)")
SHARD_GLOB = "documents-*.parquet"
_SHARD = re.compile(r"^documents-(\d{5})-of-(\d{5})\.parquet$")
_REVISION = re.compile(r"^[0-9a-f]{40}$")
_SAFE_REVISION = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._-]{0,63}$")
_COMMIT = re.compile(r"^[0-9A-Fa-f]{7,40}$")       # a commit (or a prefix of one) pins the texts; a branch or tag moves
_NUMBER = re.compile(r"0*([0-9]{1,4})([a-zđ]?)")
_POINT = re.compile(r"[a-zđ][0-9]{0,2}")
_ISO = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_REASON = re.compile(r"[a-z][a-z0-9_]{0,39}")
# What the manifest counts a parser's reason as when it is not a snake_case code (text, a number, …): a name no parser
# reason resembles (the parser's own "unrecognized" means an instruction in a form it does not read).
INVALID_REASON = "invalid_reason"
_PROGRESS_EVERY = 16          # shards between progress lines
_EXAMPLES = 10


# ------------------------------------------------------------------------------------------- the parser's shape
class TargetLike(Protocol):
    """A document the text changes, as written (amendments.TargetRef)."""

    @property
    def number(self) -> str | None: ...
    @property
    def issue_date(self) -> str | None: ...
    @property
    def doc_type(self) -> str | None: ...
    @property
    def title(self) -> str | None: ...


class ChangeLike(Protocol):
    """One changed unit (amendments.ParsedChange). Its optional ``attached`` (bool, D1) and ``narrowed`` (bool, AO-5)
    are read with getattr: a parser without them gives false (:func:`_flag`)."""

    @property
    def article_no(self) -> str: ...
    @property
    def clause(self) -> str | None: ...
    @property
    def point(self) -> str | None: ...
    @property
    def op(self) -> str: ...
    @property
    def acting_article_no(self) -> str | None: ...
    @property
    def effective_date(self) -> str | None: ...


class TargetParseLike(Protocol):
    """The changes the text makes to one target (amendments.TargetParse)."""

    @property
    def target(self) -> TargetLike: ...
    @property
    def changes(self) -> Sequence[ChangeLike]: ...
    @property
    def items_seen(self) -> int: ...
    @property
    def unparsed(self) -> Sequence[str]: ...


class ParseResultLike(Protocol):
    """A parsed document (amendments.ParseResult). Its optional ``effective_from`` (the text's own whole-document
    effect date, ISO, or None; D11) is read with getattr: a parser without it gives none."""

    @property
    def targets(self) -> Sequence[TargetParseLike]: ...
    @property
    def method(self) -> str: ...


Parser = Callable[[str], ParseResultLike]


@dataclass(frozen=True)
class ArticleTables:
    """What :func:`build_article_events` made: the two tables and the manifest's ``stats.articles``."""

    events: pl.DataFrame
    parses: pl.DataFrame
    stats: dict[str, Any]


# --------------------------------------------------------------------------------------------------- the texts
def text_shards(texts_dir: str | Path) -> list[Path]:
    """The shards of a texts dataset in the Hugging Face layout (``documents-NNNNN-of-MMMMM.parquet`` in the folder,
    or in its ``data/``), in order. PackError when there are none, when a name has another form, or when a shard is
    missing or a broken link (an incomplete download would otherwise read as documents without a text)."""
    d = Path(texts_dir).expanduser()
    if not d.is_dir():
        raise PackError(f"{d}: no such folder (--texts: the {TEXTS_DATASET} dataset)")
    found = sorted(d.glob(SHARD_GLOB))
    if not found and (d / "data").is_dir():
        found = sorted((d / "data").glob(SHARD_GLOB))
    if not found:
        raise PackError(f"{d}: no {SHARD_GLOB} shards (--texts: the {TEXTS_DATASET} dataset in the Hugging Face "
                        "layout)")
    totals, indexes = set(), set()
    for p in found:
        m = _SHARD.match(p.name)
        if m is None:
            raise PackError(f"{p}: not a shard name of the form documents-NNNNN-of-MMMMM.parquet")
        if not p.is_file():
            raise PackError(f"{p}: a broken link or not a file (an incomplete download?)")
        indexes.add(int(m[1]))
        totals.add(int(m[2]))
    if len(totals) != 1:
        raise PackError(f"{d}: the shards disagree on their number ({sorted(totals)}): a mix of two revisions?")
    total = totals.pop()
    missing = sorted(set(range(total)) - indexes)
    if missing or len(indexes) != total:
        shown = ", ".join(f"{i:05d}" for i in missing[:5]) + (" …" if len(missing) > 5 else "")
        raise PackError(f"{d}: {len(indexes)} of {total} shards (missing {shown or 'none'}): an incomplete download")
    return found


def texts_revision(texts_dir: str | Path, revision: str | None) -> str:
    """The texts dataset's revision, in lower case (a commit's own spelling, as Hugging Face names snapshot folders,
    so one revision always gives one pack name): ``revision`` when given (a commit, 7 to 40 hexadecimal characters, in
    either case), else the folder's name when it is a Hugging Face snapshot folder (40 hex characters). With a
    snapshot folder, ``revision`` must name the folder's commit (the whole 40 characters or a prefix of them, DOC-15)
    and the folder's full name is recorded. PackError otherwise: the revision names the pack and is its provenance, so
    it is never guessed, and a branch or tag name ("main", "v1.0") or a number too short to pin a commit ("7") is
    refused (FIX-OPS-2)."""
    d = Path(texts_dir).expanduser()
    snapshot = next((n for n in (d.name, d.resolve().name) if _REVISION.fullmatch(n)), None)
    if revision is not None and revision.strip():
        rev = revision.strip()
        if not _SAFE_REVISION.fullmatch(rev):
            raise PackError(f"--texts-revision {rev!r}: letters, digits, '.', '_' and '-' only (it names the pack)")
        if not _COMMIT.fullmatch(rev):
            raise PackError(f"--texts-revision {rev}: give the commit of the {TEXTS_DATASET} revision the folder holds "
                            "(7 to 40 hexadecimal characters; the full 40 is best): it names the pack and is its "
                            "provenance, and a branch or tag name moves")
        if snapshot is not None and not snapshot.startswith(rev.lower()):
            raise PackError(f"--texts-revision {rev} differs from the revision the snapshot folder is named by "
                            f"({snapshot})")
        return snapshot if snapshot is not None else rev.lower()
    if snapshot is not None:
        return snapshot
    raise PackError(f"{d}: give --texts-revision (the {TEXTS_DATASET} revision the folder holds; it names the pack): "
                    "the folder is not a Hugging Face snapshot folder named by its 40-character revision")


def texts_source(shards: Sequence[Path], revision: str) -> dict[str, Any]:
    """The manifest's record of the texts dataset: its revision, every shard's sha256 and how texts were matched."""
    return {"name": "texts", "dataset": TEXTS_DATASET, "revision": revision, "licence": TEXTS_LICENCE,
            "attribution": TEXTS_ATTRIBUTION, "note": TEXTS_NOTE, "inputs": {p.name: sha256_file(p) for p in shards}}


def _shard_frame(f: Path, query: Callable[[pl.LazyFrame], pl.LazyFrame]) -> pl.DataFrame:
    """One texts shard read through ``query`` (the scan's filter and select). A shard whose footer reads but whose data
    polars cannot decode (a damaged page, a text that is not UTF-8, a binary column of another encoding) stops the build
    with a PackError naming the shard, before anything is written: the remedy is a fresh download of that shard."""
    try:
        return query(pl.scan_parquet(f)).collect()
    except (pl.exceptions.PolarsError, OSError) as e:
        cause = (str(e).strip().splitlines() or [""])[0][:160]
        raise PackError(f"{f}: this texts shard cannot be read ({type(e).__name__}: {cause}); download it again "
                        f"(the {TEXTS_DATASET} revision the folder holds)") from None


def _read_texts(shards: Sequence[Path], wanted: Sequence[str], handle: Callable[[str, str], None],
                log: Callable[[str], None]) -> dict[str, int]:
    """Call ``handle(doc_id, text)`` for each wanted document's text, shard by shard: a lazy scan per shard reads the
    ``id`` column, keeps the wanted rows and only then their ``vn_text``. The first row of an id wins (shards in
    order); empty texts count as none. A shard that cannot be decoded is a PackError (:func:`_shard_frame`)."""
    want = list(wanted)
    seen: set[str] = set()
    counts = {"shards": len(shards), "rows_read": 0, "duplicate_ids": 0, "empty_texts": 0}
    for i, f in enumerate(shards, 1):
        df = _shard_frame(f, lambda lf: lf.filter(pl.col("id").cast(pl.Utf8).is_in(want))
                          .select(pl.col("id").cast(pl.Utf8), pl.col("vn_text").cast(pl.Utf8, strict=False)))
        for doc_id, text in df.iter_rows():
            counts["rows_read"] += 1
            if doc_id in seen:
                counts["duplicate_ids"] += 1
                continue
            seen.add(doc_id)
            if text is None or not text.strip():
                counts["empty_texts"] += 1
                continue
            handle(doc_id, text)
        del df
        if i % _PROGRESS_EVERY == 0 and i < len(shards):
            log(f"texts: {i} of {len(shards)} shards read, {len(seen):,} of {len(want):,} texts found")
    return counts


# -------------------------------------------------------------------------------------------- the crosswalk
HEAD_CHARS = 3000             # a header is read from the text's first characters only
_QUICK_CHARS = 1500           # the number pre-check's (header_key)
_CITED_BEFORE = 40            # "… kèm theo Quyết định số: X" this close before a number: a cited act, not the text's
_ANCHOR = re.compile(r"[Ss]\s?ố\s*(?:hiệu)?\s*[:：]")
_SPLIT_SO = re.compile(r"\bS ố\b")
_SPACED_NUMBER = re.compile(r"(Số\s*(?:hiệu)?\s*[:：]\s*)(\d(?:\s?\d){0,4})(?=\s*/)")
_BODY = re.compile(r"\b(?:Căn\s+cứ|CĂN\s+CỨ|Xét\s+đề\s+nghị|Theo\s+đề\s+nghị|Điều\s+1\b|ĐIỀU\s+1\b|Chương\s+I\b"
                   r"|CHƯƠNG\s+I\b)")
_MOTTO = re.compile(r"C\s*Ộ\s*N\s*G\s+H\s*(?:Ò\s*A|O\s*À)|DÂN\s+CHỦ\s+CỘNG|Độc\s+lập\s*[-–]")
_CITED = re.compile(r"(?i)theo|kèm")
_NUMBER_PREFIX = re.compile(r"(?i)^\s*số\s*(?:hiệu)?\s*[:：]?\s*")
_HEADER_TYPES = (("BỘ LUẬT", "luật"), ("LUẬT", "luật"), ("PHÁP LỆNH", "pháp lệnh"), ("SẮC LỆNH", "sắc lệnh"),
                 ("LỆNH", "lệnh"), ("HIẾN PHÁP", "hiến pháp"), ("NGHỊ QUYẾT LIÊN TỊCH", "nghị quyết"),
                 ("NGHỊ QUYẾT", "nghị quyết"), ("NGHỊ ĐỊNH", "nghị định"), ("THÔNG TƯ LIÊN TỊCH", "thông tư"),
                 ("THÔNG TƯ LIÊN BỘ", "thông tư"), ("THÔNG TƯ", "thông tư"), ("QUYẾT ĐỊNH", "quyết định"),
                 ("CHỈ THỊ", "chỉ thị"), ("VĂN BẢN HỢP NHẤT", "văn bản hợp nhất"))
_TYPE_LINE = re.compile(r"(?<!\w)(" + "|".join(re.escape(t) for t, _ in sorted(_HEADER_TYPES, key=lambda x: -len(x[0])))
                        + r")(?!\w)")
_TYPE_FAMILY = dict(_HEADER_TYPES)
_FAMILIES = {"bộ luật": "luật", "thông tư liên tịch": "thông tư", "thông tư liên bộ": "thông tư",
             "nghị quyết liên tịch": "nghị quyết"}


def crosswalk_family(doc_type: str | None) -> str | None:
    """A document type's family as the crosswalk compares them: a code ("Bộ luật") is a "Luật" to some sources, a
    joint circular ("Thông tư liên tịch", "Thông tư liên bộ") a "Thông tư", a joint resolution a "Nghị quyết"."""
    t = _norm(doc_type)
    return _FAMILIES.get(t, t) or None


def number_key(number: str | None) -> str | None:
    """A document number as a source writes it -> its key (docnum_key); a leading "Số:" is dropped (some vbpl.vn rows
    write "Số: 29/2020/QĐ-UBND")."""
    if not number:
        return None
    return V.docnum_key(_NUMBER_PREFIX.sub("", V.nfc(number))) or None


def _flat(text: str) -> str:
    """Hard wraps and runs of white space as one space, and two artefacts of the number line mended ("S ố:",
    "Số: 1 56 /2018/…")."""
    flat = _SPLIT_SO.sub("Số", " ".join(text.split()))
    return _SPACED_NUMBER.sub(lambda m: m.group(1) + m.group(2).replace(" ", ""), flat)


def header_key(text: str) -> str | None:
    """The number key a text's header gives, from its first :data:`_QUICK_CHARS` characters: the scan's quick
    pre-check (:func:`header_facts` reads a text only when its key is one an act needs). The first "Số: …" with a
    number, as :func:`header_facts` takes it."""
    head = text[:_QUICK_CHARS]
    a = _ANCHOR.search(head)
    if a is None:
        return None
    m = V.HEADER_NUM.search(_flat(head[max(0, a.start() - 60):]))
    return number_key(m.group(1)) if m else None


@dataclass(frozen=True)
class HeaderFacts:
    """What a text's header says of the text itself: its number key, issue date, type family and issuing body."""

    key: str
    issued: str | None
    family: str | None
    issuer: str | None


def _issuer_line(s: str) -> str | None:
    """The issuing body as the header writes it (the lines before the motto): separators dropped, stray characters
    before its first capital letter dropped ("eỦY BAN …"), split syllables mended ("HỘI Đ Ồ NG")."""
    s = " ".join(re.sub(r"[-*_=.]{2,}", " ", s).split())
    first = next((i for i, ch in enumerate(s) if ch.isupper()), len(s))
    s, _ = V.repair_split_syllables(s[first:])
    return s.strip(" -*_=.,;:") or None


def header_facts(text: str) -> HeaderFacts | None:
    """The facts a text's header gives of the text, None when it gives no number of its own. The header is the text
    before the body ("Căn cứ …", "Điều 1", "Chương I", …) in the first :data:`HEAD_CHARS` characters. Its number is
    the first "Số: …" ("Số hiệu: …", "Luật số: …"), taken only after the national motto ("CỘNG HÒA XÃ HỘI CHỦ NGHĨA
    VIỆT NAM", "Độc lập - …") and never right after "theo"/"kèm" (a standard or a regulation citing the act that
    issues it: "Ban hành kèm theo Quyết định số: …"); the issue date is the first "ngày … tháng … năm …" after it; the
    type the first type line after that ("QUYẾT ĐỊNH", "THÔNG TƯ LIÊN TỊCH", …); the issuer the lines before the
    motto."""
    flat = _flat(text[:HEAD_CHARS])
    body = _BODY.search(flat)
    region = flat[:body.start()] if body else flat
    m = V.HEADER_NUM.search(region)
    motto = _MOTTO.search(region)
    if m is None or motto is None or motto.start() >= m.start() \
            or _CITED.search(region[max(0, m.start() - _CITED_BEFORE):m.start() + 1]):
        return None
    key = number_key(m.group(1))
    if key is None:
        return None
    d = V.DATE_VN.search(region, m.end())
    t = _TYPE_LINE.search(region, d.end() if d else m.end())
    return HeaderFacts(key, V.mkdate(*d.groups()) if d else None, _TYPE_FAMILY[t.group(1)] if t else None,
                       _issuer_line(region[:motto.start()]))


def _digest(text: str) -> str:
    """Two copies of one text (a page and its translation page carry the same Vietnamese text) have one digest."""
    return hashlib.blake2b(" ".join(text.split()).encode("utf-8"), digest_size=16).hexdigest()


@dataclass(frozen=True)
class _Candidate:
    text_id: str
    family: str | None
    issuer: str | None
    digest: str


class Crosswalk:
    """Texts by the facts their headers give (:meth:`add`), and the text of an act (:meth:`match`).

    The candidates are the texts whose header gives the act's number key and issue date. One is kept when its type
    family is the act's (both known and equal for a number without a type code, :func:`_typeless`, which the
    National Assembly gives its laws and resolutions alike; not two different families otherwise) and its issuing
    body is not another body (and is the act's for a local number, which provinces share:
    :func:`vn_legal_validity.issuers.is_local_number`). One text kept, or copies of one text, is the act's text (the
    smallest id of the copies); different texts are ``ambiguous``; none, ``none``."""

    def __init__(self) -> None:
        self._by: dict[tuple[str, str], list[_Candidate]] = defaultdict(list)
        self._ids: set[str] = set()

    def __len__(self) -> int:
        return len(self._ids)

    def add(self, text_id: str, facts: HeaderFacts, digest: str) -> bool:
        """Index a text (False for a text without an issue date, or an id already indexed: the first row wins)."""
        if facts.issued is None or text_id in self._ids:
            return False
        self._ids.add(text_id)
        self._by[(facts.key, facts.issued)].append(_Candidate(text_id, facts.family, facts.issuer, digest))
        return True

    def match(self, key: str, issued: str, family: str | None, issuer: str | None) -> tuple[str | None, str]:
        """(text id, how) for an act: how is ``match``, ``copies`` (several copies of one text), ``ambiguous`` or
        ``none``; the id is None unless a text fits."""
        typeless, local = _typeless(key), is_local_number(key)
        kept = []
        for c in self._by.get((key, issued), ()):
            if typeless and not (family and c.family and family == c.family):
                continue
            if not typeless and family and c.family and family != c.family:
                continue
            same = same_body(issuer, c.issuer)
            if same is False or (local and same is not True):
                continue
            kept.append(c)
        if not kept:
            return None, "none"
        if len({c.digest for c in kept}) > 1:
            return None, "ambiguous"
        return min(kept, key=lambda c: (len(c.text_id), c.text_id)).text_id, "match" if len(kept) == 1 else "copies"


def _scan_texts(shards: Sequence[Path], have: set[str], keys: set[str],
                log: Callable[[str], None]) -> tuple[set[str], Crosswalk, dict[str, int]]:
    """One pass over every shard, before any text is parsed: which documents of ``have`` have a text (the first row of
    an id wins; an empty text is none and counted, as :func:`_read_texts` reads them), and the :class:`Crosswalk` of
    the texts whose header number is one of ``keys`` (a text's header is read only when :func:`header_key` gives
    such a number). Nothing is read when there is nothing to look for."""
    present: set[str] = set()
    first: set[str] = set()
    xw = Crosswalk()
    counts = {"rows_scanned": 0, "headers_read": 0, "empty_texts": 0}
    if not have and not keys:
        return present, xw, {**counts, "candidates": 0}
    want = sorted(have)
    for i, f in enumerate(shards, 1):
        df = _shard_frame(f, lambda lf: lf.select(pl.col("id").cast(pl.Utf8),
                                                  pl.col("vn_text").cast(pl.Utf8, strict=False)))
        counts["rows_scanned"] += df.height
        if want:
            mine = df.filter(pl.col("id").is_in(want)).select(
                "id", (pl.col("vn_text").is_null() | (pl.col("vn_text").str.strip_chars() == "")).alias("empty"))
            for doc_id, empty in mine.iter_rows():
                if doc_id not in first:
                    first.add(doc_id)
                    if empty:
                        counts["empty_texts"] += 1
                    else:
                        present.add(doc_id)
        if keys:
            texts = df["vn_text"]
            for j, (text_id, head) in enumerate(zip(df["id"].to_list(), texts.str.slice(0, _QUICK_CHARS).to_list(),
                                                    strict=True)):
                if text_id is None or not head or (key := header_key(head)) is None or key not in keys:
                    continue
                counts["headers_read"] += 1
                text = texts[j]
                facts = header_facts(text)
                if facts is not None and facts.key == key:
                    xw.add(text_id, facts, _digest(text))
        del df
        if i % _PROGRESS_EVERY == 0 and i < len(shards):
            log(f"texts: {i} of {len(shards)} shards scanned, {len(xw):,} crosswalk candidates")
    counts["candidates"] = len(xw)
    return present, xw, counts


# ----------------------------------------------------------------------------------------------- act groups
@dataclass(frozen=True)
class ActGroups:
    """One act can be several pack documents (a ViLeOn document and vbpl.vn rows the crosswalk could not pair one to
    one, such as two vbpl rows of one law). ``of``: doc id -> group id, for the documents of a group of several;
    every other document is its own group (:meth:`group`)."""

    of: dict[str, str]
    members: dict[str, tuple[str, ...]]
    split: int                  # (number, date) sets not kept whole by their issuers (two bodies, a local number's
    #                             document naming none): each body's documents may still be one act of their own
    by_type: int = 0            # (number, date) groups divided by document type (a number without a type code)
    two_acts: int = 0           # sets whose titles name two acts (number collisions): kept apart
    no_number: int = 0          # sets keyed by a placeholder without a digit ("KHONGSO", không số): never one act

    def group(self, doc_id: str) -> str:
        return self.of.get(doc_id) or f"d:{doc_id}"

    def docs(self, gid: str) -> tuple[str, ...]:
        return self.members.get(gid) or ((gid[2:],) if gid.startswith("d:") else ())


# A group key must be a document number: "KHONGSO" (không số: no number) is a placeholder that documents without a
# number share, and such documents issued on one day are not one act (the index's rule for document-level fusion too).
_NUMBERED = re.compile(r"\d")


def _body_clusters(key: str, issuers: Sequence[str | None]) -> tuple[list[list[int]], bool]:
    """The documents of one (number, date) that are one act by their issuers, as clusters of two or more (positions in
    ``issuers``), and whether the whole set is one act. The documents that name a body are clustered by
    :func:`vn_legal_validity.issuers.same_body`; a cluster is kept only when every two of its documents name the same
    body (a joint issuer linking two bodies makes none). A document that names no body (a ViLeOn document) joins the
    one cluster there is, for a number that is not local; a local number (…/QĐ-UBND, which provinces share and may
    issue on the same day) needs every document to name its body, so such a document stays apart."""
    named = [i for i, s in enumerate(issuers) if bodies(s)]
    root = {i: i for i in named}

    def find(i: int) -> int:
        while root[i] != i:
            root[i] = root[root[i]]
            i = root[i]
        return i

    for n, a in enumerate(named):
        for b in named[n + 1:]:
            if same_body(issuers[a], issuers[b]) is True:
                root[find(a)] = find(b)
    parts: dict[int, list[int]] = defaultdict(list)
    for i in named:
        parts[find(i)].append(i)
    comps = sorted(parts.values())
    kept = [c for c in comps if all(same_body(issuers[a], issuers[b]) is True for n, a in enumerate(c) for b in c[n + 1:])]
    unnamed = [i for i in range(len(issuers)) if i not in root]
    if unnamed and not is_local_number(key):
        if not comps:
            kept = [unnamed]
        elif len(comps) == 1 and kept:
            kept = [sorted(kept[0] + unnamed)]
    clusters = [c for c in kept if len(c) > 1]
    return clusters, len(clusters) == 1 and len(clusters[0]) == len(issuers)


def _one_act(key: str, issuers: Sequence[str | None]) -> bool:
    """Whether documents with one number key and one issue date are one act by their issuers (:func:`_body_clusters`):
    for a local number only when every document names its body and all name the same one; for any other number unless
    two of them name two bodies (a ViLeOn document names none)."""
    return _body_clusters(key, issuers)[1]


def _typeless(key: str) -> bool:
    """A number whose last part names its issuer only ("18/2008/QH12", "5/2010/UBTVQH12", "20/LCT"): the National
    Assembly's laws, codes and resolutions (its Standing Committee's ordinances and resolutions, …) are numbered
    apart, so one such number and date can be two acts, told apart by their type. A number with a type code
    ("…/NĐ-CP", "…/TT-BTC", "…/QĐ-UBND") is one act whatever type a source labels it ("Thông tư" or "Thông tư liên
    tịch" of one "…/TT-LB")."""
    return "-" not in key.rsplit("/", 1)[-1]


def _family(doc_type: str | None) -> str:
    t = _norm(doc_type)
    return "luật" if t == "bộ luật" else t       # a code is labelled "Luật" by some rows


def _by_type(key: str, types: Sequence[str | None]) -> list[list[int]]:
    """The documents of one (number, date) (positions in ``types``) split by type family when the number has no type
    code (:func:`_typeless`) and they name two families; a document without a type then joins no family (it stays
    apart)."""
    families = {_family(t) for t in types} - {""}
    if len(families) < 2 or not _typeless(key):
        return [list(range(len(types)))]
    parts: dict[str, list[int]] = {}
    for i, t in enumerate(types):
        parts.setdefault(_family(t) or f"?{i}", []).append(i)
    return [parts[f] for f in sorted(parts)]


# ------------------------------------------------------------------------------------- titles of two acts
# Titles, for telling two acts that share a number apart (:func:`two_acts`; the index's document-level fusion uses the
# same rule): drafting and issuer words (without diacritics) say nothing of what an act is about; an English title is
# a vbpl.vn record of the act's translation.
_TITLE_STOP = frozenset({
    "ban", "hanh", "quy", "dinh", "huong", "dan", "thi", "chi", "tiet", "mot", "dieu", "cac", "nhung", "cua", "cho",
    "tai", "voi", "theo", "trong", "viec", "nam", "ngay", "thang", "luat", "nghi", "thong", "lien", "tich", "quyet",
    "phap", "lenh", "sac", "sua", "doi", "sung", "chu", "chinh", "phu", "viet", "cong", "hoa", "quoc", "hoi", "vien",
    "kiem", "sat", "nhan", "toi", "cao", "toa", "tinh", "thanh", "pho", "truong"})
_EN_TITLE = re.compile(r"(?i)\b(?:the|of|on|and|for|decision|circular|decree|regarding|issuance|promulgating)\b")
SUBJECT_WORDS = 3             # a title with fewer subject words says too little to tell two acts apart
ONE_ACT_SHARE = (1, 3)        # act groups (one number, one day): two acts when titles share at most a third
CROSSWALK_SHARE = (1, 2)      # the crosswalk's unique-number stage (no shared day): at most a half


def title_subject(title: str | None) -> frozenset[str] | None:
    """The words a title says its act is about (no diacritics, no numbers, no drafting or issuer words); None for an
    English title."""
    t = V.nfc(title or "")
    if len(_EN_TITLE.findall(t)) >= 3:
        return None
    s = re.sub(r"\S*\d\S*", " ", V.strip_diacritics(t).lower())
    return frozenset(w for w in re.findall(r"[a-z]{3,}", s) if w not in _TITLE_STOP)


def two_acts(titles: Iterable[str | None], share: tuple[int, int] = ONE_ACT_SHARE) -> bool:
    """Whether titles of documents that share a number name two acts: two Vietnamese titles of
    :data:`SUBJECT_WORDS` subject words or more that share at most ``share`` (a fraction) of the shorter one's. One
    number and one day (an act group, :data:`ONE_ACT_SHARE`): in the 2026-12 pack this keeps 13 sets apart, each of
    them two or more acts that share the number (a set that also holds two copies of one of its acts stays apart as a
    whole, as the index's document-level fusion has it). The crosswalk's unique-number stage (two issue dates,
    :data:`CROSSWALK_SHARE`): the 18 pairs it refuses in that pack are two acts by their texts, and every pair of one
    act whose titles can be compared shares more than seven tenths."""
    num, den = share
    subjects = [s for t in titles if (s := title_subject(t)) is not None and len(s) >= SUBJECT_WORDS]
    return any(len(a & b) * den <= num * min(len(a), len(b)) for i, a in enumerate(subjects) for b in subjects[i + 1:])


Candidate = tuple[str, str, Sequence[str], Sequence[str | None], Sequence[str | None]]
Candidates = Iterable[Candidate | tuple[str, str, Sequence[str], Sequence[str | None], Sequence[str | None],
                                        Sequence[str | None]]]


def act_groups(docs: pl.DataFrame) -> ActGroups:
    """The act groups of a pack's documents (:func:`groups_of`): the same number key (ViLeOn's, else vbpl's), the same
    issue date (ViLeOn's, else vbpl's) and, for a number without a type code, the same type family; the issuers name
    one body, and the titles (column ``title``, when the frame has it) do not name two acts.

    The index computes the same groups from the documents it holds (ValidityIndex.act_group, without polars: a
    polars pass at load would keep ~40 MiB of the allocator's), so the columns are read as it reads them: vbpl.vn's
    key, issue date and issuer only on a document vbpl.vn lists (``vbpl_id``; a frame without that column counts
    every row as listed), and blank values as none."""
    listed = pl.col("vbpl_id").is_not_null() if "vbpl_id" in docs.columns else pl.lit(True)

    def col(name: str, vbpl_only: bool = False) -> pl.Expr:
        c = pl.col(name).cast(pl.Utf8) if name in docs.columns else pl.lit(None, dtype=pl.Utf8)
        c = pl.when(c == "").then(None).otherwise(c)
        return pl.when(listed).then(c).otherwise(None) if vbpl_only else c

    d = docs.select(pl.col("doc_id").cast(pl.Utf8), pl.coalesce(col("number_key"), col("vbpl_key", True)).alias("key"),
                    pl.coalesce(col("vileon_issue_date"), col("vbpl_issue_date", True)).alias("issued"),
                    col("issuer", True).alias("issuer"), col("doc_type").alias("doc_type"), col("title").alias("title"))
    d = d.filter(pl.col("key").is_not_null() & pl.col("issued").is_not_null())
    shared = d.group_by("key", "issued").len().filter(pl.col("len") > 1).drop("len")
    cands = (d.join(shared, on=["key", "issued"]).sort("doc_id")
             .group_by("key", "issued").agg(pl.col("doc_id"), pl.col("issuer"), pl.col("doc_type"), pl.col("title"))
             .sort("key", "issued"))
    return groups_of(cands.iter_rows())


def groups_of(cands: Candidates) -> ActGroups:
    """The act groups from the candidate sets: (number key, issue date, doc ids, their issuers, their types[, their
    titles]) for each (number, date) that two or more documents share (:func:`act_groups` from a pack's table; the
    index from the documents it holds). A set is one act when its key is a document number (never a placeholder such
    as "KHONGSO"); a number without a type code is split by type family first (:func:`_by_type`), then each part by
    issuing body (:func:`_body_clusters`: each body's documents may be one act beside another body's document of the
    same number and day); a cluster whose titles name two acts (:func:`two_acts`, when titles are given) stays
    apart."""
    of: dict[str, str] = {}
    members: dict[str, tuple[str, ...]] = {}
    split = by_type = two = no_number = 0
    for cand in cands:
        key, issued, ids, issuers, types = cand[:5]
        titles = cand[5] if len(cand) > 5 else None
        if not _NUMBERED.search(key):
            no_number += 1
            continue
        parts = _by_type(key, types)
        by_type += len(parts) > 1
        for part in parts:
            if len(part) < 2:
                continue
            clusters, whole = _body_clusters(key, [issuers[i] for i in part])
            split += not whole
            base = f"g:{key}|{issued}" + (f"|{_family(types[part[0]])}" if len(parts) > 1 else "")
            for n, cluster in enumerate(clusters):
                found = [part[i] for i in cluster]
                if titles is not None and two_acts(titles[i] for i in found):
                    two += 1
                    continue
                gid = base + (f"|{n + 1}" if len(clusters) > 1 else "")
                members[gid] = tuple(sorted(ids[i] for i in found))
                for i in found:
                    of[ids[i]] = gid
    return ActGroups(of, members, split, by_type, two, no_number)


# ------------------------------------------------------------------------------------------------- resolving
def _norm(s: str | None) -> str:
    return " ".join(V.nfc(s or "").casefold().split())


_TYPE_WORDS = ("bộ luật", "luật", "pháp lệnh", "nghị định", "nghị quyết liên tịch", "nghị quyết", "thông tư liên tịch",
               "thông tư", "quyết định", "hiến pháp")


def _name(title: str | None, doc_type: str | None) -> str | None:
    """A name key without its leading document type ("Bộ luật Mẫu" -> "mẫu"); the longest type first, so
    "Thông tư liên tịch …" never loses only "Thông tư"."""
    t = _norm(title)
    for prefix in sorted({_norm(doc_type), *_TYPE_WORDS} - {""}, key=lambda p: (-len(p), p)):
        if t.startswith(prefix + " "):
            t = t[len(prefix) + 1:]
            break
    return V.name_key(t) or None


class _Resolver:
    """Targets as written -> act groups of the pack, and the links the document-level events make. A document's
    other facts (issue dates, type, titles, effective dates) stay in a compact frame, read by row when a lookup needs
    them (few do): per-document dictionaries over a whole pack cost hundreds of MiB."""

    _FACTS = ("doc_id", "vileon_issue_date", "vbpl_issue_date", "doc_type", "title", "title_core",
              "vileon_effective_date", "vbpl_effective_date", "number", "number_key", "vbpl_key", "issuer")

    def __init__(self, docs: pl.DataFrame, events: pl.DataFrame, groups: ActGroups):
        self.groups = groups
        self.by_key: dict[str, list[str]] = defaultdict(list)
        for doc_id, k1, k2 in docs.select("doc_id", "number_key", "vbpl_key").iter_rows():
            for k in dict.fromkeys(k for k in (k1, k2) if k):
                self.by_key[k].append(doc_id)
        self.vileon: set[str] = set(docs.filter(pl.col("vileon_id").is_not_null())["doc_id"].to_list())
        self._facts = docs.select([pl.col(c).cast(pl.Utf8) if c in docs.columns else pl.lit(None, dtype=pl.Utf8).alias(c)
                                   for c in self._FACTS])
        self._row: dict[str, int] = {d: i for i, d in enumerate(self._facts["doc_id"].to_list())}
        self._names: dict[str, set[str]] = {}
        self.links: dict[str, set[str]] = defaultdict(set)          # acting group -> affected groups (any kind)
        self.linked_docs: dict[str, set[str]] = defaultdict(set)    # acting group -> affected docs (any kind)
        self.amended_docs: dict[str, set[str]] = defaultdict(set)   # acting group -> affected docs (amending kinds)
        for a, f, kind in events.select("acting_doc_id", "affected_doc_id", "kind").iter_rows():
            ga = groups.group(a)
            self.links[ga].add(groups.group(f))
            self.linked_docs[ga].add(f)
            if kind in AMENDING:
                self.amended_docs[ga].add(f)

    def _fact(self, doc_id: str) -> tuple[Any, ...]:
        i = self._row.get(doc_id)
        return self._facts.row(i) if i is not None else (doc_id, *(None,) * (len(self._FACTS) - 1))

    def issued(self, doc_id: str) -> tuple[str | None, str | None]:
        f = self._fact(doc_id)
        return f[1], f[2]

    def doc_type(self, doc_id: str) -> str:
        return _norm(self._fact(doc_id)[3])

    def effective(self, doc_id: str) -> str | None:
        """The document's effective date: ViLeOn's, else vbpl.vn's."""
        f = self._fact(doc_id)
        return f[6] or f[7]

    def is_doc(self, doc_id: str) -> bool:
        return doc_id in self._row

    def query(self, doc_id: str) -> tuple[str | None, str | None, str | None, str | None]:
        """What the crosswalk looks a document's text up by: (number key, issue date, type family, issuer), as the
        pack gives them (the number as written, else the keys; ViLeOn's issue date, else vbpl.vn's; vbpl.vn's
        issuer)."""
        f = self._fact(doc_id)
        return number_key(f[8]) or f[9] or number_key(f[10]), f[1] or f[2], crosswalk_family(f[3]), f[11]

    def names(self, doc_id: str) -> set[str]:
        if doc_id not in self._names:
            f = self._fact(doc_id)
            self._names[doc_id] = {n for n in (_name(f[5], f[3]), _name(f[4], f[3])) if n}
        return self._names[doc_id]

    def resolve(self, t: TargetLike, acting_group: str) -> tuple[str | None, str]:
        """(group, how) for a target; group None when the target names no pack document or several acts."""
        number = (t.number or "").strip()
        if not number:
            return self._by_title(t, acting_group)
        docs = self.by_key.get(V.docnum_key(number) or "", [])
        if not docs:
            return None, "not_in_pack"
        by_group: dict[str, list[str]] = defaultdict(list)
        for d in docs:
            by_group[self.groups.group(d)].append(d)
        groups = sorted(by_group)
        if len(groups) == 1:
            return groups[0], "number"
        for how, fits in (("number_date", self._date_fits(t)), ("number_type", self._type_fits(t))):
            if fits is None:
                continue
            kept = [g for g in groups if any(fits(d) for d in by_group[g])]
            if len(kept) == 1:
                return kept[0], how
            groups = kept or groups
        linked = [g for g in groups if g in self.links.get(acting_group, ())]
        if len(linked) == 1:
            return linked[0], "number_linked"
        return None, "ambiguous"

    def _date_fits(self, t: TargetLike) -> Callable[[str], bool] | None:
        day = t.issue_date
        return None if not day else (lambda d: day in self.issued(d))

    def _type_fits(self, t: TargetLike) -> Callable[[str], bool] | None:
        typ = _norm(t.doc_type)
        return None if not typ else (lambda d: self.doc_type(d) == typ)

    def _by_title(self, t: TargetLike, acting_group: str) -> tuple[str | None, str]:
        """A target written by its name only ("Bộ luật Mẫu"): resolved only among the acts the acting document's
        events link (the only ones a change could be kept for), and only when exactly one of them bears the name."""
        name = _name(t.title, t.doc_type)
        if not name:
            return None, "no_number"
        typ = _norm(t.doc_type)
        found = sorted({g for g in self.links.get(acting_group, ()) for d in self.groups.docs(g)
                        if name in self.names(d) and (not typ or self.doc_type(d) == typ)})
        if len(found) == 1:
            return found[0], "title_linked"
        return None, "ambiguous" if found else "no_number"

    def contradicts(self, t: TargetLike, gid: str, acting: str) -> bool:
        """Whether the facts the text writes of a target show that act group ``gid``, which its number alone found, is
        another document, for a change no document-level event anchors (D10's evidence rows): an issue date written
        more than :data:`DATE_SLACK_DAYS` from every issue date of the act, a type written of another family, a
        document the act's events link that bears the number once its label is read ("Số: 12/2021/QĐ-UBND", keyed
        with the label, so the number found another document), or a local number (which provinces share, and which
        sources sometimes misspell, so the right document may sit under another key) of another issuing body than
        the acting document's. Provinces merged on
        :data:`PROVINCES_MERGED` (Vietnam's 63 provinces became 34): an act issued from that day may change an act its
        predecessor issued, so another body is no contradiction then. A fact the pack does not hold contradicts
        nothing: precision first, a doubtful evidence row stays (it can only withhold a verified ``ok``)."""
        docs = self.groups.docs(gid)
        written = _day(t.issue_date)
        issued = {x for d in docs for x in self.issued(d) if x}
        if written is not None and issued and all(abs(_days(written, x)) > DATE_SLACK_DAYS for x in issued):
            return True
        typ = crosswalk_family(t.doc_type)
        families = {crosswalk_family(self._fact(d)[3]) for d in docs} - {None}
        if typ and families and typ not in families:
            return True
        key = number_key(t.number)
        if not key:
            return False
        ag = self.groups.group(acting)
        for d in self.linked_docs.get(ag, ()):
            # a document the act's events link bears the number once its label is read ("Số: 12/2021/QĐ-UBND"), but
            # its key keeps the label, so the number could not find it and found another document: the text names
            # that one (a linked document the number did find was a candidate the resolver set aside: no contradiction)
            f = self._fact(d)
            if self.groups.group(d) != gid and key not in (f[9], f[10]) and number_key(f[8]) == key and (
                    written is None or any(abs(_days(written, x)) <= DATE_SLACK_DAYS for x in self.issued(d) if x)):
                return True
        if not is_local_number(key):
            return False
        acting_docs = self.groups.docs(ag)
        if any(x >= PROVINCES_MERGED for d in acting_docs for x in self.issued(d) if x) and \
                any(x < PROVINCES_MERGED for x in issued):
            return False
        verdicts = {same_body(self._fact(a)[11], self._fact(d)[11]) for a in acting_docs for d in docs}
        return False in verdicts and True not in verdicts

    def affected_doc(self, gid: str, acting_group: str) -> str:
        """The document of act group ``gid`` a change is recorded on: the one the acting group's amending events
        name, else any event, else a ViLeOn document, else the smallest id."""
        amended, linked = self.amended_docs.get(acting_group, set()), self.linked_docs.get(acting_group, set())
        return min(self.groups.docs(gid), key=lambda d: (d not in amended, d not in linked, d not in self.vileon, d))


# ------------------------------------------------------------------------------------------------- the changes
def _number(v: Any) -> str | None:
    """An article or clause number in the pack's form ("6", "4a"); None when ``v`` is not one."""
    if not isinstance(v, str):
        return None
    m = _NUMBER.fullmatch(V.nfc(v).strip().lower().replace("ð", "đ"))
    return f"{int(m[1])}{m[2]}" if m else None


def _point(v: Any) -> str | None:
    if not isinstance(v, str):
        return None
    s = V.nfc(v).strip().lower().replace("ð", "đ")
    return s if _POINT.fullmatch(s) else None


def _day(v: Any) -> str | None:
    if not isinstance(v, str) or not _ISO.fullmatch(v.strip()):
        return None
    try:
        return dt.date.fromisoformat(v.strip()).isoformat()
    except ValueError:
        return None


def _days(a: str, b: str) -> int:
    """Days from ``b`` to ``a`` (ISO dates); 0 when either is not a date (nothing to compare)."""
    try:
        return (dt.date.fromisoformat(a) - dt.date.fromisoformat(b)).days
    except ValueError:
        return 0


def _reason(x: Any) -> str:
    """A parser's reason code as the manifest counts it: snake_case codes only (the manifest travels with the pack,
    so a parser that returned text there would publish it); anything else counts as :data:`INVALID_REASON`."""
    return x if isinstance(x, str) and _REASON.fullmatch(x) else INVALID_REASON


# (article, clause, point, op, acting article, own date, attached, narrowed)
Unit = tuple[str, str | None, str | None, str, str | None, str | None, bool, bool]


def _flag(c: ChangeLike, name: str) -> bool | None:
    """An optional flag of the change (``attached``, ``narrowed``): False when the parser gives none (a parser without
    the field), None when it gives something other than a bool (the change is then invalid: reading it either way
    could be wrong)."""
    flag = getattr(c, name, None)
    if flag is None or isinstance(flag, bool):
        return bool(flag)
    return None


def _normalized(c: ChangeLike) -> Unit | None:
    """(article, clause, point, op, acting article, own date, attached, narrowed) in the pack's forms, or None when a
    value has another form: only numbers, codes, dates and the flags reach the pack, whatever the parser returns."""
    def opt(raw: Any, norm: Callable[[Any], str | None]) -> tuple[bool, str | None]:
        if raw is None or raw == "":
            return True, None
        value = norm(raw)
        return value is not None, value

    article, op = _number(getattr(c, "article_no", None)), getattr(c, "op", None)
    attached, narrowed = _flag(c, ATTACHED), _flag(c, NARROWED)
    if article is None or op not in OPS or attached is None or narrowed is None:
        return None
    parts = [opt(getattr(c, name, None), norm) for name, norm in
             (("clause", _number), ("point", _point), ("acting_article_no", _number), ("effective_date", _day))]
    if not all(ok for ok, _ in parts):
        return None
    (_, clause), (_, point), (_, acting), (_, day) = parts
    return article, clause, point, str(op), acting, day, attached, narrowed


def _dated(own: str | None, build: str | None, text: str | None, issued: str | None) -> tuple[str | None, str | None]:
    """(effective_date, uncertain_from) of a change (D11). ``own``: the instruction's own date (the text gives this
    change its date: certain); ``build``: the date the build takes otherwise (the acting document's effective date,
    ViLeOn's, else vbpl.vn's); ``text``: the acting text's own whole-document effect date (ParseResult.effective_from,
    None when the text gives no single one); ``issued``: the acting document's issue date.

    When the text and the build's date disagree, the change is certain only from the later of the two dates and
    uncertain from the earlier one: a record holding the day an act was passed (AS-6) or a metadata date that is the
    date of the act's exception (AO-2) never makes it certain early, and a text whose date a later act moved never
    makes it certain late. A change the metadata leaves undated is placed by its act's issue date (the index's
    rule), so with a text date the issue date stands for the build's (none known: the text's date alone)."""
    if own is not None:
        return own, None
    if text is None:
        return build, None
    base = build if build is not None else issued
    if base is None or text == base:
        return text, None
    return max(base, text), min(base, text)


@dataclass
class _DocParse:
    """One acting document's parse, reduced to what the tables need (the text and the parse result are dropped)."""

    targets: int = 0
    by_group: dict[str, list[int]] = field(default_factory=dict)   # group -> [items, unparsed, changes, invalid]
    kept: dict[str, int] = field(default_factory=dict)             # group -> kept changes
    rows: list[tuple] = field(default_factory=list)                # the changes, then the evidence rows (D10)
    lost: int = 0                   # instructions whose target the parser could not name (:func:`_target_less`)
    failed: bool = False


def _target_less(tp: TargetParseLike) -> int:
    """How many of a target's instructions belong to no target the build can name (AO-1, D10): every
    ``no_target_doc`` reason, and on a target the parser could not name at all (neither number nor title: the
    instructions it found no target for) every other reason but ``self_reference`` (the acting text's own units).
    Such an instruction may be any pair's of the acting act, so none of its pairs is ``parsed``."""
    t = tp.target
    unnamed = not (getattr(t, "number", None) or "").strip() and not (getattr(t, "title", None) or "").strip()
    reasons = [_reason(x) for x in tp.unparsed]
    return sum(1 for x in reasons if x == NO_TARGET or (unnamed and x != SELF_REFERENCE))


class _Builder:
    def __init__(self, resolver: _Resolver, method: str | None):
        self.r = resolver
        self.method = method
        self.parsed: dict[str, _DocParse] = {}           # holder -> its text's parse
        self.holder_of: dict[str, str] = {}              # an acting document -> the holder of its text's parse
        self.drops: Counter[str] = Counter()
        self.targets: Counter[str] = Counter()
        self.unparsed: Counter[str] = Counter()
        self.dates: Counter[str] = Counter()             # D11: how the text's own effect date compared (stats)
        self.items_seen = 0
        self.errors: list[str] = []

    def add(self, doc_id: str, parse: Parser, text: str) -> None:
        try:
            result = parse(text)
            if self.method is None:
                self.method = str(getattr(result, "method", "") or "") or None
            self.parsed[doc_id] = self._walk(doc_id, result)
        except Exception as e:      # one document's parser failure must not stop the build: counted, shown by id
            self.errors.append(f"{doc_id}: {type(e).__name__}")
            self.parsed[doc_id] = _DocParse(failed=True)

    def _walk(self, acting: str, result: ParseResultLike) -> _DocParse:
        r = self.r
        ag = r.groups.group(acting)
        acting_day = r.effective(acting)
        issued = next((d for d in r.issued(acting) if d), None)
        raw_from = getattr(result, "effective_from", None)
        text_day = _day(raw_from) if raw_from is not None and raw_from != "" else None
        dp = _DocParse(targets=len(result.targets))
        seen: set[tuple] = set()
        drops: Counter[str] = Counter()
        targets: Counter[str] = Counter()
        unparsed: Counter[str] = Counter()
        dates: Counter[str] = Counter()
        if raw_from is not None and raw_from != "":
            dates["texts" if text_day is not None else "invalid"] += 1
        evidence: list[tuple] = []
        contradicted: dict[int, bool] = {}    # a target parse -> whether its facts show another document (D10)
        items = 0
        for tp in result.targets:
            gid, how = r.resolve(tp.target, ag)
            targets[how] += 1
            unparsed.update(_reason(x) for x in tp.unparsed)
            dp.lost += _target_less(tp)
            items += int(tp.items_seen)
            acc = dp.by_group.setdefault(gid, [0, 0, 0, 0]) if gid is not None else None
            if acc is not None:
                acc[0] += int(tp.items_seen)
                acc[1] += len(tp.unparsed)
                acc[2] += len(tp.changes)
            for c in tp.changes:
                unit = _normalized(c)
                if unit is None:
                    drops["invalid"] += 1
                    if acc is not None:
                        acc[3] += 1
                    continue
                if gid is None:
                    drops["unresolved"] += 1
                    continue
                if gid == ag:
                    drops["self"] += 1
                    continue
                # D10: a target no document-level event links to the act (the metadata misses the relation, or the
                # text names another act) is kept as evidence only, never as a change (the precision of the keeping
                # rule is unchanged: such a row never counts as a change nor in any pair's coverage), unless the
                # text's own facts show that the document its number found is another one
                unlinked = gid not in r.links.get(ag, ())
                if unlinked:
                    drops["unanchored"] += 1
                    if contradicted.setdefault(id(tp), r.contradicts(tp.target, gid, acting)):
                        drops["contradicted"] += 1
                        continue
                affected = r.affected_doc(gid, ag)
                article, clause, point, op, acting_article, own, attached, narrowed = unit
                day, uncertain = _dated(own, acting_day, text_day, issued)
                # a unit of the regulation issued with the document and the document's own unit of the same number
                # are two units: both are kept (D1); so are a narrowed change and a rewrite of one unit (AO-5)
                key = (affected, article, clause, point, op, day, acting_article, attached, narrowed, unlinked,
                       uncertain)
                if key in seen:
                    drops["evidence_duplicate" if unlinked else "duplicate"] += 1
                    continue
                seen.add(key)
                row = (acting, affected, article, clause, point, op, day, acting_article, attached, narrowed, unlinked,
                       uncertain)
                if unlinked:
                    evidence.append(row)
                    continue
                dp.kept[gid] = dp.kept.get(gid, 0) + 1
                dp.rows.append(row)
                if own is None and text_day is not None:      # D11: the text's own date against the build's
                    dates["dated_by_text" if acting_day is None else "agree" if text_day == acting_day else
                          "text_later" if text_day > acting_day else "text_earlier"] += 1
        dp.rows += evidence           # the changes keep the ids they have without evidence; the evidence follows
        # counted only once the whole document walked through (an exception above leaves the totals untouched)
        self.drops.update(drops)
        self.targets.update(targets)
        self.unparsed.update(unparsed)
        self.dates.update(dates)
        self.items_seen += items
        return dp

    def status(self, acting: str, affected: str, *, cap: bool = True) -> tuple[str, int]:
        """The coverage status of an (acting, affected) pair (contract: parsed, partial, no_items, no_text,
        unresolved) and its kept changes. A parser failure reads as a text where nothing was found (the stats count
        it); a target the parser found with instructions it could not all turn into changes is partial, and so is
        every pair of a text with an instruction whose target it could not name (``cap``: AO-1, D10; False gives the
        status before that rule, for the stats). An acting document whose text another document of its act holds
        reads that parse; its changes are the holder's (0 here)."""
        holder = self.holder_of.get(acting, acting)
        dp = self.parsed.get(holder)
        if dp is None:
            return "no_text", 0
        if dp.failed:
            return "no_items", 0
        gid = self.r.groups.group(affected)
        n = dp.kept.get(gid, 0) if holder == acting else 0
        acc = dp.by_group.get(gid)
        if acc is None:
            return ("unresolved" if dp.targets else "no_items"), n
        items, unparsed, changes, invalid = acc
        if items == 0 and changes == 0 and unparsed == 0:
            return "no_items", n
        if unparsed or invalid or changes == 0 or (cap and dp.lost):
            return PARTIAL, n
        return PARSED, n


def _plan_texts(shards: Sequence[Path], acting: Sequence[str], amending: set[str], r: _Resolver,
                log: Callable[[str], None]) -> tuple[dict[str, str], dict[str, str], dict[str, Any]]:
    """Each acting document's route (:data:`ROUTES`) and text id, from one scan of the shards (:func:`_scan_texts`):
    the acting ViLeOn documents' own texts, the twins' texts of the amending acts, and the crosswalk's candidates for
    the amending acts' numbers. Returns (route, text id, the counts for ``stats.articles.texts``: the empty own and
    twin texts, which the read then skips, the amending acts looked up and the crosswalk's counts)."""
    groups = r.groups
    twins_of = {a: sorted(m for m in groups.docs(groups.group(a)) if m != a and m in r.vileon) for a in sorted(amending)}
    queries = {a: r.query(a) for a in sorted(amending)}
    have = {a for a in acting if a in r.vileon} | {m for ms in twins_of.values() for m in ms}
    present, xw, scan = _scan_texts(shards, have, {k for k, day, _, _ in queries.values() if k and day}, log)
    by_id = {a for a in acting if a in r.vileon and a in present}
    route: dict[str, str] = {}
    text_of: dict[str, str] = {}
    how: dict[str, str] = {}       # an act the crosswalk looked up -> match, copies, ambiguous, none, no_facts, conflict
    for a in acting:
        if a in by_id:
            route[a], text_of[a] = "by_id", a
        elif a not in amending:
            route[a] = "none"
        elif twins := [m for m in twins_of[a] if m in present]:
            # a twin whose own text is parsed anyway (an acting document) first: one parse for the act
            route[a], text_of[a] = "by_twin", min(twins, key=lambda m: (m not in by_id, m))
        else:
            key, day, family, issuer = queries[a]
            t, how[a] = xw.match(key, day, family, issuer) if key and day else (None, "no_facts")
            route[a] = "by_crosswalk" if t is not None else "ambiguous" if how[a] == "ambiguous" else "none"
            if t is not None:
                text_of[a] = t
    # a text is one act's: a crosswalk text another act claims too, or another pack document's own text (a document
    # of another act: a twin's would have come first), is no one's
    claims: dict[str, set[str]] = defaultdict(set)
    for a, t in text_of.items():
        claims[t].add(groups.group(a))
    for a in sorted(text_of):
        t = text_of[a]
        if route[a] == "by_crosswalk" and (len(claims[t]) > 1 or (r.is_doc(t) and groups.group(t) != groups.group(a))):
            route[a], how[a] = "ambiguous", "conflict"
            del text_of[a]
    sought = sum(1 for a in amending if a not in by_id)
    empty = scan.pop("empty_texts")
    log(f"texts: {scan['rows_scanned']:,} rows scanned; {sought:,} amending acts without a text of their own looked up "
        f"by twin, then by header ({scan['candidates']:,} candidate texts)")
    return route, text_of, {"empty_texts": empty, "sought": sought,
                            "crosswalk": {**scan, **dict(sorted(Counter(how.values()).items()))}}


def _issued_earlier(events: pl.DataFrame, pairs: Iterable[tuple[str, str]], r: _Resolver) -> dict[str, Any]:
    """The amending pairs (acting, affected) whose acting act was issued before the document it is said to amend (an
    act cannot amend a document issued after it: such a link is most likely reversed in its source), by the sources
    of their amending events. They are counted, never dropped: the pack keeps the sources' links as they are, and the
    index decides what an amending act can explain."""
    sources: dict[tuple[str, str], set[str]] = defaultdict(set)
    if "source" in events.columns:
        rows = events.filter(pl.col("kind").cast(pl.Utf8).is_in(list(AMENDING))).select(
            pl.col("acting_doc_id").cast(pl.Utf8), pl.col("affected_doc_id").cast(pl.Utf8),
            pl.col("source").cast(pl.Utf8)).iter_rows()
        for a, f, s in rows:
            sources[(a, f)].add(s or "unknown")
    by: Counter[str] = Counter()
    for a, f in pairs:
        da, df = (next((x for x in r.issued(d) if x), None) for d in (a, f))
        if da and df and da < df:
            s = sources.get((a, f)) or set()
            by[next(iter(s)) if len(s) == 1 else "both" if s else "unknown"] += 1
    return {"pairs": sum(by.values()), "by_source": dict(sorted(by.items()))}


def build_article_events(docs: pl.DataFrame, events: pl.DataFrame, shards: Sequence[Path], *,
                         parse: Parser | None = None, method: str | None = None,
                         log: Callable[[str], None] = lambda s: None) -> ArticleTables:
    """The article-level tables of a pack (module docstring). ``docs`` and ``events``: the pack's tables as built
    from ViLeOn and vbpl.vn; ``shards``: :func:`text_shards`. ``parse`` defaults to the rules parser
    (``vn_legal_validity.amendments``); ``method`` to its METHOD (else the parse results')."""
    if parse is None:
        try:
            from vn_legal_validity.amendments import METHOD, parse_document
        except ImportError as e:
            raise PackError(f"--texts needs the amendment parser (vn_legal_validity.amendments), which this build "
                            f"lacks ({e})") from None
        parse, method = parse_document, method or METHOD
    started = time.monotonic()
    docs = docs.with_columns(pl.col("doc_id").cast(pl.Utf8)).filter(pl.col("doc_id").is_not_null())
    groups = act_groups(docs)
    ev = events.select(pl.col("acting_doc_id").cast(pl.Utf8), pl.col("affected_doc_id").cast(pl.Utf8),
                       pl.col("kind").cast(pl.Utf8)).filter(
        pl.col("acting_doc_id").is_not_null() & pl.col("affected_doc_id").is_not_null())
    resolver = _Resolver(docs, ev, groups)
    acting = sorted(set(ev["acting_doc_id"].to_list()))
    vileon_acting = [a for a in acting if a in resolver.vileon]
    amending_acts = {a for a, f in ev.filter(pl.col("kind").is_in(list(AMENDING)))
                     .select("acting_doc_id", "affected_doc_id").unique().iter_rows()
                     if groups.group(a) != groups.group(f)}
    route, text_of, plan = _plan_texts(shards, acting, amending_acts, resolver, log)
    b = _Builder(resolver, method)
    readers: dict[str, list[str]] = defaultdict(list)       # text id -> the acting documents it is the text of
    for a in acting:
        if a in text_of:
            readers[text_of[a]].append(a)
    holder: dict[str, str] = {}                             # text id -> the acting document its changes are under
    for t, ms in readers.items():
        holder[t] = t if t in ms else ms[0]                 # the document whose own text it is, else the smallest id
        b.holder_of.update({m: holder[t] for m in ms if m != holder[t]})
    found = Counter(route[a] for a in acting)
    log(f"texts: {len(shards)} shards; a text for {sum(found[k] for k in ROUTES[:3]):,} of {len(acting):,} acting "
        f"documents: by id {found['by_id']:,}, by twin {found['by_twin']:,}, by crosswalk {found['by_crosswalk']:,}; "
        f"ambiguous {found['ambiguous']:,}, none {found['none']:,} ({len(readers):,} texts to parse)")
    texts: dict[str, Any] = dict(_read_texts(shards, sorted(readers), lambda t, text: b.add(holder[t], parse, text),
                                             log))
    for a in acting:          # a text the scan found but the read did not (an id whose first row is empty): none
        if a in text_of and holder[text_of[a]] not in b.parsed:
            route[a] = "none"
    texts["empty_texts"] += plan.pop("empty_texts")
    texts["routes"] = {k: sum(1 for a in acting if route[a] == k) for k in ROUTES}
    texts.update(plan)
    run_method = b.method or "unknown"
    if not re.fullmatch(FORMS["method"], run_method):
        raise PackError(f"the parser's METHOD {run_method!r} is not a short code ({FORMS['method']})")

    event_rows: list[tuple] = []
    for a in sorted(b.parsed):
        for n, (*row, attached, narrowed, unlinked, uncertain) in enumerate(b.parsed[a].rows, 1):
            event_rows.append((f"{a}:{n:04d}", *row, run_method, attached, narrowed, unlinked, uncertain))
    pairs: dict[tuple[str, str], None] = {}
    self_pairs = 0
    amending = ev.filter(pl.col("kind").is_in(list(AMENDING))).select("acting_doc_id", "affected_doc_id").unique()
    for a, f in amending.iter_rows():
        if groups.group(a) == groups.group(f):
            self_pairs += 1
            continue
        pairs[(a, f)] = None
    earlier = _issued_earlier(events, pairs, resolver)
    covered = {(a, groups.group(f)) for a, f in pairs}
    for a, dp in b.parsed.items():
        for gid in dp.kept:                      # changes only: an evidence row (D10) never makes a pair
            if (a, gid) not in covered:          # changes for a document no amending event of ``a`` names
                pairs[(a, resolver.affected_doc(gid, groups.group(a)))] = None
    parse_rows = []
    statuses: Counter[str] = Counter()
    capped = 0
    for a, f in sorted(pairs):
        status, n = b.status(a, f)
        statuses[status] += 1
        capped += status == PARTIAL and b.status(a, f, cap=False)[0] == PARSED
        parse_rows.append((a, f, status, n, run_method))
    events_df = pl.DataFrame(event_rows, schema=SCHEMAS[ARTICLE_EVENTS], orient="row")
    parses_df = pl.DataFrame(parse_rows, schema=SCHEMAS[AMENDMENT_PARSES], orient="row")
    stats: dict[str, Any] = {
        "acting_documents": len(acting), "acting_vileon": len(vileon_acting),
        "with_text": sum(texts["routes"][k] for k in ROUTES[:3]), "statuses": dict(sorted(statuses.items())),
        **_row_stats(events_df, resolver, acting),
        "unparsed_by_reason": dict(sorted(b.unparsed.items())), "items_seen": b.items_seen,
        "dropped_unanchored": b.drops["unanchored"], "dropped_unresolved": b.drops["unresolved"],
        "dropped_self": b.drops["self"], "dropped_duplicate": b.drops["duplicate"],
        "dropped_invalid": b.drops["invalid"],
        "target_less": {"instructions": sum(dp.lost for dp in b.parsed.values()),
                        "texts": sum(1 for dp in b.parsed.values() if dp.lost), "pairs_capped": capped},
        "targets": {"total": sum(b.targets.values()),
                    "resolved": sum(v for k, v in b.targets.items() if k not in ("not_in_pack", "ambiguous",
                                                                                 "no_number")),
                    "by": dict(sorted(b.targets.items()))},
        "act_groups_multi": len(groups.members), "act_groups_split": groups.split,
        "act_groups_by_type": groups.by_type, "act_groups_two_acts": groups.two_acts,
        "act_groups_no_number": groups.no_number,
        "amending_issued_earlier": earlier,
        "self_pairs_skipped": self_pairs, "parse_errors": len(b.errors),
        "parse_error_examples": b.errors[:_EXAMPLES], "texts": texts, "method": run_method,
    }
    stats["effective_from"] = {**{k: b.dates[k] for k in ("texts", "invalid", "agree", "text_later", "text_earlier",
                                                          "dated_by_text")}, **stats.pop("uncertain")}
    stats["evidence_only"].update(duplicate=b.drops["evidence_duplicate"], contradicted=b.drops["contradicted"])
    # the article step's run time is logged, never stored: two builds of the same inputs give the same manifest but
    # for built_at (RP-6)
    log(f"article events: {stats['changes']:,} changes, {stats['with_text']:,} acting documents with a text; coverage "
        + ", ".join(f"{k} {v:,}" for k, v in stats["statuses"].items())
        + f" ({capped:,} pairs partial for an instruction without a target); evidence only (D10): "
        f"{stats['evidence_only']['rows']:,} rows of {stats['evidence_only']['pairs']:,} pairs no event links "
        f"({stats['evidence_only']['contradicted']:,} changes whose text's facts name another document left out); "
        f"uncertain dates (D11): {stats['effective_from']['changes']:,} changes; dropped: unresolved "
        f"{stats['dropped_unresolved']:,}, self {stats['dropped_self']:,}, duplicate {stats['dropped_duplicate']:,}, "
        f"invalid {stats['dropped_invalid']:,}; parser errors {len(b.errors):,} ({time.monotonic() - started:.0f} s)")
    return ArticleTables(events_df, parses_df, stats)


def _row_stats(events: pl.DataFrame, r: _Resolver, acting: Sequence[str]) -> dict[str, Any]:
    """The manifest's counts of the article events: ``changes`` (and ``by_op``, ``attached``, ``narrowed``) count
    the changes only; the evidence rows (D10) are counted apart (``evidence_only``: rows, the pairs they name, by
    operation); ``uncertain``: the changes certain only from a later date than another source gives (D11, merged into
    ``effective_from`` by the caller); ``acting_without_issue_date`` (D8): the acting documents no source gives an
    issue date (11 of the 13 in the 2026-12 pack are drafts), those whose changes the pack holds and their rows."""
    flag = pl.col(EVIDENCE_ONLY)
    changes, evidence = events.filter(~flag), events.filter(flag)
    uncertain = changes.filter(pl.col(UNCERTAIN_FROM).is_not_null())
    no_issue = sorted(a for a in acting if not any(r.issued(a)))
    undated = changes.filter(pl.col("acting_doc_id").is_in(no_issue))

    def by_op(df: pl.DataFrame) -> dict[str, int]:
        return dict(sorted(Counter(df["op"].to_list()).items()))

    return {
        "changes": changes.height, "by_op": by_op(changes), "attached": int(changes[ATTACHED].sum()),
        "narrowed": int(changes[NARROWED].sum()),
        "evidence_only": {"rows": evidence.height,
                          "pairs": evidence.select("acting_doc_id", "affected_doc_id").n_unique() if evidence.height
                          else 0, "by_op": by_op(evidence)},
        "uncertain": {"changes": uncertain.height, "acting_documents": uncertain["acting_doc_id"].n_unique(),
                      "evidence_rows": int(evidence[UNCERTAIN_FROM].is_not_null().sum())},
        "acting_without_issue_date": {
            "documents": len(no_issue), "with_changes": undated["acting_doc_id"].n_unique(),
            "changes": undated.height,
            "evidence_rows": evidence.filter(pl.col("acting_doc_id").is_in(no_issue)).height},
    }


# ---------------------------------------------------------------------------------------------- publishing
def publish_problems(pack_dir: str | Path, files: Iterable[str]) -> list[str]:
    """Why the article-level files of a pack may not travel (empty when they may): a file that cannot be read, a
    column outside the contract or of another type, a value of another form than an id of the pack's documents, a
    number, a code or a date, or a string over :data:`MAX_VALUE_CHARS` characters. The optional columns
    (:data:`OPTIONAL_EVENT_COLUMNS`) pass when they have their type: the flags ``attached``, ``narrowed`` and
    ``evidence_only`` (Boolean: a missing one reads as false) and ``uncertain_from`` (a date ``YYYY-MM-DD`` or empty).
    Messages name files, columns and counts, never a value."""
    # Optional columns a pack may have or not (their readers take a missing one as the default), by table: the
    # contract between the builder and the index (docs/design.md §4; narrowed: a change narrowed by content, scope or
    # exception; evidence_only: a change no event links; uncertain_from: the earlier of two effect dates the sources
    # disagree on).
    optional_columns: dict[str, dict[str, Any]] = {ARTICLE_EVENTS: dict(OPTIONAL_EVENT_COLUMNS)}
    forms = FORMS
    pack_dir = Path(pack_dir)
    problems: list[str] = []
    doc_ids: pl.Series | None = None
    for name in files:
        table = name.removesuffix(".parquet")
        if table not in SCHEMAS:
            problems.append(f"{name}: not an article-level file")
            continue
        optional = optional_columns.get(table, {})
        expected = {**SCHEMAS[table], **optional}
        try:
            schema = dict(pl.read_parquet_schema(pack_dir / name))
        except (pl.exceptions.PolarsError, OSError) as e:
            problems.append(f"{name}: cannot be read ({type(e).__name__})")
            continue
        outside = [c for c in schema if c not in expected]
        lacking = [c for c in expected if c not in schema and c not in optional]
        typed = [f"{c} is {schema[c]}, expected {expected[c]}" for c in expected
                 if c in schema and schema[c] != expected[c] and schema[c] != pl.Null]
        if outside:
            problems.append(f"{name}: column(s) outside the article-level contract: {', '.join(outside)}")
        if lacking:
            problems.append(f"{name}: lacks {', '.join(lacking)}")
        problems += [f"{name}: {t}" for t in typed]
        if outside or lacking or typed:
            continue
        try:
            df = pl.read_parquet(pack_dir / name)
        except (pl.exceptions.PolarsError, OSError) as e:      # a footer that reads, a page that does not
            problems.append(f"{name}: cannot be read ({type(e).__name__})")
            continue
        for c, dtype in expected.items():
            if c not in df.columns:         # an optional column this pack does not have
                continue
            col = df[c]
            if c not in NULLABLE and c not in optional and col.null_count():
                problems.append(f"{name}: {col.null_count():,} empty value(s) in {c}")
            if dtype != pl.Utf8 or c in ID_COLUMNS:
                continue
            values = col.drop_nulls().cast(pl.Utf8)
            longest = values.str.len_chars().max()
            longest = int(longest) if isinstance(longest, int | float) else 0
            if longest > MAX_VALUE_CHARS:
                problems.append(f"{name}: {c} holds a value of {longest:,} characters (at most {MAX_VALUE_CHARS}: "
                                "numbers, codes and dates only, never text)")
                continue
            bad = int((~values.str.contains(forms[c])).sum())
            if bad:
                problems.append(f"{name}: {bad:,} value(s) of {c} are not of the form {forms[c]}")
        if doc_ids is None:
            try:
                doc_ids = read_table(pack_dir, "documents", ["doc_id"])["doc_id"].cast(pl.Utf8)
            except (PackError, pl.exceptions.PolarsError, OSError) as e:
                problems.append(f"documents.parquet: cannot be read to check {name}'s ids ({type(e).__name__})")
                return problems
        for c in ("acting_doc_id", "affected_doc_id"):
            unknown = int((~df[c].cast(pl.Utf8).drop_nulls().is_in(doc_ids.implode())).sum())
            if unknown:
                problems.append(f"{name}: {unknown:,} value(s) of {c} are not documents of this pack")
        if "change_id" in df.columns:
            bad = df.filter(pl.col("change_id").is_null()
                            | (pl.col("change_id") != pl.concat_str(pl.col("acting_doc_id"), pl.lit(":"),
                                                                    pl.col("change_id").str.extract(r":([0-9]{4,})$")))
                            .fill_null(True)).height
            if bad:
                problems.append(f"{name}: {bad:,} change_id value(s) are not <acting_doc_id>:<number>")
    return problems
