"""Data packs (docs/design.md §4): built from ViLeOn's KG tables and, optionally, vbpl.vn metadata; loaded and
verified by the index. A pack is a directory: manifest.json, documents.parquet, events.parquet, articles.parquet.

The pack holds metadata only. ViLeOn's change-event evidence sentences are quoted from document text, so they go in
only with ``evidence=True`` (local packs); a distributed pack waits for the release review.
"""

from __future__ import annotations

import datetime as dt
import gc
import hashlib
import json
import os
import secrets
import shutil
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import polars as pl

from vn_legal_validity.dates import dmy_to_iso
from vn_legal_validity.issuers import is_local_issuer, is_local_number, is_local_scope, same_body
from vn_legal_validity.vendor import vnlegal_text as V

FORMAT_VERSION = 1                  # the format this build writes for packs without an adopter's metadata
FORMAT_VERSION_METADATA = 2         # a pack with an adopter's metadata source: readers must know the meta_* columns
SUPPORTED_FORMAT_VERSIONS = (1, 2)  # the formats this build reads (docs/release.md)
FILES = ("documents.parquet", "events.parquet", "articles.parquet")
VILEON_AS_OF = "2026-11-08"          # ViLeOn 2.0.0: "Validity of documents is derived as of 2026-11-08"
VBPL_AS_OF = "2026-08-08"            # th1nhng0/vietnamese-legal-documents @ 8977887f17be
VBPL_DATASET = "th1nhng0/vietnamese-legal-documents"
VBPL_EXCLUDED_TYPES = ("Bản dịch văn bản",)   # translations: not normative documents
# vbpl relationship types become events only when the data supports them (docs/design.md §4)
MIN_SUPPORT = 30
MIN_SUPPORT_SHARE = 0.25     # real data: change links 0.37-0.66, legal-basis / reference links <= 0.04
MIN_DIRECTION = 0.95
MIN_KIND = 0.80
SUPERSEDING = ("replaced", "repealed")
AMENDING = ("amended", "partially_repealed", "partially_expired")

DOC_COLUMNS = ("doc_id", "source", "vileon_id", "vbpl_id", "number", "number_key", "vbpl_key", "doc_type", "title",
               "title_core", "issuer", "scope", "vileon_issue_date", "vileon_effective_date", "vileon_expiry_date",
               "vileon_validity", "vileon_status_text_conflict", "vbpl_issue_date", "vbpl_effective_date",
               "vbpl_end_date", "vbpl_status")
META_COLUMNS = ("meta_id", "meta_issue_date", "meta_effective_date", "meta_end_date", "meta_status", "meta_as_of")
METADATA_STATUSES = ("in_force", "ended", "partly_ended", "suspended", "not_yet_effective", "unknown")
EVENT_COLUMNS = ("event_id", "source", "kind", "acting_doc_id", "affected_doc_id", "effective_date", "evidence",
                 "relationship")


class PackError(Exception):
    """A pack that cannot be built, found or trusted."""


# ----------------------------------------------------------------------------------------------- locations
def packs_dir() -> Path:
    return Path(os.environ.get("VN_LEGAL_VALIDITY_PACKS") or Path.home() / ".cache" / "vn-legal-validity" / "packs")


