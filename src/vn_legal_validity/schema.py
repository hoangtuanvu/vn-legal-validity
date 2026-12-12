"""The contract of the input tables ``pack build`` reads (docs/updates.md, E2).

Upstream sources change: ViLeOn moved its namespace in 2.0.0 and plans court data for v3; vbpl.vn's export grows new
statuses and relationship kinds. This module states, for every table the builder reads, the columns it needs, the
form of their values and the values the index knows, so that a new upstream version

- that drops or renames a needed column fails the build at once, naming the column and the closest names present;
- that changes a date format or a type, empties a needed column, or brings an unknown value on many rows builds a
  pack marked with *blocking* drift: ``pack gate`` and ``pack publish`` refuse it until a person has looked;
- that brings an unknown value on a few rows, or columns this contract has not seen, builds with *warnings* in the
  manifest's ``drift`` (the contract lists the columns upstream had when it was written, read or not).

The index reads every value through explicit lists (index.py), so a value it does not know is safe: an unknown
ViLeOn validity class or vbpl.vn status counts as ``unknown`` (never "in force"), and an unknown change kind never
ends a document (the event stays in the pack for display and ``changes_since``).
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import polars as pl

CONTRACT_VERSION = 1
UNKNOWN_SHARE_BLOCKS = 0.01     # an unknown value on more than 1% of a table's rows needs a person before publishing
BAD_DATE_SHARE_BLOCKS = 0.005   # more than 0.5% of a date column's values in another form

# The values the index knows (index.py reads them through these lists; the real inputs hold exactly these).
VN_LEGAL_VALIDITY = frozenset({
    "expired", "in_force", "in_force_amended", "not_applicable", "not_yet_effective", "presumed_in_force_amended",
    "superseded", "unknown", "partially_expired"})
VILEON_KINDS = frozenset({"amended", "partially_expired", "partially_repealed", "repealed", "replaced"})
VBPL_STATUSES = frozenset({
    "Chưa có hiệu lực", "Chưa xác định", "Còn hiệu lực", "Hết hiệu lực một phần", "Hết hiệu lực toàn bộ",
    "Không còn phù hợp", "Ngưng hiệu lực", "Ngưng hiệu lực một phần"})
VBPL_RELATIONSHIPS = frozenset({
    "Bãi bỏ", "Bản dịch", "Công bố", "Căn cứ", "Dẫn chiếu", "Giải thích", "Hướng dẫn áp dụng", "Hợp nhất",
    "Quy định chi tiết, hướng dẫn thi hành", "Sửa đổi, bổ sung", "Thay thế", "Tạm ngưng hiệu lực",
    "Văn bản HD, QĐ chi tiết", "Văn bản bị hết hiệu lực 1 phần", "Văn bản bị đình chỉ", "Văn bản bị đình chỉ 1 phần",
    "Văn bản bổ sung", "Văn bản căn cứ", "Văn bản dẫn chiếu", "Văn bản hết hiệu lực", "Văn bản liên quan khác",
    "Văn bản quy định hết hiệu lực", "Văn bản quy định hết hiệu lực 1 phần", "Văn bản sửa đổi", "Văn bản đình chỉ",
    "Văn bản đình chỉ 1 phần", "Văn bản được HD, QĐ chi tiết", "Văn bản được bổ sung", "Văn bản được sửa đổi",
    "Đình chỉ thi hành", "Đính chính"})

_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DMY = re.compile(r"^\d{1,2}/\d{1,2}/\d{4}$")
_TEXT_TYPES = (pl.String, pl.Categorical, pl.Enum, pl.Null)
_INT_TYPES = (pl.Int8, pl.Int16, pl.Int32, pl.Int64, pl.UInt8, pl.UInt16, pl.UInt32, pl.UInt64, pl.Null)


@dataclass(frozen=True)
class Column:
    name: str
    form: str = "text"                     # text | id | date_iso | date_dmy | bool | int
    required: bool = True                  # the column must exist (it may hold nulls)
    known: frozenset[str] | None = None    # the values the index knows; None: any value
    verdict: bool = False                  # an unknown value changes verdicts: on many rows it blocks
    nonempty: bool = False                 # entirely null means a renamed or broken column: blocks


@dataclass(frozen=True)
class Table:
    source: str
    name: str
    columns: tuple[Column, ...]
    required: bool = True
    known_extra: frozenset[str] = frozenset()   # columns upstream had when this contract was written, not read

    @property
    def label(self) -> str:
        return f"{self.source}.{self.name}"

    @property
    def file(self) -> str:
        return f"{self.name}.parquet"


VILEON_TABLES = (
    Table("vileon", "documents", (
        Column("doc_id", "id", nonempty=True), Column("doc_number", nonempty=True), Column("doc_type_vi"),
        Column("title_vi"), Column("title_core", required=False), Column("doc_number_key", required=False),
        Column("issue_date", "date_iso"), Column("effective_date", "date_iso"), Column("expiry_date", "date_iso"),
        Column("validity", known=VN_LEGAL_VALIDITY, verdict=True, nonempty=True),
        Column("status_text_conflict", "bool", required=False)), known_extra=frozenset({
        "area_id", "doc_class", "doc_type_code", "effective_date_src", "has_articles", "in_force", "iri",
        "issue_date_check", "issue_date_source", "issuer_codes_unmatched", "issuer_ids", "issuer_method",
        "legal_force_rank", "n_articles_appendix", "n_articles_main", "n_chapters", "source_dataset", "status_code",
        "status_date", "status_raw", "tier", "url", "validity_evidence", "year"})),
    Table("vileon", "changes", (
        Column("acting_doc_id", "id", nonempty=True), Column("affected_doc_id", "id", nonempty=True),
        Column("kind", known=VILEON_KINDS, verdict=True, nonempty=True), Column("effective_date", "date_iso"),
        Column("change_id", "id", required=False), Column("evidence", required=False)), known_extra=frozenset({
        "acting_number", "affected_number", "affected_number_as_cited", "iri", "mentioned_date", "method",
        "rule_version"})),
    Table("vileon", "articles", (
        Column("article_id", "id", nonempty=True), Column("doc_id", "id", nonempty=True), Column("article_no"),
        Column("segment", required=False), Column("heading", required=False), Column("position", "int", required=False)),
        known_extra=frozenset({"chapter_heading", "chars", "iri", "n_chunks", "parent_id", "parent_kind",
                               "section_heading"})),
    Table("vileon", "sources", (
        Column("dataset", required=False), Column("revision", required=False), Column("licence", required=False)),
        required=False, known_extra=frozenset({"card_sha256", "content", "iri", "publisher", "repository"})),
)
VBPL_TABLES = (
    Table("vbpl", "metadata", (
        Column("id", "id", nonempty=True), Column("title"), Column("so_ky_hieu", nonempty=True),
        Column("ngay_ban_hanh", "date_dmy"), Column("loai_van_ban"), Column("ngay_co_hieu_luc", "date_dmy"),
        Column("ngay_het_hieu_luc", "date_dmy"), Column("co_quan_ban_hanh"), Column("pham_vi"),
        Column("tinh_trang_hieu_luc", known=VBPL_STATUSES, verdict=True, nonempty=True)), known_extra=frozenset({
        "chuc_danh", "linh_vuc", "nganh", "ngay_dang_cong_bao", "nguoi_ky", "nguon_thu_thap", "thong_tin_ap_dung"})),
    Table("vbpl", "relationships", (
        Column("doc_id", "id", nonempty=True), Column("other_doc_id", "id", nonempty=True),
        Column("relationship", known=VBPL_RELATIONSHIPS, nonempty=True)), required=False),
)


# The texts dataset (``pack build --texts``): sharded, documents-NNNNN-of-MMMMM.parquet, of which the build reads id and
# vn_text only (article_events.py), never the other columns.
TEXTS_TABLE = Table("texts", "documents", (Column("id", "id", nonempty=True), Column("vn_text", nonempty=True)),
                    known_extra=frozenset({
                        "article_titles", "checksum", "citations", "doc_number", "doc_type", "download_id",
                        "docx_url", "effective_date", "en_chars", "en_text", "gazette_number", "has_english",
                        "has_page", "has_pdf", "is_english", "issue_date", "issuer", "issuer_kind", "issuing_body",
                        "legal_area", "num_articles", "num_chapters", "num_citations", "num_diem", "num_khoan",
                        "parent_acts", "pdf_url", "section", "signer", "source", "status", "tier", "tier_name",
                        "title", "update_date", "url", "vn_chars", "year"}))


def _hints(name: str, present: list[str]) -> list[str]:
    return difflib.get_close_matches(name, present, n=2, cutoff=0.5)


def check_texts(shards: list[Path]) -> dict[str, Any]:
    """Every shard of the texts dataset against :data:`TEXTS_TABLE`, from the parquet schemas alone. A missing
    column fails at once (PackError, with the closest names present, as :func:`check_inputs` does); a column of
    another type is blocking drift; columns the contract has not seen are warnings. Returns the parts the build adds
    to the manifest's ``drift``."""
    from vn_legal_validity.pack import PackError

    t = TEXTS_TABLE
    names = {c.name for c in t.columns}
    problems: list[str] = []
    forms: dict[str, int] = {}
    extra: set[str] = set()
    for f in shards:
        try:
            schema = dict(pl.read_parquet_schema(f))
        except Exception as e:  # any reader error: the file is not a readable shard
            raise PackError(f"{f}: not a readable parquet file ({type(e).__name__}: {e})") from None
        present = list(schema)
        for c in t.columns:
            if c.required and c.name not in schema:
                hint = _hints(c.name, present)
                problems.append(f"{t.label} ({f.name}): no column {c.name!r}"
                                + (f" (closest present: {', '.join(map(repr, hint))})" if hint else ""))
            elif c.name in schema and (problem := _form_problem(c, schema[c.name])):
                where = f"{t.label}.{c.name}: {problem}"
                forms[where] = forms.get(where, 0) + 1
        extra |= set(schema) - names - t.known_extra
    if problems:
        more = f" (and {len(problems) - 5} more)" if len(problems) > 5 else ""
        raise PackError("the texts do not match the contract this build reads (vn_legal_validity/schema.py); an "
                        "upstream revision renamed or dropped them: " + "; ".join(problems[:5]) + more)
    return {"blocking": [f"{w} ({n} of {len(shards)} shards)" for w, n in sorted(forms.items())],
            "warnings": [f"{t.label}: new column(s) upstream, not read by this build: {', '.join(sorted(extra))}"]
            if extra else [], "new_columns": sorted(extra)}


