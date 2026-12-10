"""ValidityIndex: a document's validity on a date, what replaced it, and the check of an answer's citations.

Two profiles (docs/design.md §5.1):

- ``vileon``: ViLeOn's facts with the reference evaluation's rules, ported verbatim from the reference evaluation's ``kg.py`` (``end_date``,
  ``doc_state``, ``in_force``, ``successors``, ``current_successors``, ``amendments``, ``validity_text``,
  ``resolve_number``, ``resolve_document``) and the reference evaluation's ``tools.py`` (the badge). A conformance test outside this
  repository compares them with the reference evaluation on the real KG.
- ``vileon+vbpl``: ViLeOn and vbpl.vn metadata fused by the precedence of §5.3. When vbpl has nothing for a
  document, every branch reduces to the ``vileon`` rule (tests check this invariant).

No LLM, no network.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import polars as pl

from vn_legal_validity.citations import CitedRef, answer_citations, extract_text_citations, parse_contract
from vn_legal_validity.dates import add_days, as_date
from vn_legal_validity.pack import DOC_COLUMNS, META_COLUMNS, LazyTables, PackError, find_pack, read_manifest
from vn_legal_validity.pack import verify as verify_pack
from vn_legal_validity.types import (
    AnnotatedHit,
    CitationCheck,
    CitationReport,
    Event,
    Policy,
    Resolution,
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


def _s(v) -> str | None:
    return None if v is None or v == "" else str(v)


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


def _issuer_key(s: str | None) -> str:
    k = " ".join(re.sub(r"[^\w\s]", " ", V.strip_diacritics(V.nfc(s or "")).lower()).split())
    for long, short in (("uy ban nhan dan", "ubnd"), ("hoi dong nhan dan", "hdnd"), ("thanh pho", "tp")):
        k = k.replace(long, short)
    return k


def _same_issuer(a: str, b: str) -> bool:
    """Two normalised issuer names name the same body when one is a whole-word phrase of the other: "an giang" names
    "ubnd tinh an giang"; "ubnd tinh a" names no province (never a prefix of a word, which would be a guess)."""
    if not a or not b:
        return False
    a2, b2 = f" {a} ", f" {b} "
    return a2 in b2 or b2 in a2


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
        self._load_documents(tables["documents"])
        self.changes_in: dict[str, list[Event]] = defaultdict(list)
        self.changes_out: dict[str, list[Event]] = defaultdict(list)
        self.events: list[Event] = []
        self._load_events(tables["events"])
        self._load_articles(tables["articles"])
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
                "pack_dir": str(self.pack_dir)}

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
        return d.b_end if d.b and d.b_status in VBPL_ENDED else None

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
        """First date the document is known not to be in force (profile vileon: the reference evaluation's ``end_date``)."""
        d = self.docs.get(str(doc_id))
        if d is None:
            return None
        return self._v_end(d) or ((self._b_end(d) or self._m_end(d)) if self.fused else None)

    def doc_state(self, doc_id: str, on: str) -> str:
        """The document's state on ``on`` (types.State); "unknown" for a document not in the pack. ``on``: any
        date form :func:`vn_legal_validity.dates.as_date` reads (default today)."""
        on = as_date(on)
        d = self.docs.get(str(doc_id))
        if d is None:
            return "unknown"
        return self._state_fused(d, on) if self.fused else self._state_vileon(d, on)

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
        if d.v and d.validity in AMENDED_VALIDITY:
            return True
        if d.b and d.b_status in VBPL_PARTIAL:
            return True
        m = self._meta.get(d.doc_id)
        if m is not None and m.status == "partly_ended":
            return True
        return any(e.kind in AMENDING and e.effective_date and e.effective_date <= on
                   for e in self.changes_in.get(d.doc_id, ()))

    # ---------------------------------------------------------------------------------------------- successors
    def _successor_walk(self, doc_id: str, max_hops: int = 5) -> list[tuple[str, str, int, str | None]]:
        out: list[tuple[str, str, int, str | None]] = []
        seen = {str(doc_id)}
        frontier = [str(doc_id)]
        for hop in range(1, max_hops + 1):
            nxt = []
            for d in frontier:
                for e in self.changes_in.get(d, ()):
                    if e.kind in self._superseding and e.acting_doc_id not in seen:
                        seen.add(e.acting_doc_id)
                        out.append((e.acting_doc_id, e.kind, hop, e.effective_date))
                        if e.kind == "replaced":
                            nxt.append(e.acting_doc_id)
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
        return [e for e in self.changes_out.get(str(doc_id), ()) if e.kind in self._superseding]

    def amendments(self, doc_id: str, *, after: str | None = None, until: str | None = None) -> list[Event]:
        """Amending events (the reference evaluation's ``amendments``), oldest first. KeyError when the document is not in the pack."""
        self._require(doc_id)
        after, until = (as_date(after) if after else None), (as_date(until) if until else None)
        evs = [e for e in self.changes_in.get(str(doc_id), ()) if e.kind in AMENDING]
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
        state = self.doc_state(d.doc_id, on)
        parts = [f"{STATE_VI[state]} tại ngày {on}"]
        issue = self._issue(d)
        if state == "not_issued" and issue:
            parts.append(f"ban hành ngày {issue}")
        start = self._effective(d) or issue
        if start:
            parts.append(f"hiệu lực từ {start}")
        end = self.end_date(d.doc_id)
        if end:
            parts.append(f"hết hiệu lực từ {end}")
        if self.fused and state == "in_force" and self._partial(d, on):
            parts.append("đã được sửa đổi, bổ sung hoặc bãi bỏ một phần")
        direct = [(s, k) for s, k, h in self.successor_tuples(d.doc_id) if h == 1 and s in self.docs]
        if direct:
            parts.append("; ".join(f"{VERBS[k]} {self.docs[s].label}" for s, k in direct))
        if self.fused and state == "conflict":
            parts.append(self._conflict_detail(d))
        if self.fused and not d.v and d.b:
            parts.append(f"nguồn: vbpl.vn, dữ liệu đến {self.as_of.get('vbpl')}")
        if self.fused and not d.v and not d.b and d.doc_id in self._meta:
            parts.append(f"nguồn: {META_LABEL}, dữ liệu đến {self._meta[d.doc_id].as_of}")
        return "; ".join(parts)

    def _conflict_detail(self, d: Doc) -> str:
        bits = []
        if d.v:
            v_end = self._v_end(d)
            bits.append(f"ViLeOn: {d.validity}" + (f", hết hiệu lực từ {v_end}" if v_end else ""))
        if d.b:
            bits.append(f"vbpl.vn: {d.b_status or 'không rõ'}" + (f", hết hiệu lực từ {d.b_end}" if d.b_end else ""))
        m = self._meta.get(d.doc_id)
        if m is not None:
            bits.append(f"{META_LABEL} ({m.as_of}): {m.status}" + (f", hết hiệu lực từ {m.end}" if m.end else ""))
        return "các nguồn ghi khác nhau (" + "; ".join(bits) + ")"

    def badge(self, doc_id: str, on: str) -> str:
        """``[Hiệu lực tại <date>: <validity_text>]`` (the reference evaluation's ``tools._validity_badge``)."""
        on = as_date(on)
        return f"[Hiệu lực tại {on}: {self.validity_text(doc_id, on)}]"

    def _sources(self, d: Doc) -> tuple[Source, ...]:
        v_as, b_as = self.as_of.get("vileon"), self.as_of.get("vbpl")
        out: list[Source] = []
        if d.v:
            out.append(Source("vileon", "validity", d.validity, v_as))
            if d.v_expiry:
                out.append(Source("vileon", "expiry_date", d.v_expiry, v_as))
        for e in self.changes_in.get(d.doc_id, ())[:6]:
            if e.kind in self._superseding:
                label = self.docs[e.acting_doc_id].label if e.acting_doc_id in self.docs else e.acting_doc_id
                out.append(Source(e.source, f"event:{e.kind}", label, self.as_of.get(e.source), e.event_id,
                                  e.evidence))
        if d.b:
            out.append(Source("vbpl", "status", d.b_status, b_as))
            if d.b_end:
                out.append(Source("vbpl", "end_date", d.b_end, b_as))
        m = self._meta.get(d.doc_id)
        if m is not None:
            out.append(Source("metadata", "status", m.status, m.as_of, m.meta_id))
            if m.end:
                out.append(Source("metadata", "end_date", m.end, m.as_of, m.meta_id))
        return tuple(out)

    def state(self, doc_id: str, on: str | None = None) -> Validity:
        """Everything about the document's validity on ``on`` (default today). KeyError when not in the pack."""
        on = as_date(on)
        d = self._require(doc_id)
        st = self.doc_state(d.doc_id, on)
        issue = self._issue(d)
        sources = self._sources(d)
        used = {s.source for s in sources if s.source in self.as_of}
        data_as_of = max((self.as_of[s] for s in used), default=self.snapshot)
        return Validity(doc_id=d.doc_id, label=d.label, on=on, state=st, start=self._effective(d) or issue,
                        end=self.end_date(d.doc_id), partial=st == "in_force" and self._partial(d, on),
                        successors=tuple(self.successors(d.doc_id)), sources=sources, pack=self.name,
                        data_as_of=data_as_of, stale_data=on > add_days(data_as_of, STALE_AFTER_DAYS),
                        text=self.validity_text(d.doc_id, on), issued=issue)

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
        if r.doc_id or r.method != "number_ambiguous":
            return r
        cands = list(r.candidates)
        method = "number"
        who = issuer or self._issuer_in_text(ref)
        if who:
            k = _issuer_key(who)
            hit = [c for c in cands if self.docs[c].issuer and _same_issuer(k, _issuer_key(self.docs[c].issuer))]
            if len(hit) == 1:
                return Resolution(hit[0], "number+issuer")
            if hit:
                cands, method = hit, "number+issuer"
        day = self._date_in_text(ref)
        if day:
            hit = [c for c in cands if self._issue(self.docs[c]) == day]
            if len(hit) == 1:
                return Resolution(hit[0], f"{method}+date")
        return Resolution(None, "number_ambiguous", tuple(cands))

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

    # ---------------------------------------------------------------------------------------------- annotate
    def _hit_badge(self, r: Resolution, v: Validity | None, on: str) -> str:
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
        documents last (stable), ``filter`` drops them. Forthcoming, unknown and conflict stay in place."""
        if policy not in ("annotate_only", "demote", "filter"):
            raise ValueError(f"policy {policy!r}: annotate_only, demote or filter")
        on = as_date(on)
        cache: dict[tuple[str, str | None], tuple[Resolution, Validity | None, str]] = {}
        rows = []
        for hit in hits:
            ref = ref_of(hit) if ref_of else _default_ref(hit)
            ref, issuer = ref if isinstance(ref, tuple) else (ref, None if ref_of else _default_issuer(hit))
            key = (str(ref), issuer)
            if key not in cache:
                r = self.resolve(str(ref), on=on, issuer=issuer)
                v = self.state(r.doc_id, on) if r.doc_id else None
                cache[key] = (r, v, self._hit_badge(r, v, on))
            rows.append((hit, *cache[key]))
        if policy != "annotate_only":
            keep = [x for x in rows if x[2] is None or x[2].state not in DROPPED]
            rows = keep if policy == "filter" else keep + [x for x in rows if x[2] is not None and x[2].state in DROPPED]
        return [AnnotatedHit(h, r, v, b, i) for i, (h, r, v, b) in enumerate(rows, 1)]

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
        if documents:
            refs, ok = parse_contract(text)
            if not ok:
                refs = extract_text_citations(text, documents=True)
                refs = refs + _bare_numbers(text, refs)
        else:
            refs, _ = answer_citations(text)
        body = V.nfc(text)
        spans = []
        pos = 0
        for ref in refs:
            start, end, doc_start = _span(body, ref, pos)
            if start >= 0:
                pos = end
            spans.append((start, end, doc_start))
        starts = sorted(st for st, _, _ in spans if st >= 0)
        cache: dict[tuple[str, str | None, str | None], tuple[Resolution, Validity | None]] = {}
        items: list[tuple[CitedRef, int, int, int, Resolution, Validity | None]] = []
        for ref, (start, end, doc_start) in zip(refs, spans, strict=True):
            # an ambiguous number is narrowed only by an issuer or a date in its own clause: after the number, up to
            # the next citation or the end of the sentence (never a later sentence's "của Ủy ban ...")
            nxt = next((st for st in starts if st > start), None) if start >= 0 else None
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
        for i, (ref, start, end, doc_start, r, v) in enumerate(items):
            flag = self._flag(r, v, ref)
            if flag == "ended" and start >= 0 and self._superseded_mention(body, i, items):
                flag = "superseded_mention"
            written = " ".join(body[doc_start:end].split()) if doc_start >= 0 else ref.document
            checks.append(CitationCheck(written, start, end, ref.article, r, v, flag,
                                        self._suggestion(r, v, on, flag, ref)))
        return CitationReport(on, tuple(checks))

    def _superseded_mention(self, body: str, i: int, items: list) -> bool:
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
        nxt = min((it[1] for it in items if it[1] >= end), default=len(body))
        if _END_MARKER.match(body[end:nxt]):
            return True
        succ = {s for s, _, _ in self.successor_tuples(v.doc_id)}
        for j, (_, sj, ej, _, rj, _) in enumerate(items):
            if j == i or sj < 0 or rj.doc_id not in succ:
                continue
            lo, hi = (end, sj) if sj >= end else (ej, start)
            if lo <= hi and not _SENT_END.search(body[lo:hi]) and _TRANSITION.search(body[lo:hi]):
                return True
        return False

    def _flag(self, r: Resolution, v: Validity | None, ref: CitedRef) -> str:
        if v is None:
            return "ambiguous" if r.method.endswith("ambiguous") or r.candidates else "not_found"
        flag = FLAG_OF_STATE[v.state]
        if flag in ("ok", "unknown", "conflict") and ref.article and self._article_missing(v.doc_id, ref.article):
            return "phantom_article"
        return flag

    def _article_missing(self, doc_id: str, article: str) -> bool:
        """The pack lists the document's articles (any segment, annexes included), the cited one is not among them,
        and no amendment could have inserted it (a document with amending events is never judged)."""
        span = self._art_doc.get(doc_id)
        if not span:
            return False
        target = str(article).lower()
        if any(self._art_low[self._art_no[row]] == target for row in range(*span)):
            return False
        return not any(e.kind in AMENDING for e in self.changes_in.get(doc_id, ()))

    def _suggestion(self, r: Resolution, v: Validity | None, on: str, flag: str, ref: CitedRef) -> str | None:
        if flag == "superseded_mention":
            return None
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
        if flag == "conflict":
            return "Các nguồn ghi hiệu lực khác nhau: kiểm tra trên vbpl.vn trước khi dẫn chiếu."
        if flag == "phantom_article":
            return f"{v.label} không có Điều {ref.article}."
        return None

    def repair_prompt(self, report: CitationReport) -> str | None:
        """One Vietnamese instruction to revise the answer to the law in force on the report's date; None when the
        report is ok."""
        bad = [c for c in report.citations if c.flag in ("ended", "not_issued", "suspended", "phantom_article")]
        if not bad:
            return None
        lines = [f"Kiểm tra hiệu lực tại ngày {report.on}: câu trả lời dẫn chiếu văn bản không còn áp dụng được."]
        for c in bad:
            what = f"Điều {c.article} {c.text}" if c.article else c.text
            state = c.validity.text if c.validity else c.flag
            lines.append(f"- {what}: {state}." + (f" {c.suggestion}" if c.suggestion else ""))
        lines.append(f"Hãy sửa câu trả lời: dẫn chiếu văn bản còn hiệu lực tại ngày {report.on}. Nếu sự việc xảy ra "
                     "khi văn bản cũ còn hiệu lực, hãy nói rõ vì sao văn bản cũ vẫn được áp dụng.")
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


def _span(body: str, ref: CitedRef, pos: int) -> tuple[int, int, int]:
    """Where the reference sits in the (NFC) text: anchored on its document number when it has one (the extracted
    reference may drop the law's name: "Bộ luật 45/2019/QH14"), else on its words. Returns (start, end, doc_start):
    the span widened back to its "Điều N", and where the document reference as written begins (-1s: not found)."""
    num = _NUM_IN_TEXT.search(ref.document)
    if num:
        parts = re.split(r"\s*([/-])\s*", " ".join(num.group(1).split()))
        rx = re.compile(r"(?<![\w/])" + r"\s*".join(re.escape(x) for x in parts) + r"(?![\w])", re.I)
    else:
        toks = ref.document.split()
        if not toks:
            return -1, -1, -1
        rx = re.compile(r"\s+".join(map(re.escape, toks)), re.I)
    m = rx.search(body, pos) or rx.search(body)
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
        for am in re.finditer(rf"(?i)điều\s+{re.escape(ref.article)}(?![\w])", body[lo:doc_start]):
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