def find_pack(ref: str | os.PathLike | None = None) -> Path:
    """A pack directory from a path, a name in :func:`packs_dir`, ``$VN_LEGAL_VALIDITY_PACK``, else the pack
    ``current`` points to in the packs directory (``pack activate``), else the newest pack."""
    ref = ref or os.environ.get("VN_LEGAL_VALIDITY_PACK")
    if ref:
        for cand in (Path(ref).expanduser(), packs_dir() / str(ref)):
            if (cand / "manifest.json").is_file():
                return cand
        raise PackError(f"no pack at {ref!r} (looked for manifest.json there and in {packs_dir()})")
    if (packs_dir() / CURRENT / "manifest.json").is_file():
        return packs_dir() / CURRENT
    found = sorted((p for p in packs_dir().glob("*/manifest.json") if not p.parent.name.startswith(".")),
                   key=lambda p: p.stat().st_mtime)
    if not found:
        raise PackError(f"no pack in {packs_dir()}: build one with `vn-legal-validity pack build`")
    return found[-1].parent


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def read_manifest(pack_dir: Path, *, check_format: bool = True) -> dict[str, Any]:
    """The pack's manifest. ``check_format`` (default) refuses a pack this build cannot read; inspection tools
    (``pack info``, ``verify``, ``doctor``) pass False to show it anyway."""
    try:
        m = json.loads((Path(pack_dir) / "manifest.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise PackError(f"{pack_dir}: no manifest.json") from None
    except json.JSONDecodeError as e:
        raise PackError(f"{pack_dir}/manifest.json: not valid JSON ({e})") from None
    if check_format and m.get("format_version") not in SUPPORTED_FORMAT_VERSIONS:
        raise PackError(f"{pack_dir}: {format_problem(m)}")
    return m


def format_problem(manifest: dict[str, Any]) -> str | None:
    """Why this build cannot read a pack of the manifest's format, or None when it can."""
    from vn_legal_validity import __version__

    v = manifest.get("format_version")
    if v in SUPPORTED_FORMAT_VERSIONS:
        return None
    supported = ", ".join(map(str, SUPPORTED_FORMAT_VERSIONS))
    return (f"pack format_version {v} is not supported by vn-legal-validity {__version__} (supported: {supported}): "
            "pull a pack built for this version, or upgrade the package")


def verify(pack_dir: Path) -> list[str]:
    """Problems with the pack's files against its manifest (empty when every checksum matches)."""
    m = read_manifest(pack_dir, check_format=False)
    problems = []
    if fmt := format_problem(m):
        problems.append(fmt)
    for name, digest in (m.get("files") or {}).items():
        f = Path(pack_dir) / name
        if not f.is_file():
            problems.append(f"{name}: missing")
        elif sha256_file(f) != digest:
            problems.append(f"{name}: checksum differs from the manifest")
    return problems


def read_table(pack_dir: Path, table: str, columns: list[str] | None = None) -> pl.DataFrame:
    """One table of the pack; ``columns`` reads only those of them that exist (the index reads what it uses, so
    headings and null evidence never reach memory)."""
    f = Path(pack_dir) / f"{table}.parquet"
    if not f.is_file():
        raise PackError(f"{pack_dir}: {table}.parquet missing")
    if columns is not None:
        present = set(pl.read_parquet_schema(f))
        columns = [c for c in columns if c in present]
    return pl.read_parquet(f, columns=columns)


def read_tables(pack_dir: Path, columns: dict[str, list[str]] | None = None) -> dict[str, pl.DataFrame]:
    """Every table of the pack, read now (``columns``: table -> column names, as in :func:`read_table`)."""
    for name in FILES:          # fail on a missing file before reading anything
        if not (Path(pack_dir) / name).is_file():
            raise PackError(f"{pack_dir}: {name} missing")
    return {name.removesuffix(".parquet"): read_table(pack_dir, name.removesuffix(".parquet"),
                                                      (columns or {}).get(name.removesuffix(".parquet")))
            for name in FILES}


class LazyTables(Mapping):
    """The pack's tables read on access and never cached, so each one is freed once the index has built its part:
    the load's peak memory holds one table at a time."""

    def __init__(self, pack_dir: Path, columns: dict[str, list[str]] | None = None):
        for name in FILES:
            if not (Path(pack_dir) / name).is_file():
                raise PackError(f"{pack_dir}: {name} missing")
        self.pack_dir, self.columns = Path(pack_dir), dict(columns or {})

    def __getitem__(self, table: str) -> pl.DataFrame:
        if f"{table}.parquet" not in FILES:
            raise KeyError(table)
        return read_table(self.pack_dir, table, self.columns.get(table))

    def __iter__(self):
        return (name.removesuffix(".parquet") for name in FILES)

    def __len__(self) -> int:
        return len(FILES)


# ----------------------------------------------------------------------------------------------- building
def _key(number: str | None) -> str | None:
    return V.docnum_key(number) if number else None


def _str(v) -> str | None:
    return None if v is None or v == "" else str(v)


def _read_vileon(vileon_dir: Path) -> dict[str, pl.DataFrame]:
    tables = {}
    for name in ("documents", "changes", "articles", "sources"):
        f = Path(vileon_dir) / f"{name}.parquet"
        if f.is_file():
            tables[name] = pl.read_parquet(f)
    missing = [n for n in ("documents", "changes", "articles") if n not in tables]
    if missing:
        raise PackError(f"{vileon_dir}: ViLeOn KG tables missing: {missing} (rebuild ViLeOn with vlonto)")
    return tables


def _read_vbpl(vbpl_dir: Path) -> tuple[pl.DataFrame, pl.DataFrame]:
    meta_f, rel_f = Path(vbpl_dir) / "metadata.parquet", Path(vbpl_dir) / "relationships.parquet"
    if not meta_f.is_file():
        raise PackError(f"{vbpl_dir}: metadata.parquet missing ({VBPL_DATASET})")
    meta = pl.read_parquet(meta_f, columns=["id", "title", "so_ky_hieu", "ngay_ban_hanh", "loai_van_ban",
                                            "ngay_co_hieu_luc", "ngay_het_hieu_luc", "co_quan_ban_hanh", "pham_vi",
                                            "tinh_trang_hieu_luc"])
    meta = meta.filter(~pl.col("loai_van_ban").is_in(list(VBPL_EXCLUDED_TYPES)) | pl.col("loai_van_ban").is_null())
    meta = meta.with_columns(
        pl.col("id").cast(pl.Utf8),
        pl.col("so_ky_hieu").map_elements(_key, return_dtype=pl.Utf8).alias("vbpl_key"),
        pl.col("ngay_ban_hanh").map_elements(dmy_to_iso, return_dtype=pl.Utf8).alias("vbpl_issue_date"),
        pl.col("ngay_co_hieu_luc").map_elements(dmy_to_iso, return_dtype=pl.Utf8).alias("vbpl_effective_date"),
        pl.col("ngay_het_hieu_luc").map_elements(dmy_to_iso, return_dtype=pl.Utf8).alias("vbpl_end_date"),
    ).unique("id", keep="first", maintain_order=True)
    rel = pl.read_parquet(rel_f).with_columns(pl.col("doc_id").cast(pl.Utf8), pl.col("other_doc_id").cast(pl.Utf8)) \
        if rel_f.is_file() else pl.DataFrame(schema={"doc_id": pl.Utf8, "other_doc_id": pl.Utf8, "relationship": pl.Utf8})
    return meta, rel


def _match(left: pl.DataFrame, right: pl.DataFrame, names: tuple[str, str]) -> tuple[pl.DataFrame, dict[str, Any]]:
    """One-to-one pairs (lid, rid) of two document lists (columns lid|rid, key, issued): number key + issue date
    first, then a number key that is unique on both sides among the documents still unmatched, when the issue years
    agree (or a date is missing): two documents with one number but issue years apart are two documents, or one
    source's error. Never fuzzy."""
    lft = left.filter(pl.col("key").is_not_null())
    rgt = right.filter(pl.col("key").is_not_null())
    j = lft.filter(pl.col("issued").is_not_null()).join(rgt.filter(pl.col("issued").is_not_null()), on=["key", "issued"])
    one_l = j.group_by("lid").agg(pl.len().alias("n")).filter(pl.col("n") == 1).select("lid")
    one_r = j.group_by("rid").agg(pl.len().alias("n")).filter(pl.col("n") == 1).select("rid")
    by_date = j.join(one_l, on="lid").join(one_r, on="rid").select("lid", "rid")
    rest_l = lft.join(by_date, on="lid", how="anti")
    rest_r = rgt.join(by_date, on="rid", how="anti")
    ul = rest_l.group_by("key").agg(pl.len().alias("n")).filter(pl.col("n") == 1).select("key")
    ur = rest_r.group_by("key").agg(pl.len().alias("n")).filter(pl.col("n") == 1).select("key")
    pairs = rest_l.join(ul, on="key").join(rest_r.join(ur, on="key"), on="key", suffix="_b")
    same_year = (pl.col("issued").is_null() | pl.col("issued_b").is_null()
                 | (pl.col("issued").str.slice(0, 4) == pl.col("issued_b").str.slice(0, 4)))
    by_key = pairs.filter(same_year).select("lid", "rid")
    rejected = pairs.filter(~same_year).sort("key")
    examples = [{"number_key": k, f"{names[0]}_year": a[:4], f"{names[1]}_year": b[:4]}
                for k, a, b in rejected.select("key", "issued", "issued_b").head(20).iter_rows()]
    return pl.concat([by_date, by_key]), {
        "by_number_and_date": by_date.height, "by_unique_number": by_key.height, "total": by_date.height + by_key.height,
        "rejected_year_mismatch": rejected.height, "rejected_examples": examples}


def crosswalk(vdocs: pl.DataFrame, meta: pl.DataFrame) -> tuple[pl.DataFrame, dict[str, Any]]:
    """ViLeOn doc_id <-> vbpl id, one to one (:func:`_match`)."""
    pairs, stats = _match(
        vdocs.select(pl.col("doc_id").cast(pl.Utf8).alias("lid"), pl.col("number_key").alias("key"),
                     pl.col("vileon_issue_date").alias("issued")),
        meta.select(pl.col("id").alias("rid"), pl.col("vbpl_key").alias("key"), pl.col("vbpl_issue_date").alias("issued")),
        ("vileon", "vbpl"))
    return pairs.rename({"lid": "doc_id", "rid": "id"}), stats


_ISSUER_EXAMPLES = 10


def _one_to_one(c: pl.DataFrame) -> pl.DataFrame:
    """The pairs of ``c`` (lid, rid) whose document and row each appear once among ``c``'s pairs."""
    one_l = c.group_by("lid").agg(pl.len().alias("n")).filter(pl.col("n") == 1).select("lid")
    one_r = c.group_by("rid").agg(pl.len().alias("n")).filter(pl.col("n") == 1).select("rid")
    return c.join(one_l, on="lid").join(one_r, on="rid").select("lid", "rid")


def _with_issuer_verdicts(c: pl.DataFrame) -> pl.DataFrame:
    """``c`` (a document's ``issuer``, a row's ``issuer_m``) with ``same``: whether the two name the same body, null
    when either names none (:func:`vn_legal_validity.issuers.same_body`)."""
    same = [same_body(a, b) for a, b in c.select("issuer", "issuer_m").iter_rows()]
    return c.with_columns(pl.Series("same", same, dtype=pl.Boolean))


def _issuer_example(r: dict[str, Any]) -> dict[str, Any]:
    return {"number_key": r["key"], "pack_issuer": r["issuer"], "metadata_issuer": r["issuer_m"]}


def _match_local(left: pl.DataFrame, right: pl.DataFrame) -> tuple[pl.DataFrame, dict[str, Any]]:
    """:func:`_match` for local documents, whose numbers several provinces share (25/2024/QĐ-UBND exists for many
    of them), with the issuer (``left``: lid, key, issued, issuer; ``right``: rid, key, issued, issuer):

    1. the same number key and issue date, unless the two issuers name two bodies; one to one among those pairs;
    2. then the same number key and issue year (or a date missing), with an issuer on both sides naming the same
       body; one to one among those pairs.

    A row from province A therefore joins A's document even when the pack also holds B's with that number, and never
    B's alone. Rows left apart because the issuers differ, or because an issuer was missing where it would decide,
    are counted with examples."""
    lft = left.filter(pl.col("key").is_not_null())
    rgt = right.filter(pl.col("key").is_not_null())
    c1 = _with_issuer_verdicts(lft.filter(pl.col("issued").is_not_null())
                               .join(rgt.filter(pl.col("issued").is_not_null()), on=["key", "issued"], suffix="_m"))
    by_date = _one_to_one(c1.filter(pl.col("same").is_null() | pl.col("same")))
    rest_l = lft.join(by_date, on="lid", how="anti")
    rest_r = rgt.join(by_date, on="rid", how="anti")
    c2 = rest_l.join(rest_r, on="key", suffix="_m")
    same_year = (pl.col("issued").is_null() | pl.col("issued_m").is_null()
                 | (pl.col("issued").str.slice(0, 4) == pl.col("issued_m").str.slice(0, 4)))
    years_apart = c2.filter(~same_year)
    c2 = _with_issuer_verdicts(c2.filter(same_year))
    by_key = _one_to_one(c2.filter(pl.col("same").fill_null(False)))
    pairs = pl.concat([by_date, by_key])
    joined = set(pairs["rid"].to_list())
    candidates = pl.concat([c1.select("rid", "key", "issuer", "issuer_m", "same"),
                            c2.select("rid", "key", "issuer", "issuer_m", "same")])
    apart = candidates.filter(~pl.col("rid").is_in(list(joined)))
    no_issuer = apart.filter(pl.col("same").is_null())
    differs = apart.filter(pl.col("same").not_() & ~pl.col("rid").is_in(no_issuer["rid"].unique().to_list()))
    years_apart = _with_issuer_verdicts(years_apart).filter(pl.col("same").fill_null(True))
    year_examples = [{"number_key": k, "pack_year": a[:4], "metadata_year": b[:4]}
                     for k, a, b in years_apart.sort("key").select("key", "issued", "issued_m").head(20).iter_rows()]
    return pairs, {
        "by_number_and_date": by_date.height, "by_unique_number": by_key.height, "total": pairs.height,
        "rejected_year_mismatch": years_apart.height, "rejected_examples": year_examples,
        "issuer_mismatch_pairs": c1.filter(pl.col("same").not_()).height + c2.filter(pl.col("same").not_()).height,
        "kept_apart_issuer_differs": differs["rid"].n_unique(),
        "kept_apart_no_issuer": no_issuer["rid"].n_unique(),
        "issuer_differs_examples": [_issuer_example(r) for r in
                                    differs.unique("rid", keep="first").sort("key").head(_ISSUER_EXAMPLES).iter_rows(named=True)],
        "no_issuer_examples": [_issuer_example(r) for r in
                               no_issuer.unique("rid", keep="first").sort("key").head(_ISSUER_EXAMPLES).iter_rows(named=True)],
    }


def _local_keys(left: pl.DataFrame, right: pl.DataFrame) -> set[str]:
    """The number keys of the metadata that name local documents: the number's type says so (…/QĐ-UBND, …/NQ-HĐND),
    or a pack document with that key is local (its scope or its issuer), or a row with it names a local issuer."""
    keys = set(right["key"].drop_nulls().to_list())
    local = {k for k in keys if is_local_number(k)}
    for k, issuer, scope in left.filter(pl.col("key").is_in(list(keys - local))).select("key", "issuer", "scope").iter_rows():
        if is_local_scope(scope) or is_local_issuer(issuer):
            local.add(k)
    for k, issuer in right.filter(pl.col("key").is_in(list(keys - local))).select("key", "issuer").iter_rows():
        if is_local_issuer(issuer):
            local.add(k)
    return local


def _match_metadata(docs_df: pl.DataFrame, mdf: pl.DataFrame) -> tuple[pl.DataFrame, dict[str, Any]]:
    """An adopter's metadata rows paired with a pack's documents (rid = the row number, lid = the doc id): central
    numbers by :func:`_match`, exactly as the ViLeOn ↔ vbpl crosswalk does (their type names the body: TT-BTC,
    NĐ-CP); local numbers by :func:`_match_local`, which also weighs the issuer. Both rules work key by key, so the
    split changes nothing for central numbers."""
    left = docs_df.select(pl.col("doc_id").alias("lid"), pl.coalesce("number_key", "vbpl_key").alias("key"),
                          pl.coalesce("vileon_issue_date", "vbpl_issue_date").alias("issued"), "issuer", "scope")
    right = mdf.select(pl.col("meta_row").cast(pl.Utf8).alias("rid"), pl.col("meta_key").alias("key"),
                       pl.col("meta_issue_date").alias("issued"), pl.col("meta_issuer").alias("issuer"))
    local = list(_local_keys(left, right))
    is_local = pl.col("key").is_in(local)
    central_pairs, cw = _match(left.filter(~is_local).select("lid", "key", "issued"),
                               right.filter(~is_local).select("rid", "key", "issued"), ("pack", "metadata"))
    local_pairs, lw = _match_local(left.filter(is_local).select("lid", "key", "issued", "issuer"),
                                   right.filter(is_local).select("rid", "key", "issued", "issuer"))
    stats = {
        "by_number_and_date": cw["by_number_and_date"] + lw["by_number_and_date"],
        "by_unique_number": cw["by_unique_number"] + lw["by_unique_number"],
        "total": cw["total"] + lw["total"],
        "rejected_year_mismatch": cw["rejected_year_mismatch"] + lw["rejected_year_mismatch"],
        "rejected_examples": (cw["rejected_examples"] + lw["rejected_examples"])[:20],
        "local_rows": right.filter(is_local).height,
        **{k: lw[k] for k in ("issuer_mismatch_pairs", "kept_apart_issuer_differs", "kept_apart_no_issuer",
                              "issuer_differs_examples", "no_issuer_examples")},
    }
    return pl.concat([central_pairs, local_pairs]), stats


def _meta_date(value) -> str | None:
    """A metadata date in any form :func:`as_date` reads; empty means none (never "today")."""
    from vn_legal_validity.dates import as_date

    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return as_date(value)


def _number_list(value) -> list[str]:
    """``successor_numbers``: a list, or one string separated by ``;`` ``,`` ``|`` or new lines."""
    import re

    if value is None:
        return []
    items = value if isinstance(value, list | tuple) else re.split(r"[;,|\n]", str(value))
    return [str(x).strip() for x in items if x is not None and str(x).strip()]


def read_metadata(path: Path, default_as_of: str | None = None) -> tuple[pl.DataFrame, dict[str, Any]]:
    """An adopter's validity metadata (docs/metadata-source.md): CSV, Parquet or JSON Lines. Rows without a number
    are counted and skipped; a bad status or date, or a row with no as_of, makes the whole file fail (PackError
    listing the rows), so a wrong export never reaches a pack."""
    from vn_legal_validity.dates import DateError

    path = Path(path)
    if not path.is_file():
        raise PackError(f"{path}: metadata file not found")
    suffix = path.suffix.lower()
    if suffix == ".csv":
        raw = pl.read_csv(path, infer_schema_length=0)
    elif suffix in (".parquet", ".pq"):
        raw = pl.read_parquet(path)
    elif suffix in (".jsonl", ".ndjson", ".json"):
        raw = pl.read_ndjson(path, infer_schema_length=None)
    else:
        raise PackError(f"{path}: metadata must be .csv, .parquet or .jsonl")
    missing = [c for c in ("number", "status") if c not in raw.columns]
    if missing:
        raise PackError(f"{path}: metadata needs the columns {', '.join(missing)} (docs/metadata-source.md)")
    try:
        default = _meta_date(default_as_of)
    except DateError as e:
        raise PackError(f"--metadata-as-of: {e}") from None
    rows, errors, no_number = [], [], 0
    for i, r in enumerate(raw.iter_rows(named=True), 1):
        number = _str(r.get("number"))
        if number is None or not number.strip():
            no_number += 1
            continue
        status = (_str(r.get("status")) or "").strip().lower()
        if status not in METADATA_STATUSES:
            errors.append(f"row {i}: status {r.get('status')!r} is not one of {', '.join(METADATA_STATUSES)}")
            continue
        try:
            dates = {k: _meta_date(r.get(k)) for k in ("issue_date", "effective_date", "end_date", "as_of")}
        except DateError as e:
            errors.append(f"row {i}: date {e}")
            continue
        as_of = dates["as_of"] or default
        if as_of is None:
            errors.append(f"row {i}: no as_of (give the column, or --metadata-as-of for the whole file)")
            continue
        rows.append({"meta_row": i, "meta_id": _str(r.get("id")) or f"row{i}", "number": number.strip(),
                     "meta_key": _key(number.strip()), "meta_type": _str(r.get("doc_type")),
                     "meta_issuer": _str(r.get("issuer")), "meta_title": _str(r.get("title")),
                     "meta_issue_date": dates["issue_date"], "meta_effective_date": dates["effective_date"],
                     "meta_end_date": dates["end_date"], "meta_status": status, "meta_as_of": as_of,
                     "successors": _number_list(r.get("successor_numbers"))})
    if errors:
        more = f" (and {len(errors) - 10} more)" if len(errors) > 10 else ""
        raise PackError(f"{path}: {len(errors)} bad metadata row(s): " + "; ".join(errors[:10]) + more)
    schema: dict[str, Any] = {"meta_row": pl.Int64, "meta_id": pl.Utf8, "number": pl.Utf8, "meta_key": pl.Utf8, "meta_type": pl.Utf8,
              "meta_issuer": pl.Utf8, "meta_title": pl.Utf8, "meta_issue_date": pl.Utf8, "meta_effective_date": pl.Utf8,
              "meta_end_date": pl.Utf8, "meta_status": pl.Utf8, "meta_as_of": pl.Utf8, "successors": pl.List(pl.Utf8)}
    return pl.DataFrame(rows, schema=schema), {"rows": raw.height, "rows_without_number": no_number, "rows_used": len(rows)}


def _with_metadata(docs_df: pl.DataFrame, events_df: pl.DataFrame, mdf: pl.DataFrame,
                   stats: dict[str, Any]) -> tuple[pl.DataFrame, pl.DataFrame]:
    """The metadata rows joined to the pack's documents one to one (:func:`_match_metadata`: number key + issue date,
    and for local documents the issuer too), the rest added as metadata-only documents ``meta:<id>``, and each row's
    successor numbers as ``replaced`` events (only a number that names exactly one document, and only for a pair no
    source links yet)."""
    from collections import defaultdict

    pairs, cw = _match_metadata(docs_df, mdf)
    row_doc = dict(zip(pairs["rid"].to_list(), pairs["lid"].to_list(), strict=True))
    used_ids: set[str] = set(docs_df["doc_id"].to_list())
    meta_cols = ["meta_id", "meta_issue_date", "meta_effective_date", "meta_end_date", "meta_status", "meta_as_of"]
    joined, only = [], []
    for r in mdf.iter_rows(named=True):
        doc = row_doc.get(str(r["meta_row"]))
        if doc is not None:
            joined.append({"doc_id": doc, **{c: r[c] for c in meta_cols}})
            continue
        doc = f"meta:{r['meta_id']}"
        if doc in used_ids:
            doc = f"meta:{r['meta_id']}#{r['meta_row']}"
        used_ids.add(doc)
        row_doc[str(r["meta_row"])] = doc
        title = r["meta_title"] or " ".join(x for x in (r["meta_type"], r["number"]) if x)
        only.append({"doc_id": doc, "source": "metadata", "vileon_id": None, "vbpl_id": None, "number": r["number"],
                     "number_key": r["meta_key"], "vbpl_key": None, "doc_type": r["meta_type"], "title": title,
                     "title_core": None, "issuer": r["meta_issuer"], "scope": None, "vileon_issue_date": None,
                     "vileon_effective_date": None, "vileon_expiry_date": None, "vileon_validity": None,
                     "vileon_status_text_conflict": False, "vbpl_issue_date": None, "vbpl_effective_date": None,
                     "vbpl_end_date": None, "vbpl_status": None, **{c: r[c] for c in meta_cols}})
    schema = {c: pl.Utf8 for c in (*DOC_COLUMNS, *META_COLUMNS)} | {"vileon_status_text_conflict": pl.Boolean}
    joined_df = pl.DataFrame(joined, schema={"doc_id": pl.Utf8, **{c: pl.Utf8 for c in meta_cols}})
    docs_df = docs_df.join(joined_df, on="doc_id", how="left", maintain_order="left").with_columns(
        pl.when(pl.col("meta_status").is_not_null()).then(pl.col("source") + pl.lit("+metadata"))
        .otherwise(pl.col("source")).alias("source"))
    docs_df = pl.concat([docs_df.select(*DOC_COLUMNS, *META_COLUMNS),
                         pl.DataFrame(only, schema=schema).select(*DOC_COLUMNS, *META_COLUMNS)], how="vertical_relaxed")
    by_key: dict[str, set[str]] = defaultdict(set)
    for d, k1, k2 in docs_df.select("doc_id", "number_key", "vbpl_key").iter_rows():
        for k in (k1, k2):
            if k:
                by_key[k].add(d)
    linked = set(zip(events_df["acting_doc_id"].to_list(), events_df["affected_doc_id"].to_list(), strict=True))
    new, unresolved, ambiguous, already = [], 0, 0, 0
    for r in mdf.filter(pl.col("successors").list.len() > 0).iter_rows(named=True):
        affected = row_doc[str(r["meta_row"])]
        for j, number in enumerate(r["successors"]):
            cands = by_key.get(_key(number) or "", set())
            if len(cands) != 1:
                unresolved += not cands
                ambiguous += len(cands) > 1
                continue
            acting = next(iter(cands))
            if acting == affected or (acting, affected) in linked:
                already += 1
                continue
            linked.add((acting, affected))
            new.append({"event_id": f"metadata:{r['meta_row']}:{j}", "source": "metadata", "kind": "replaced",
                        "acting_doc_id": acting, "affected_doc_id": affected, "effective_date": r["meta_end_date"],
                        "evidence": None, "relationship": None})
    if new:
        events_df = pl.concat([events_df, pl.DataFrame(new, schema={c: pl.Utf8 for c in EVENT_COLUMNS})])
    stats.update({"crosswalk": cw, "matched": len(joined), "metadata_only_documents": len(only),
                  "kept_apart_issuer_differs": cw["kept_apart_issuer_differs"],
                  "kept_apart_no_issuer": cw["kept_apart_no_issuer"],
                  "successor_events": len(new), "successor_numbers_unresolved": unresolved,
                  "successor_numbers_ambiguous": ambiguous, "successor_numbers_already_linked": already})
    return docs_df, events_df


def _apply_metadata(docs_df: pl.DataFrame, events_df: pl.DataFrame, metadata: Path, metadata_as_of: str | None,
                    log: Callable[[str], None]) -> tuple[pl.DataFrame, pl.DataFrame, dict[str, Any]]:
    """An adopter's metadata file read (:func:`read_metadata`) and joined (:func:`_with_metadata`), the same way for
    ``pack build --metadata`` and ``pack overlay``; the stats carry the source's as-of date (its newest row)."""
    mdf, meta_stats = read_metadata(metadata, metadata_as_of)
    docs_df, events_df = _with_metadata(docs_df, events_df, mdf, meta_stats)
    meta_stats["as_of"] = mdf["meta_as_of"].max() if mdf.height else metadata_as_of
    apart = meta_stats["kept_apart_issuer_differs"] + meta_stats["kept_apart_no_issuer"]
    log(f"metadata: {meta_stats['rows_used']:,} rows, {meta_stats['matched']:,} matched, "
        f"{meta_stats['metadata_only_documents']:,} new documents, {meta_stats['successor_events']:,} events"
        + (f" ({apart:,} kept apart by the issuer)" if apart else ""))
    return docs_df, events_df, meta_stats


def _metadata_digest(metadata_sha256: str, metadata_as_of: str | None, metadata_name: str | None) -> str:
    """What names a pack built with ``--metadata``: the file and the options that change the pack, so another
    ``--metadata-as-of`` or ``--metadata-name`` never writes over a pack of the same file (:func:`_overlay_digest`
    adds the base pack)."""
    payload = {"metadata": metadata_sha256, "metadata_as_of": metadata_as_of, "metadata_name": metadata_name}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _metadata_source(metadata: Path, metadata_name: str | None, meta_stats: dict[str, Any], digest: str) -> dict[str, Any]:
    """The manifest's record of an adopter's metadata source."""
    return {"name": "metadata", "dataset": metadata_name or metadata.name, "as_of": meta_stats["as_of"],
            "licence": "the adopter's own data: a pack built with it stays with the adopter",
            "attribution": metadata_name or "the adopter's validity metadata", "inputs": {metadata.name: digest}}


def _vileon_documents(t: pl.DataFrame) -> pl.DataFrame:
    def col(name, dtype=pl.Utf8):
        return pl.col(name).cast(dtype) if name in t.columns else pl.lit(None, dtype=dtype)

    return t.select(
        col("doc_id").alias("doc_id"),
        col("doc_number").alias("number"),
        pl.when(col("doc_number_key").is_not_null()).then(col("doc_number_key"))
        .otherwise(col("doc_number").map_elements(_key, return_dtype=pl.Utf8)).alias("number_key")
        if "doc_number_key" in t.columns else col("doc_number").map_elements(_key, return_dtype=pl.Utf8).alias("number_key"),
        col("doc_type_vi").alias("doc_type"),
        col("title_vi").alias("title"),
        col("title_core").alias("title_core"),
        col("issue_date").alias("vileon_issue_date"),
        col("effective_date").alias("vileon_effective_date"),
        col("expiry_date").alias("vileon_expiry_date"),
        col("validity").alias("vileon_validity"),
        col("status_text_conflict", pl.Boolean).fill_null(False).alias("vileon_status_text_conflict"),
    )


def _relationship_table(rel: pl.DataFrame, cw: pl.DataFrame, vevents: pl.DataFrame) -> list[dict[str, Any]]:
    """How each vbpl relationship type lines up with ViLeOn's change events. Among a type's rows whose two documents
    both have ViLeOn records: ``support`` is the share that ViLeOn also links by a change event (legal-basis or
    reference links almost never are: they are not changes), ``direction_share`` how consistently the event's acting
    document sits on one side, and the kind shares what those events are. A type becomes events only when all hold
    (MIN_SUPPORT pairs, MIN_SUPPORT_SHARE, MIN_DIRECTION, MIN_KIND)."""
    if rel.height == 0 or cw.height == 0:
        return []
    m = cw.rename({"doc_id": "vd", "id": "vid"})
    r = rel.join(m.rename({"vd": "d_doc", "vid": "doc_id"}), on="doc_id") \
        .join(m.rename({"vd": "d_other", "vid": "other_doc_id"}), on="other_doc_id").with_row_index("rid")
    ev = vevents.select(pl.col("acting_doc_id").alias("a"), pl.col("affected_doc_id").alias("f"), "kind")
    fwd = r.join(ev, left_on=["d_doc", "d_other"], right_on=["a", "f"]).with_columns(pl.lit("doc").alias("actor"))
    bwd = r.join(ev, left_on=["d_doc", "d_other"], right_on=["f", "a"]).with_columns(pl.lit("other").alias("actor"))
    both = pl.concat([fwd.select("rid", "relationship", "actor", "kind"), bwd.select("rid", "relationship", "actor", "kind")])
    totals = dict(rel.group_by("relationship").agg(pl.len()).iter_rows())
    cw_rows = dict(r.group_by("relationship").agg(pl.len()).iter_rows())
    out = []
    for (name,), g in both.group_by(["relationship"], maintain_order=True):
        n = g.height
        n_doc = int((g["actor"] == "doc").sum())
        actor = "doc" if n_doc >= n - n_doc else "other"
        share = max(n_doc, n - n_doc) / n
        with_event = g["rid"].n_unique()
        support = with_event / cw_rows.get(name, with_event)
        kinds = g.filter(pl.col("actor") == actor)["kind"].value_counts(sort=True)
        k = dict(zip(kinds["kind"].to_list(), kinds["count"].to_list(), strict=True))
        nk = sum(k.values())
        replaced = k.get("replaced", 0) / nk
        superseding = sum(k.get(x, 0) for x in SUPERSEDING) / nk
        amending = sum(k.get(x, 0) for x in AMENDING) / nk
        mapped = None
        if with_event >= MIN_SUPPORT and support >= MIN_SUPPORT_SHARE and share >= MIN_DIRECTION:
            mapped = "replaced" if replaced >= MIN_KIND else "superseded" if superseding >= MIN_KIND else \
                "amended" if amending >= MIN_KIND else None
        out.append({"relationship": name, "rows": int(totals.get(name, 0)), "rows_both_in_vileon": int(cw_rows.get(name, 0)),
                    "pairs_with_vileon_event": int(with_event), "support": round(support, 4), "actor": actor,
                    "direction_share": round(share, 4), "kind_counts": k, "replaced_share": round(replaced, 4),
                    "superseding_share": round(superseding, 4), "amending_share": round(amending, 4),
                    "accepted": mapped is not None, "mapped_kind": mapped})
    out.sort(key=lambda x: -x["pairs_with_vileon_event"])
    return out


def _law_level(doc: dict[str, Any]) -> bool:
    """Constitution, codes, laws and other National Assembly documents (number code QH...)."""
    if doc.get("doc_type") in ("Hiến pháp", "Bộ luật", "Luật"):
        return True
    parts = (doc.get("number_key") or doc.get("vbpl_key") or "").split("/")
    return len(parts) >= 3 and parts[2].startswith("QH")


def _vbpl_events(rel: pl.DataFrame, table: list[dict[str, Any]], vbpl_to_doc: dict[str, str],
                 docs: dict[str, dict[str, Any]], vileon_pairs: set[tuple[str, str]], vbpl_as_of: str,
                 stats: dict[str, int]) -> list[dict[str, Any]]:
    """Events from the accepted relationship types, with two consistency rules on vbpl's own data:
    - rank: a document below law level never ends or amends a law-level document (dropped);
    - own status: a "replacement" of a document vbpl itself lists as in force, dated before vbpl's snapshot, is a
      partial change (kind amended). A replacement dated after the snapshot stays: vbpl could not know yet."""
    accepted = {r["relationship"]: (r["actor"], r["mapped_kind"]) for r in table if r["accepted"]}
    rank = {"replaced": 0, "superseded": 1, "amended": 2}
    best: dict[tuple[str, str, str], dict[str, Any]] = {}
    sub = rel.filter(pl.col("relationship").is_in(list(accepted)))
    for i, (d, o, name) in enumerate(zip(sub["doc_id"].to_list(), sub["other_doc_id"].to_list(),
                                         sub["relationship"].to_list(), strict=True)):
        actor, kind = accepted[name]
        a, f = (d, o) if actor == "doc" else (o, d)
        a, f = vbpl_to_doc.get(a), vbpl_to_doc.get(f)
        if not a or not f or a == f or (a, f) in vileon_pairs or (f, a) in vileon_pairs:
            continue  # unknown document, a self-loop, or ViLeOn already has a dated event for the pair
        if _law_level(docs[f]) and not _law_level(docs[a]):
            stats["dropped_lower_rank"] += 1
            continue
        if kind in ("replaced", "superseded"):
            fd = docs[f]
            eff = fd["vbpl_end_date"] if fd.get("vbpl_status") in ("Hết hiệu lực toàn bộ", "Không còn phù hợp") \
                and fd.get("vbpl_end_date") else (docs[a]["vileon_effective_date"] or docs[a]["vbpl_effective_date"])
            if fd.get("vbpl_status") in ("Còn hiệu lực", "Hết hiệu lực một phần", "Ngưng hiệu lực một phần") \
                    and (eff is None or eff <= vbpl_as_of):
                kind = "amended"
                stats["downgraded_to_amended"] += 1
        cls = "end" if kind in ("replaced", "superseded") else "amend"
        cur = best.get((a, f, cls))
        if cur is not None and rank[cur["kind"]] <= rank[kind]:
            continue
        if cls != "end":
            eff = docs[a]["vileon_effective_date"] or docs[a]["vbpl_effective_date"]
        best[(a, f, cls)] = {"event_id": f"vbpl:{i}", "source": "vbpl", "kind": kind, "acting_doc_id": a,
                             "affected_doc_id": f, "effective_date": eff, "evidence": None, "relationship": name}
    return list(best.values())


def build_pack(*, vileon_dir: Path, out_dir: Path | None = None, vbpl_dir: Path | None = None,
               name: str | None = None, vileon_version: str = "2.0.0", vileon_as_of: str = VILEON_AS_OF,
               vbpl_as_of: str = VBPL_AS_OF, vbpl_revision: str | None = None, vbpl_dataset: str = VBPL_DATASET,
               evidence: bool = False, count_on: str | None = None, metadata: Path | None = None,
               metadata_as_of: str | None = None, metadata_name: str | None = None, vileon_commit: str | None = None,
               log: Callable[[str], None] = lambda s: None) -> Path:
    """Build a pack from ViLeOn's KG tables (and vbpl.vn metadata, and an adopter's own validity metadata,
    docs/metadata-source.md); returns its directory."""
    from vn_legal_validity import __version__
    from vn_legal_validity import schema as S

    vileon_dir = Path(vileon_dir)
    # The contract first (E2): a renamed or missing column fails here, before anything is read.
    schemas = S.check_inputs(vileon_dir, Path(vbpl_dir) if vbpl_dir is not None else None)
    vt = _read_vileon(vileon_dir)
    frames: dict[str, pl.DataFrame] = {f"vileon.{k}": v for k, v in vt.items()}
    vdocs = _vileon_documents(vt["documents"])
    log(f"ViLeOn: {vdocs.height:,} documents, {vt['changes'].height:,} change events")
    vevents = vt["changes"].select(
        pl.col("change_id").cast(pl.Utf8).alias("event_id") if "change_id" in vt["changes"].columns
        else pl.int_range(pl.len()).cast(pl.Utf8).alias("event_id"),
        pl.lit("vileon").alias("source"), pl.col("kind").cast(pl.Utf8),
        pl.col("acting_doc_id").cast(pl.Utf8), pl.col("affected_doc_id").cast(pl.Utf8),
        pl.col("effective_date").cast(pl.Utf8),
        (pl.col("evidence").cast(pl.Utf8) if evidence and "evidence" in vt["changes"].columns
         else pl.lit(None, dtype=pl.Utf8)).alias("evidence"),
        pl.lit(None, dtype=pl.Utf8).alias("relationship"))
    stats: dict[str, Any] = {"vileon_documents": vdocs.height, "vileon_events": vevents.height}
    rel_table: list[dict[str, Any]] = []
    if vbpl_dir is not None:
        meta, rel = _read_vbpl(Path(vbpl_dir))
        frames.update({"vbpl.metadata": meta, "vbpl.relationships": rel})
        cw, cw_stats = crosswalk(vdocs, meta)
        log(f"vbpl.vn: {meta.height:,} documents (translations left out), {rel.height:,} relationships; "
            f"crosswalk {cw_stats['total']:,}")
        stats.update({"vbpl_documents": meta.height, "vbpl_relationships": rel.height, "crosswalk": cw_stats})
        bcols = meta.select(pl.col("id").alias("vbpl_id"), "vbpl_key", pl.col("title").alias("vbpl_title"),
                            pl.col("so_ky_hieu").alias("vbpl_number"), pl.col("loai_van_ban").alias("vbpl_type"),
                            pl.col("co_quan_ban_hanh").alias("issuer"), pl.col("pham_vi").alias("scope"),
                            "vbpl_issue_date", "vbpl_effective_date", "vbpl_end_date",
                            pl.col("tinh_trang_hieu_luc").alias("vbpl_status"))
        matched = vdocs.join(cw.rename({"id": "vbpl_id"}), on="doc_id", how="left", maintain_order="left").join(
            bcols, on="vbpl_id", how="left", maintain_order="left")
        matched = matched.with_columns(pl.col("doc_id").alias("vileon_id"),
                                       pl.when(pl.col("vbpl_id").is_null()).then(pl.lit("vileon"))
                                       .otherwise(pl.lit("vileon+vbpl")).alias("source"))
        only = bcols.join(cw.rename({"id": "vbpl_id"}), on="vbpl_id", how="anti").with_columns(
            pl.concat_str([pl.lit("vbpl:"), pl.col("vbpl_id")]).alias("doc_id"), pl.lit("vbpl").alias("source"),
            pl.lit(None, dtype=pl.Utf8).alias("vileon_id"), pl.col("vbpl_number").alias("number"),
            pl.lit(None, dtype=pl.Utf8).alias("number_key"), pl.col("vbpl_type").alias("doc_type"),
            pl.col("vbpl_title").alias("title"), pl.lit(None, dtype=pl.Utf8).alias("title_core"),
            pl.lit(None, dtype=pl.Utf8).alias("vileon_issue_date"),
            pl.lit(None, dtype=pl.Utf8).alias("vileon_effective_date"),
            pl.lit(None, dtype=pl.Utf8).alias("vileon_expiry_date"), pl.lit(None, dtype=pl.Utf8).alias("vileon_validity"),
            pl.lit(False).alias("vileon_status_text_conflict"))
        docs_df = pl.concat([matched.select(DOC_COLUMNS), only.select(DOC_COLUMNS)], how="vertical_relaxed")
        vbpl_to_doc = dict(zip(cw["id"].to_list(), cw["doc_id"].to_list(), strict=True))
        vbpl_to_doc.update({i: f"vbpl:{i}" for i in only["vbpl_id"].to_list()})
        rel_table = _relationship_table(rel, cw, vevents)
        docs_by_id = {r["doc_id"]: r for r in docs_df.select(
            "doc_id", "doc_type", "number_key", "vbpl_key", "vileon_effective_date", "vbpl_effective_date",
            "vbpl_end_date", "vbpl_status").iter_rows(named=True)}
        vpairs = set(zip(vevents["acting_doc_id"].to_list(), vevents["affected_doc_id"].to_list(), strict=True))
        rule_stats = {"dropped_lower_rank": 0, "downgraded_to_amended": 0}
        bev = _vbpl_events(rel, rel_table, vbpl_to_doc, docs_by_id, vpairs, vbpl_as_of, rule_stats)
        stats["vbpl_event_rules"] = rule_stats
        events_df = pl.concat([vevents, pl.DataFrame(bev, schema={c: pl.Utf8 for c in EVENT_COLUMNS})]) if bev \
            else vevents
        stats["vbpl_events"] = len(bev)
        log(f"vbpl events accepted: {len(bev):,} from {sum(r['accepted'] for r in rel_table)} relationship types")
    else:
        docs_df = vdocs.with_columns(pl.col("doc_id").alias("vileon_id"), pl.lit("vileon").alias("source"),
                                     *[pl.lit(None, dtype=pl.Utf8).alias(c) for c in
                                       ("vbpl_id", "vbpl_key", "issuer", "scope", "vbpl_issue_date",
                                        "vbpl_effective_date", "vbpl_end_date", "vbpl_status")]).select(DOC_COLUMNS)
        events_df = vevents
    drift = S.drift(frames, schemas)
    drift["blocking"] += S.accepted_new_relationships(rel_table)
    del frames
    for line in drift["blocking"]:
        log(f"BLOCKING drift (pack gate and pack publish will refuse this pack): {line}")
    for line in drift["warnings"]:
        log(f"drift: {line}")
    meta_stats: dict[str, Any] | None = None
    if metadata is not None:
        docs_df, events_df, meta_stats = _apply_metadata(docs_df, events_df, Path(metadata), metadata_as_of, log)
        stats["metadata"] = meta_stats
    arts = vt["articles"]
    # Article headings are text from the documents' bodies and nothing reads them (the index loads no headings): the
    # column stays, always empty, so a pack holds metadata only and can be distributed (NOTICE.md).
    articles_df = arts.select(pl.col("article_id").cast(pl.Utf8), pl.col("doc_id").cast(pl.Utf8),
                              pl.col("article_no").cast(pl.Utf8),
                              (pl.col("segment") if "segment" in arts.columns else pl.lit("main")).cast(pl.Utf8).alias("segment"),
                              pl.lit(None).cast(pl.Utf8).alias("heading"),
                              (pl.col("position") if "position" in arts.columns else pl.int_range(pl.len())).cast(pl.Int64).alias("position"))
    rev = (vbpl_revision or "unknown")[:7]
    meta_digest = sha256_file(Path(metadata)) if metadata is not None else None
    name_digest = _metadata_digest(meta_digest, _meta_date(metadata_as_of), metadata_name) if meta_digest else None
    name = name or ((f"vileon-{vileon_version}+vbpl-{rev}" if vbpl_dir is not None else f"vileon-{vileon_version}")
                    + (f"+meta-{name_digest[:7]}" if name_digest else ""))
    out = Path(out_dir or packs_dir()) / name
    out.mkdir(parents=True, exist_ok=True)
    docs_df.write_parquet(out / "documents.parquet")
    events_df.select(EVENT_COLUMNS).write_parquet(out / "events.parquet")
    articles_df.write_parquet(out / "articles.parquet")
    sources: list[dict[str, Any]] = [{"name": "vileon", "dataset": "tmquan/ViLeOn", "version": vileon_version, "as_of": vileon_as_of,
                "licence": "CC BY 4.0 (documents: metadata of tmquan/thuvienphapluat-vn-vbpl, source thuvienphapluat.vn)",
                "attribution": "ViLeOn (Khac-Hoai Nam Bui, Quan Tran Minh), https://github.com/tmquan/ViLeOn",
                "inputs": {f"{n}.parquet": sha256_file(vileon_dir / f"{n}.parquet") for n in ("documents", "changes", "articles")}}]
    if vileon_commit:
        sources[0]["commit"] = vileon_commit
    if "sources" in vt:
        sources[0]["upstream"] = [{k: _str(v) for k, v in r.items() if k in ("dataset", "revision", "licence")}
                                  for r in vt["sources"].iter_rows(named=True)]
    if vbpl_dir is not None:
        sources.append({"name": "vbpl", "dataset": vbpl_dataset, "revision": vbpl_revision, "as_of": vbpl_as_of,
                        "licence": "CC BY 4.0", "attribution": "vbpl.vn, Cơ sở dữ liệu quốc gia về pháp luật (Bộ Tư pháp), "
                        f"via Hugging Face {vbpl_dataset}",
                        "inputs": {n: sha256_file(Path(vbpl_dir) / n) for n in ("metadata.parquet", "relationships.parquet")
                                   if (Path(vbpl_dir) / n).is_file()}})
    if meta_stats is not None:
        assert metadata is not None and meta_digest is not None  # meta_stats is only computed from a metadata file
        sources.append(_metadata_source(Path(metadata), metadata_name, meta_stats, meta_digest))
    fused = "vileon" + ("+vbpl" if vbpl_dir is not None else "") + ("+metadata" if meta_stats is not None else "")
    snapshots = {"vileon": vileon_as_of, **({"vbpl": vbpl_as_of} if vbpl_dir is not None else {}),
                 **({"metadata": meta_stats["as_of"]} if meta_stats is not None else {})}
    from vn_legal_validity import freshness

    fresh = freshness.compute(docs_df, events_df, snapshots, metadata_documents=(
        int(docs_df["meta_id"].is_not_null().sum()) if "meta_id" in docs_df.columns else None))
    manifest: dict[str, Any] = {
        "name": name, "format_version": FORMAT_VERSION_METADATA if meta_stats is not None else FORMAT_VERSION,
        "builder_version": __version__,
        "built_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "profiles": ["vileon", fused] if fused != "vileon" else ["vileon"],
        "default_profile": fused,
        "snapshots": snapshots, "freshness": fresh,
        "evidence_included": bool(evidence), "sources": sources,
        "files": {f: sha256_file(out / f) for f in FILES}, "stats": stats,
        "relationship_kinds": rel_table, "drift": drift,
        "notice": "Metadata for validity checks. Not legal advice. See NOTICE.md of vn-legal-validity.",
    }
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    _add_counts(out, manifest, count_on, log)
    return out


def _add_counts(out: Path, manifest: dict[str, Any], count_on: str | None, log: Callable[[str], None]) -> None:
    """Per-state counts on ``count_on`` for each profile, and conflict examples (numbers and sources only)."""
    from collections import Counter

    from vn_legal_validity.dates import as_date
    from vn_legal_validity.index import ValidityIndex

    on = as_date(count_on)
    counts: dict[str, Any] = {"on": on}
    for profile in manifest["profiles"]:
        idx = ValidityIndex.load(out, profile=profile)
        states = {d: idx.doc_state(d, on) for d in idx.docs}
        counts[profile] = dict(Counter(states.values()).most_common())
        if profile != "vileon":
            vids = [d for d, doc in idx.docs.items() if doc.v]
            counts[f"{profile} (ViLeOn documents)"] = dict(Counter(states[d] for d in vids).most_common())
            ex = []
            for d in sorted(d for d, s in states.items() if s == "conflict")[:20]:
                doc = idx.docs[d]
                m = idx._meta.get(d)
                ex.append({"doc_id": d, "number": doc.number, "doc_type": doc.doc_type,
                           "vileon_validity": doc.validity if doc.v else None, "vileon_end": idx._v_end(doc),
                           "vbpl_status": doc.b_status, "vbpl_end": doc.b_end,
                           **({"metadata_status": m.status, "metadata_end": m.end} if m else {})})
            manifest["conflict_examples"] = ex
        log(f"{profile}: {counts[profile]}")
        del idx, states
        gc.collect()        # an index holds cycles: free it before the next profile loads (one index at a time)
    manifest["state_counts"] = counts
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")


def read_release(vileon_dir: Path) -> dict[str, str]:
    """``release.json`` beside a ViLeOn KG build (an artifact of a ViLeOn release, docs/updates.md): its version,
    as-of date and commit, for the pack's manifest. Empty when there is none."""
    f = Path(vileon_dir) / "release.json"
    if not f.is_file():
        return {}
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise PackError(f"{f}: not valid JSON ({e})") from None
    return {k: str(data[k]) for k in ("version", "as_of", "commit") if data.get(k)}


# ----------------------------------------------------------------------------------------------- overlay
OVERLAY_STAGING = ".overlay-staging"     # built here, then renamed into place: a pack appears whole or not at all
STALE_STAGING_SECONDS = 3600            # a build takes seconds: an older staging directory is a killed run's leftover


def _clean_staging(root: Path) -> None:
    """Remove what runs killed before their cleanup left behind (an out-of-memory kill skips ``finally``)."""
    import time

    for d in root.glob(f"{OVERLAY_STAGING}-*"):
        try:
            if d.is_dir() and not d.is_symlink() and time.time() - d.stat().st_mtime > STALE_STAGING_SECONDS:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            continue


def holds_metadata(manifest: Mapping[str, Any]) -> bool:
    """Whether a pack carries an adopter's metadata (a ``metadata`` source, format 2)."""
    return any(s.get("name") == "metadata" for s in manifest.get("sources") or [])


@dataclass(frozen=True)
class Overlay:
    """What :func:`build_overlay` made: the pack, the base pack it lies over, whether an identical pack existed
    already (it is kept as it is), and how the metadata joined (``rows_used``, ``matched``, ...)."""

    path: Path
    base: Path
    base_name: str
    reused: bool
    stats: dict[str, Any]


def _overlay_base(base: str | os.PathLike, log: Callable[[str], None]) -> Path:
    """The pack to lay metadata over: ``base``, or, when ``base`` already holds metadata (an earlier overlay, such as
    ``current``), the pack that overlay lies over, found beside it or among the local packs."""
    first = find_pack(base)
    m = read_manifest(first)
    if not holds_metadata(m):
        return first
    label = m.get("name") or str(base)
    rec = (m.get("base") or {}).get("name")
    if not rec:
        raise PackError(f"{label} already holds adopter metadata and records no base pack (`pack build --metadata` "
                        "made it): lay your data over the pack built without --metadata")
    beside = first.resolve().parent / rec
    if (beside / "manifest.json").is_file():
        found = beside
    else:
        try:
            found = find_pack(rec)
        except PackError:
            raise PackError(f"{label} already holds adopter metadata; it lies over {rec}, which is neither beside it "
                            f"nor among the local packs: pull or rebuild {rec}, or name a base pack") from None
    if holds_metadata(read_manifest(found)):
        raise PackError(f"{rec}: the base pack {label} records holds adopter metadata itself")
    log(f"{label} already holds adopter metadata: laying the new data over its base pack, {rec}")
    return found


def _overlay_digest(base_manifest_sha256: str, metadata_sha256: str, metadata_as_of: str | None,
                    metadata_name: str | None, builder_version: str) -> str:
    """What names an overlay: the base pack (its manifest lists every file's checksum), the metadata file, the
    options that change the pack and the version that builds it (a newer version may join rows differently, so after
    an upgrade the same export builds a new pack instead of reusing one an older version made)."""
    payload = {"base": base_manifest_sha256, "metadata": metadata_sha256, "metadata_as_of": metadata_as_of,
               "metadata_name": metadata_name, "builder": builder_version}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _same_overlay(pack_dir: Path, digest: str) -> bool:
    try:
        m = read_manifest(pack_dir, check_format=False)
    except PackError:
        return False
    return m.get("overlay_digest") == digest and not verify(pack_dir)


def build_overlay(base: str | os.PathLike, metadata: str | os.PathLike, *, metadata_as_of: str | None = None,
                  metadata_name: str | None = None, name: str | None = None, out_dir: str | os.PathLike | None = None,
                  count_on: str | None = None, log: Callable[[str], None] = lambda s: None) -> Overlay:
    """An adopter's metadata (docs/metadata-source.md) laid over a built pack, without ViLeOn's or vbpl.vn's sources:
    the tables and manifest are those ``pack build --metadata`` gives from the sources ``base`` was built from, plus
    the base's name and manifest checksum. A ``base`` that already holds metadata (``current``, an earlier overlay)
    stands for the pack it lies over: each export replaces the previous one, it never stacks on it.

    The pack is named ``<base>+meta-<digest>`` (the digest covers the base, the file, the options and this
    version) and written beside the base unless ``out_dir`` says otherwise; it is built aside and renamed into
    place, and the same inputs find the pack they made before and keep it (``reused``). A bad row fails the whole
    file (PackError with the row numbers), so a broken export never becomes a pack."""
    from vn_legal_validity import __version__, freshness
    from vn_legal_validity.dates import DateError

    metadata = Path(metadata)
    if not metadata.is_file():
        raise PackError(f"{metadata}: metadata file not found")
    try:
        as_of = _meta_date(metadata_as_of)
    except DateError as e:
        raise PackError(f"--metadata-as-of: {e}") from None
    base_dir = _overlay_base(base, log)
    if problems := verify(base_dir):
        raise PackError(f"{base_dir.name}: " + "; ".join(problems))
    base_m = read_manifest(base_dir)
    base_sha = sha256_file(base_dir / "manifest.json")
    file_sha = sha256_file(metadata)
    digest = _overlay_digest(base_sha, file_sha, as_of, metadata_name, __version__)
    name = name or f"{base_m['name']}+meta-{digest[:7]}"
    root = Path(out_dir) if out_dir is not None else base_dir.resolve().parent
    target = root / name
    if target.exists() or target.is_symlink():
        if _same_overlay(target, digest):
            log(f"{name}: already built from this base and this file: kept as it is")
            stats = read_manifest(target).get("stats", {}).get("metadata") or {}
            return Overlay(target, base_dir.resolve(), base_m["name"], True, stats)
        raise PackError(f"{target} exists and is not this overlay: remove it, or pass --name")
    root.mkdir(parents=True, exist_ok=True)
    _clean_staging(root)
    staging = root / f"{OVERLAY_STAGING}-{os.getpid()}-{secrets.token_hex(4)}"
    out = staging / name
    out.mkdir(parents=True)
    try:
        docs = read_table(base_dir, "documents")
        if missing := [c for c in DOC_COLUMNS if c not in docs.columns]:
            raise PackError(f"{base_m['name']}: its documents table lacks {', '.join(missing)}: rebuild it with "
                            "this version")
        events = read_table(base_dir, "events").select(EVENT_COLUMNS)
        docs, events, meta_stats = _apply_metadata(docs.select(DOC_COLUMNS), events, metadata, metadata_as_of, log)
        docs.write_parquet(out / "documents.parquet")
        events.select(EVENT_COLUMNS).write_parquet(out / "events.parquet")
        shutil.copyfile(base_dir / "articles.parquet", out / "articles.parquet")
        snapshots = {**(base_m.get("snapshots") or {}), "metadata": meta_stats["as_of"]}
        fused = f"{base_m.get('default_profile') or 'vileon'}+metadata"
        manifest: dict[str, Any] = {
            "name": name, "format_version": FORMAT_VERSION_METADATA, "builder_version": __version__,
            "built_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
            "profiles": ["vileon", fused], "default_profile": fused, "snapshots": snapshots,
            "freshness": freshness.compute(docs, events, snapshots,
                                           metadata_documents=int(docs["meta_id"].is_not_null().sum())),
            "evidence_included": bool(base_m.get("evidence_included")),
            "sources": [*(base_m.get("sources") or []), _metadata_source(metadata, metadata_name, meta_stats, file_sha)],
            "files": {f: sha256_file(out / f) for f in FILES},
            "stats": {**(base_m.get("stats") or {}), "metadata": meta_stats},
            "relationship_kinds": base_m.get("relationship_kinds") or [], "drift": base_m.get("drift"),
            "notice": base_m.get("notice"),
            "base": {"name": base_m["name"], "manifest_sha256": base_sha}, "overlay_digest": digest,
        }
        (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
        _add_counts(out, manifest, count_on, log)
        try:
            os.replace(out, target)
        except OSError:
            if not _same_overlay(target, digest):       # another run made it meanwhile: it must be this overlay
                raise PackError(f"{target} appeared while building and is not this overlay") from None
            return Overlay(target, base_dir.resolve(), base_m["name"], True, meta_stats)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return Overlay(target, base_dir.resolve(), base_m["name"], False, meta_stats)


def overlay_pack(base: str | os.PathLike, metadata: str | os.PathLike, **options: Any) -> Path:
    """:func:`build_overlay`, returning the pack's directory."""
    return build_overlay(base, metadata, **options).path


# ----------------------------------------------------------------------------------------------- activation
CURRENT = "current"     # the link to the pack in use, beside the packs: `serve --pack current --watch` follows it


def current_link(directory: str | os.PathLike | None = None) -> Path:
    """``directory``/current (default: the packs directory); PackError when something there is not a link."""
    link = Path(directory if directory is not None else packs_dir()) / CURRENT
    if link.exists() and not link.is_symlink():
        raise PackError(f"{link} is not a link: move it away, so that `current` can point at a pack")
    return link


def active_pack(directory: str | os.PathLike | None = None) -> Path | None:
    """The pack ``current`` points to in ``directory`` (default: the packs directory), resolved; None when there is
    no such link or it points at no pack."""
    link = Path(directory if directory is not None else packs_dir()) / CURRENT
    if not link.is_symlink():
        return None
    target = link.resolve()
    return target if (target / "manifest.json").is_file() else None


def activate(pack: str | os.PathLike, *, directory: str | os.PathLike | None = None) -> dict[str, Any]:
    """Point ``current`` at ``pack`` after verifying its checksums: a new link renamed over the old one, so a reader
    sees the old pack or the new one, never neither. The link holds the pack's name only (relative), so it resolves
    wherever the directory is mounted; it lives in the pack's own directory. Returns the link, the active pack and
    the previous one (None at the first activation). Rolling back is activating the previous pack."""
    pack_dir = find_pack(pack).resolve()
    if problems := verify(pack_dir):
        raise PackError(f"{pack_dir.name}: " + "; ".join(problems))
    read_manifest(pack_dir)                     # a format this build cannot read is refused here
    where = Path(directory).resolve() if directory is not None else pack_dir.parent
    if pack_dir.parent != where:
        raise PackError(f"{pack_dir.name} is not in {where}: `current` points at a pack in its own directory")
    link = current_link(where)
    previous = active_pack(where)
    tmp = where / f".{CURRENT}-{os.getpid()}-{secrets.token_hex(4)}"
    os.symlink(pack_dir.name, tmp)
    try:
        os.replace(tmp, link)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
    return {"current": str(link), "active": pack_dir.name, "previous": previous.name if previous else None}


def prune_overlays(directory: str | os.PathLike, base_name: str, keep: int,
                   protect: Iterable[str | None] = ()) -> list[str]:
    """Delete the overlays of ``base_name`` in ``directory`` beyond the ``keep`` newest (by build time). Never one
    named in ``protect`` (the active and the previous pack), never a pack without a recorded base, never a link.
    Returns the names deleted."""
    if keep < 1:
        raise ValueError("keep at least one overlay")
    spared = {p for p in protect if p}
    found = []
    for d in Path(directory).iterdir():
        if d.is_symlink() or not d.is_dir() or d.name.startswith("."):
            continue
        try:
            m = read_manifest(d, check_format=False)
        except PackError:
            continue
        if (m.get("base") or {}).get("name") == base_name and m.get("name") == d.name:
            found.append((m.get("built_at") or "", d.name, d))
    removed = []
    for i, (_, name, d) in enumerate(sorted(found, reverse=True)):
        if i >= keep and name not in spared:
            shutil.rmtree(d)
            removed.append(name)
    return removed


# ----------------------------------------------------------------------------------------------- diff
def _id_rows(pack_dir: Path) -> pl.DataFrame:
    cols = ["doc_id", "number_key", "vbpl_key", "vileon_issue_date", "vbpl_issue_date", "meta_issue_date", "issuer"]
    df = read_table(pack_dir, "documents", cols)
    df = df.with_columns([pl.lit(None, dtype=pl.Utf8).alias(c) for c in cols if c not in df.columns])
    return df.select(pl.col("doc_id"), pl.coalesce("number_key", "vbpl_key").alias("key"),
                     pl.coalesce("vileon_issue_date", "vbpl_issue_date", "meta_issue_date").alias("issued"),
                     pl.col("issuer").fill_null("").str.strip_chars().str.to_lowercase().alias("issuer"))


def id_map(old: str | Path, new: str | Path) -> dict[str, Any]:
    """Which document of ``new`` each document of ``old`` became (E3), for a downstream index that stores pack ids
    (the Milvus adapter's ``vv_doc_id``, caches). ``map``: old id -> (new id, method); ``added``: new ids no old
    document became; ``removed``: old ids with no counterpart. Methods, in order: ``same_id``;
    ``number+date+issuer`` (number key, issue date and issuer all equal, one to one); ``unique_number`` (a number key
    unique among the unmatched documents of both packs, issue years agreeing or a date missing). Never fuzzy."""
    o, n = _id_rows(find_pack(old)), _id_rows(find_pack(new))
    mapping: dict[str, tuple[str, str]] = {}
    same = o.select("doc_id").join(n.select("doc_id"), on="doc_id")
    for d in same["doc_id"].to_list():
        mapping[d] = (d, "same_id")
    ro = o.join(same, on="doc_id", how="anti").filter(pl.col("key").is_not_null())
    rn = n.join(same, on="doc_id", how="anti").filter(pl.col("key").is_not_null())
    j = ro.filter(pl.col("issued").is_not_null()).join(rn.filter(pl.col("issued").is_not_null()),
                                                       on=["key", "issued", "issuer"], suffix="_new")
    one_o = j.group_by("doc_id").agg(pl.len().alias("c")).filter(pl.col("c") == 1).select("doc_id")
    one_n = j.group_by("doc_id_new").agg(pl.len().alias("c")).filter(pl.col("c") == 1).select("doc_id_new")
    for a, b in j.join(one_o, on="doc_id").join(one_n, on="doc_id_new").select("doc_id", "doc_id_new").iter_rows():
        mapping[a] = (b, "number+date+issuer")
    taken = pl.DataFrame({"doc_id": [b for b, _ in mapping.values()]}, schema={"doc_id": pl.Utf8})
    ro2 = ro.filter(~pl.col("doc_id").is_in(list(mapping)))
    rn2 = rn.join(taken, on="doc_id", how="anti")
    uo = ro2.group_by("key").agg(pl.len().alias("c")).filter(pl.col("c") == 1).select("key")
    un = rn2.group_by("key").agg(pl.len().alias("c")).filter(pl.col("c") == 1).select("key")
    pairs = ro2.join(uo, on="key").join(rn2.join(un, on="key"), on="key", suffix="_new")
    same_year = (pl.col("issued").is_null() | pl.col("issued_new").is_null()
                 | (pl.col("issued").str.slice(0, 4) == pl.col("issued_new").str.slice(0, 4)))
    for a, b in pairs.filter(same_year).select("doc_id", "doc_id_new").iter_rows():
        mapping[a] = (b, "unique_number")
    became = {b for b, _ in mapping.values()}
    return {"map": mapping, "added": sorted(set(n["doc_id"].to_list()) - became),
            "removed": sorted(set(o["doc_id"].to_list()) - set(mapping))}


def _write_csv(path: Path, header: list[str], rows: list[list[Any]]) -> None:
    import csv

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def _metadata_ids(pack_dir: Path) -> set[str] | None:
    """The documents a pack's adopter metadata speaks about; None when the pack holds no metadata."""
    if "meta_status" not in pl.read_parquet_schema(Path(pack_dir) / "documents.parquet"):
        return None
    df = read_table(pack_dir, "documents", ["doc_id", "meta_status"])
    return set(df.filter(pl.col("meta_status").is_not_null())["doc_id"].to_list())


def diff_packs(old: str | Path, new: str | Path, *, on: str | None = None, examples: int = 50,
               id_map_path: Path | None = None, changed_ids_path: Path | None = None) -> dict[str, Any]:
    """What a rebuilt pack changes, to review before rollout: documents and events added or removed, state flips on
    ``on`` (each pack's default profile, compared through :func:`id_map`, so a document whose id changed is still
    compared) and the conflict count. Numbers and states only, never document text. The two indexes are loaded one
    after the other, so the diff holds one pack in memory at a time.

    ``id_map_path`` writes ``old_id,new_id,method`` for every document; ``changed_ids_path`` writes
    ``new_id,old_id,change,old_state,new_state`` for the documents a downstream index must refresh (state_changed,
    remapped, added, removed)."""
    from collections import Counter

    from vn_legal_validity.dates import as_date
    from vn_legal_validity.index import ValidityIndex

    on = as_date(on)
    old_dir, new_dir = find_pack(old), find_pack(new)

    def numbers(p: Path) -> dict[str, str | None]:
        df = read_table(p, "documents", ["doc_id", "number"])
        return dict(zip(df["doc_id"].to_list(), df["number"].to_list(), strict=True))

    def events(p: Path) -> set[tuple]:
        return set(read_table(p, "events", ["source", "kind", "acting_doc_id", "affected_doc_id",
                                            "effective_date"]).iter_rows())

    def states(p: Path) -> tuple[str, str, dict[str, str]]:
        idx = ValidityIndex.load(p)
        out = idx.name, idx.profile, {d: idx.doc_state(d, on) for d in idx.docs}
        del idx
        gc.collect()        # one index in memory at a time
        return out

    n_old, n_new = numbers(old_dir), numbers(new_dir)
    e_old, e_new = events(old_dir), events(new_dir)
    name_old, prof_old, s_old = states(old_dir)
    name_new, prof_new, s_new = states(new_dir)
    ids = id_map(old_dir, new_dir)
    pairs = sorted((o, nid) for o, (nid, _) in ids["map"].items())
    changed = [(o, nid) for o, nid in pairs if s_old[o] != s_new[nid]]
    flips = Counter(f"{s_old[o]}→{s_new[nid]}" for o, nid in changed)
    added, removed = ids["added"], ids["removed"]
    methods = Counter(m for _, m in ids["map"].values())

    def by_kind(evs: set[tuple]) -> dict[str, int]:
        return dict(Counter(f"{e[0]}:{e[1]}" for e in evs).most_common())

    meta_old = _metadata_ids(old_dir)
    conflicts_old = sum(1 for s in s_old.values() if s == "conflict")
    conflicts_new = sum(1 for s in s_new.values() if s == "conflict")
    result: dict[str, Any] = {
        "on": on,
        "old": {"name": name_old, "profile": prof_old, "documents": len(n_old), "events": len(e_old)},
        "new": {"name": name_new, "profile": prof_new, "documents": len(n_new), "events": len(e_new)},
        "documents": {"added": len(added), "removed": len(removed),
                      "added_examples": [n_new[d] or d for d in added[:examples]],
                      "removed_examples": [n_old[d] or d for d in removed[:examples]]},
        "events": {"added": len(e_new - e_old), "removed": len(e_old - e_new), "added_by_kind": by_kind(e_new - e_old),
                   "removed_by_kind": by_kind(e_old - e_new)},
        "states": {"compared": len(pairs), "changed": len(changed),
                   "flips": dict(flips.most_common()),
                   "examples": [{"doc_id": nid, "number": n_new.get(nid) or n_old.get(o), "from": s_old[o],
                                 "to": s_new[nid]} for o, nid in changed[:examples]]},
        "conflicts": {"old": conflicts_old, "new": conflicts_new, "delta": conflicts_new - conflicts_old},
        "ids": {"same_id": methods.get("same_id", 0), "remapped": len(pairs) - methods.get("same_id", 0),
                "by_method": dict(methods.most_common()), "added": len(added), "removed": len(removed)},
    }
    if meta_old is not None:        # the old pack holds an adopter's metadata: how much of it changes state
        result["states"]["metadata_documents"] = len(meta_old)
        result["states"]["metadata_changed"] = sum(1 for o, _ in changed if o in meta_old)
    files: dict[str, str] = {}
    if id_map_path is not None:
        rows = [[o, nid, m] for o, (nid, m) in sorted(ids["map"].items())]
        rows += [[o, "", "removed"] for o in removed] + [["", nid, "added"] for nid in added]
        _write_csv(Path(id_map_path), ["old_id", "new_id", "method"], rows)
        files["id_map"] = str(id_map_path)
    if changed_ids_path is not None:
        rows = []
        for o, nid in pairs:
            if s_old[o] != s_new[nid]:
                rows.append([nid, o, "state_changed", s_old[o], s_new[nid]])
            elif o != nid:
                rows.append([nid, o, "remapped", s_old[o], s_new[nid]])
        rows += [[nid, "", "added", "", s_new[nid]] for nid in added]
        rows += [["", o, "removed", s_old[o], ""] for o in removed]
        _write_csv(Path(changed_ids_path), ["new_id", "old_id", "change", "old_state", "new_state"], rows)
        files["changed_ids"] = str(changed_ids_path)
        result["ids"]["to_refresh"] = len(rows)
    if files:
        result["files"] = files
    return result


# ----------------------------------------------------------------------------------------------- gate
MAX_FLIP_SHARE = 0.05       # a rebuild from unchanged inputs flips 0; an upstream update of weeks flips well under 1%
MAX_REMOVED_SHARE = 0.01    # sources rarely withdraw documents: more than 1% means an export or a crosswalk broke
MIN_NEW_CONFLICTS = 50      # new conflicts allowed: max(50, 10% of the old pack's conflicts)

# Auto-promotion (latest -> stable without a person) is stricter than the gate. The real change rate: about 20 of
# ~170,000 documents end a day (~0.01%), so 0.5% is several weeks of normal change: a daily or weekly refresh passes,
# a catch-up after months of upstream lag (vbpl.vn's mirror: ~1,700 unseen endings, ~1%) waits for a person.
AUTO_MAX_FLIP_SHARE = 0.005
AUTO_MAX_NEW_CONFLICTS = 20     # a rebuild adds none; a few weeks of upstream change adds a handful
AUTO_MAX_REMOVED_SHARE = 0.0    # sources rarely withdraw documents: any removal is worth a look


def _known_answers(idx: Any, on: str) -> list[tuple[str, bool, str]]:
    """Facts every pack that holds these documents must give (public law: the Labour Code replacement of 2021)."""
    out = []
    old = idx.resolve("Bộ luật Lao động 10/2012/QH13")
    new = idx.resolve("45/2019/QH14")
    if old.doc_id is None or new.doc_id is None:
        return [("known answers", True, "skipped: the Labour Codes are not in this pack")]
    v = idx.state(old.doc_id, "2026-12-09")
    cur = [idx.docs[s].number for s in idx.current_successors(old.doc_id, "2026-12-09")]
    out.append(("10/2012/QH13 ended 2021-01-01, replaced by 45/2019/QH14",
                v.state == "ended" and v.end == "2021-01-01" and "45/2019/QH14" in cur, f"{v.state}, end {v.end}, now {cur}"))
    a, b = idx.state(new.doc_id, "2026-12-09").state, idx.state(new.doc_id, "2019-01-01").state
    out.append(("45/2019/QH14 in force on 2026-12-09, not issued on 2019-01-01",
                a == "in_force" and b == "not_issued", f"{a}; {b}"))
    return out


def _pct(share: float) -> str:
    """A limit as the percentage it was set to, not rounded away: 0.005 -> "0.5%", 0.1 -> "10%", 0 -> "0%"."""
    return f"{share * 100:g}%"


def gate_packs(old: str | Path, new: str | Path, *, on: str | None = None, max_flip_share: float = MAX_FLIP_SHARE,
               max_new_conflicts: int | None = None, max_removed_share: float = MAX_REMOVED_SHARE,
               max_metadata_flip_share: float | None = None) -> dict[str, Any]:
    """Whether ``new`` may replace ``old`` (E4): its format and checksums, no blocking drift, every profile loads,
    the known answers hold, and the change against ``old`` stays within bounds (state flips, new conflicts, removed
    documents, and with ``max_metadata_flip_share`` the share of the documents ``old``'s adopter metadata covers
    that change state). A failed check needs a person: review ``pack diff`` and the drift, then publish by hand or
    fix the inputs. Older data than ``old`` is a warning, not a failure."""
    from vn_legal_validity.dates import as_date
    from vn_legal_validity.index import ValidityIndex

    on = as_date(on)
    new_dir = find_pack(new)
    checks: list[dict[str, Any]] = []
    warnings: list[str] = []

    def add(name: str, passed: bool, detail: str) -> None:
        checks.append({"check": name, "passed": bool(passed), "detail": detail})

    m_new = read_manifest(new_dir, check_format=False)
    fmt = format_problem(m_new)
    add("format", fmt is None, fmt or f"format_version {m_new.get('format_version')}")
    problems = verify(new_dir)
    add("checksums", not problems, "; ".join(problems) or "every file matches the manifest")
    drift = m_new.get("drift")
    if drift is None:
        add("drift", False, "built before input contracts: rebuild it with this version")
    else:
        add("drift", not drift["blocking"], "; ".join(drift["blocking"][:3]) or
            f"no blocking drift ({len(drift['warnings'])} warning(s))")
    if fmt is None and not problems:
        for profile in m_new.get("profiles", []):
            try:
                idx = ValidityIndex.load(new_dir, profile=profile)
            except Exception as e:  # a gate reports, it does not crash
                add(f"loads ({profile})", False, f"{type(e).__name__}: {e}")
                continue
            add(f"loads ({profile})", True, f"{len(idx.docs):,} documents")
            if profile == m_new.get("default_profile"):
                for name, ok, detail in _known_answers(idx, on):
                    add(name, ok, detail)
            del idx
            gc.collect()
        d = diff_packs(old, new_dir, on=on, examples=10)
        compared = d["states"]["compared"] or 1
        share = d["states"]["changed"] / compared
        add("state flips", share <= max_flip_share,
            f"{d['states']['changed']:,} of {d['states']['compared']:,} documents ({share:.2%}; at most "
            f"{_pct(max_flip_share)})")
        limit = max_new_conflicts if max_new_conflicts is not None else max(MIN_NEW_CONFLICTS,
                                                                              d["conflicts"]["old"] // 10)
        add("new conflicts", d["conflicts"]["delta"] <= limit,
            f"{d['conflicts']['old']:,} → {d['conflicts']['new']:,} ({d['conflicts']['delta']:+,}; at most +{limit:,})")
        removed_share = d["documents"]["removed"] / (d["old"]["documents"] or 1)
        add("removed documents", removed_share <= max_removed_share,
            f"{d['documents']['removed']:,} of {d['old']['documents']:,} ({removed_share:.2%}; at most "
            f"{_pct(max_removed_share)})")
        if max_metadata_flip_share is not None and "metadata_documents" in d["states"]:
            n_meta, k_meta = d["states"]["metadata_documents"], d["states"]["metadata_changed"]
            meta_share = k_meta / (n_meta or 1)
            add(METADATA_FLIP_CHECK, meta_share <= max_metadata_flip_share,
                f"{k_meta:,} of the {n_meta:,} documents your data covers ({meta_share:.1%}; at most "
                f"{_pct(max_metadata_flip_share)})")
        snaps_old = read_manifest(find_pack(old), check_format=False).get("snapshots", {})
        for src, day in m_new.get("snapshots", {}).items():
            if snaps_old.get(src) and day < snaps_old[src]:
                warnings.append(f"{src} data as of {day} is older than the current pack's {snaps_old[src]}")
        summary = {k: d[k] for k in ("old", "new", "documents", "events", "conflicts", "ids")}
        summary["states"] = {k: d["states"][k] for k in ("compared", "changed", "flips", "metadata_documents",
                                                         "metadata_changed") if k in d["states"]}
    else:
        summary = None
    drift_counts = ({"blocking": len(drift["blocking"]), "warnings": len(drift["warnings"])}
                    if isinstance(drift, dict) else None)
    return {"passed": all(c["passed"] for c in checks), "on": on, "new": m_new.get("name"), "checks": checks,
            "warnings": warnings, "drift": drift_counts, "diff": summary}


# `pack overlay --activate`: an adopter's refresh becomes `current` by itself only when it looks routine. The
# thresholds are auto-promotion's, plus the share of the documents the adopter's data covers that change state: a
# broken export (every row "ended", a shifted column) changes most of them, a day's crawl very few.
METADATA_FLIP_CHECK = "your data's documents"
ACTIVATE_MAX_METADATA_FLIP_SHARE = 0.10
CHANGE_CHECKS = ("state flips", "new conflicts", "removed documents", METADATA_FLIP_CHECK)


def activation_gate(old: str | Path, new: str | Path, *, enforce_change: bool, on: str | None = None,
                    max_flip_share: float = AUTO_MAX_FLIP_SHARE, max_new_conflicts: int = AUTO_MAX_NEW_CONFLICTS,
                    max_removed_share: float = AUTO_MAX_REMOVED_SHARE,
                    max_metadata_flip_share: float = ACTIVATE_MAX_METADATA_FLIP_SHARE) -> dict[str, Any]:
    """Whether an overlay may become ``current`` (``pack overlay --activate``): :func:`gate_packs` against the pack in
    use with a routine refresh's thresholds. ``enforce_change`` False (the first activation: none of the adopter's
    data is live yet, so its whole effect shows as change) keeps the change checks as information and requires the
    integrity checks only: format, checksums, drift, every profile loads, the known answers hold."""
    report = gate_packs(old, new, on=on, max_flip_share=max_flip_share, max_new_conflicts=max_new_conflicts,
                        max_removed_share=max_removed_share, max_metadata_flip_share=max_metadata_flip_share)
    if not enforce_change:
        for c in report["checks"]:
            if c["check"] in CHANGE_CHECKS:
                c["enforced"] = False
        report["passed"] = all(c["passed"] for c in report["checks"] if c.get("enforced", True))
    report["change_enforced"] = enforce_change
    return report


def auto_promotion_problems(gate: Any, *, name: str, max_flip_share: float = AUTO_MAX_FLIP_SHARE,
                            max_new_conflicts: int = AUTO_MAX_NEW_CONFLICTS,
                            max_removed_share: float = AUTO_MAX_REMOVED_SHARE,
                            allow_drift_warnings: bool = False) -> list[str]:
    """Why a person must promote ``name`` (empty: it may be promoted to stable automatically). The gate must have
    passed for this pack, with no gate warning and no drift warning (unless allowed), and the change against the
    pack it was gated against must stay within the auto thresholds, stricter than the gate's own."""
    if not isinstance(gate, dict) or "passed" not in gate or "checks" not in gate:
        return ["the file is not a `pack gate --out` report"]
    problems: list[str] = []
    if gate.get("new") != name:
        problems.append(f"the gate report is for {gate.get('new')!r}, not {name!r}")
    if not gate["passed"]:
        failed = [str(c.get("check")) for c in gate["checks"] if not c.get("passed")]
        problems.append(f"the gate failed ({', '.join(failed) or 'see the report'})")
    problems += [f"gate warning: {w}" for w in gate.get("warnings") or []]
    drift = gate.get("drift")
    if not isinstance(drift, dict) or drift.get("warnings") is None:
        problems.append("the gate report does not count drift warnings: rerun `pack gate` with this version")
    elif drift["warnings"] and not allow_drift_warnings:
        problems.append(f"{drift['warnings']} drift warning(s): a person reads them (or --allow-drift-warnings)")
    d = gate.get("diff")
    if not d:
        problems.append("the gate report has no diff (the gate stopped before comparing the packs)")
        return problems
    states = d["states"]
    share = states["changed"] / (states["compared"] or 1)
    if share > max_flip_share:
        problems.append(f"state flips {states['changed']:,} of {states['compared']:,} ({share:.2%}) > "
                        f"{max_flip_share:.2%}")
    if d["conflicts"]["delta"] > max_new_conflicts:
        problems.append(f"new conflicts {d['conflicts']['delta']:+,} > +{max_new_conflicts:,}")
    removed = d["documents"]["removed"]
    removed_share = removed / (d["old"]["documents"] or 1)
    if removed_share > max_removed_share:
        problems.append(f"removed documents {removed:,} ({removed_share:.3%}) > {max_removed_share:.2%}")
    return problems


def gate_text(g: dict[str, Any]) -> str:
    """:func:`gate_packs` for a terminal."""
    lines = [f"gate for {g['new']} on {g['on']}: {'PASSED' if g['passed'] else 'FAILED'}"]
    lines += [f"  {('PASS' if c['passed'] else 'FAIL') if c.get('enforced', True) else 'INFO'}  {c['check']}: "
              f"{c['detail']}" for c in g["checks"]]
    lines += [f"  WARN  {w}" for w in g["warnings"]]
    return "\n".join(lines) + "\n"


def diff_markdown(d: dict[str, Any]) -> str:
    """:func:`diff_packs` as a short Markdown review."""
    o, n = d["old"], d["new"]
    lines = [f"# Pack diff on {d['on']}", "",
             f"- old: `{o['name']}` ({o['profile']}): {o['documents']:,} documents, {o['events']:,} events",
             f"- new: `{n['name']}` ({n['profile']}): {n['documents']:,} documents, {n['events']:,} events",
             f"- documents: +{d['documents']['added']:,} / -{d['documents']['removed']:,}; "
             f"events: +{d['events']['added']:,} / -{d['events']['removed']:,}",
             f"- Conflicts: {d['conflicts']['old']:,} → {d['conflicts']['new']:,} ({d['conflicts']['delta']:+,})",
             f"- Ids: {d['ids']['same_id']:,} kept, {d['ids']['remapped']:,} remapped"
             + (f", {d['ids']['to_refresh']:,} to refresh downstream" if "to_refresh" in d["ids"] else ""),
             *([f"- Your data: {d['states']['metadata_changed']:,} of the {d['states']['metadata_documents']:,} "
                "documents it covers change state"] if "metadata_documents" in d["states"] else []),
             "", f"## State changes ({d['states']['changed']:,} of {d['states']['compared']:,} documents)", "",
             "| Change | Documents |", "|---|---|"]
    lines += [f"| {k.replace('→', ' → ')} | {v:,} |" for k, v in d["states"]["flips"].items()]
    if d["states"]["examples"]:
        lines += ["", "| Number | From | To |", "|---|---|---|"]
        lines += [f"| {x['number'] or x['doc_id']} | {x['from']} | {x['to']} |" for x in d["states"]["examples"]]
    for what in ("added", "removed"):
        if d["events"][f"{what}_by_kind"]:
            lines += ["", f"Events {what}: " + ", ".join(f"{k} {v:,}" for k, v in d["events"][f"{what}_by_kind"].items())]
    return "\n".join(lines) + "\n"