def check_inputs(vileon_dir: Path, vbpl_dir: Path | None = None) -> dict[str, dict[str, Any]]:
    """Every required table and column of the inputs, from the parquet schemas alone (no data is read). Raises
    PackError listing all that is missing, with the closest column names present as hints; returns the schemas
    (``label -> {column: dtype}``) for :func:`drift`."""
    from vn_legal_validity.pack import PackError

    groups = [(Path(vileon_dir), VILEON_TABLES)] + ([(Path(vbpl_dir), VBPL_TABLES)] if vbpl_dir is not None else [])
    schemas: dict[str, dict[str, Any]] = {}
    problems: list[str] = []
    for root, tables in groups:
        for t in tables:
            f = root / t.file
            if not f.is_file():
                if t.required:
                    problems.append(f"{t.label}: {f} is missing")
                continue
            schema = dict(pl.read_parquet_schema(f))
            schemas[t.label] = schema
            present = list(schema)
            for c in t.columns:
                if c.required and c.name not in schema:
                    hint = _hints(c.name, present)
                    problems.append(f"{t.label}: no column {c.name!r}"
                                    + (f" (closest present: {', '.join(map(repr, hint))})" if hint else ""))
    if problems:
        raise PackError("the inputs do not match the contract this build reads (vn_legal_validity/schema.py); "
                        "an upstream release renamed or dropped them: " + "; ".join(problems))
    return schemas


def _form_problem(c: Column, dtype: Any) -> str | None:
    """Why ``dtype`` cannot hold ``c``'s values as the builder reads them, or None."""
    if c.form in ("text", "id"):
        ok = isinstance(dtype, _TEXT_TYPES) or (c.form == "id" and isinstance(dtype, _INT_TYPES))
        return None if ok else f"type {dtype}, expected text"
    if c.form == "date_iso":     # the builder compares ISO dates as text: a Date casts to ISO, a Datetime does not
        return None if isinstance(dtype, (*_TEXT_TYPES, pl.Date)) else f"type {dtype}, expected ISO date text"
    if c.form == "date_dmy":
        return None if isinstance(dtype, _TEXT_TYPES) else f"type {dtype}, expected DD/MM/YYYY text"
    if c.form == "bool":
        return None if isinstance(dtype, (pl.Boolean, pl.Null)) else f"type {dtype}, expected boolean"
    if c.form == "int":
        return None if isinstance(dtype, _INT_TYPES) else f"type {dtype}, expected integer"
    return None


def drift(frames: dict[str, pl.DataFrame], schemas: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """How the inputs differ from the contract: ``blocking`` problems (a pack that must not be published before a
    person looks), ``warnings``, unknown values by column, off-form dates, new columns. Unchanged inputs give empty
    lists. ``frames``: label -> the table as read; ``schemas``: from :func:`check_inputs`."""
    blocking: list[str] = []
    warnings: list[str] = []
    unknown_values: dict[str, dict[str, int]] = {}
    bad_dates: dict[str, dict[str, int]] = {}
    new_columns: dict[str, list[str]] = {}
    for t in (*VILEON_TABLES, *VBPL_TABLES):
        df, schema = frames.get(t.label), schemas.get(t.label)
        if df is None or schema is None:
            continue
        extra = sorted(set(schema) - {c.name for c in t.columns} - t.known_extra)
        if extra:
            new_columns[t.label] = extra
            warnings.append(f"{t.label}: new column(s) upstream, not read by this build: {', '.join(extra)}")
        n = df.height
        for c in t.columns:
            if c.name not in schema:
                continue
            where = f"{t.label}.{c.name}"
            if problem := _form_problem(c, schema[c.name]):
                blocking.append(f"{where}: {problem}")
                continue
            if c.name not in df.columns:
                continue
            col = df[c.name]
            if c.nonempty and n and col.null_count() == n:
                blocking.append(f"{where}: every value is empty (a renamed or broken column upstream?)")
                continue
            if c.known is not None:
                vc = col.drop_nulls().cast(pl.String).value_counts(sort=True)
                unknown = {str(v): int(k) for v, k in vc.iter_rows() if v not in c.known}
                if unknown:
                    unknown_values[where] = unknown
                    rows = sum(unknown.values())
                    share = rows / n if n else 0.0
                    shown = ", ".join(f"{v!r} ({k:,})" for v, k in list(unknown.items())[:5])
                    msg = (f"{where}: {rows:,} row(s) ({share:.2%}) hold values this build does not know: {shown}; "
                           + ("the index reads them as unknown" if c.verdict else "they are reported only"))
                    (blocking if c.verdict and share > UNKNOWN_SHARE_BLOCKS else warnings).append(msg)
            if c.form in ("date_iso", "date_dmy") and isinstance(schema[c.name], _TEXT_TYPES):
                values = col.drop_nulls().cast(pl.String)
                pattern = _ISO.pattern if c.form == "date_iso" else _DMY.pattern
                bad = int((~values.str.contains(pattern)).sum()) if values.len() else 0
                if bad:
                    bad_dates[where] = {"bad": bad, "values": int(values.len())}
                    share = bad / values.len()
                    msg = (f"{where}: {bad:,} of {values.len():,} dates ({share:.2%}) are not "
                           f"{'YYYY-MM-DD' if c.form == 'date_iso' else 'DD/MM/YYYY'}")
                    (blocking if share > BAD_DATE_SHARE_BLOCKS else warnings).append(msg)
    return {"contract": CONTRACT_VERSION, "blocking": blocking, "warnings": warnings,
            "unknown_values": unknown_values, "bad_dates": bad_dates, "new_columns": new_columns}


def accepted_new_relationships(rel_table: list[dict[str, Any]]) -> list[str]:
    """vbpl relationship kinds this build did not know that the data rule accepted as events: they change verdicts,
    so a person reviews them before the pack is published (blocking drift)."""
    return [f"vbpl.relationships.relationship: a new kind {r['relationship']!r} was accepted as "
            f"{r['mapped_kind']} by the data rule ({r['pairs_with_vileon_event']:,} pairs); review before publishing"
            for r in rel_table if r.get("accepted") and r.get("relationship") not in VBPL_RELATIONSHIPS]
