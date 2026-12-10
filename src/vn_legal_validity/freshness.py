"""How stale a pack's validity data probably is: documents that ended after its data dates (an operations signal).

Per scope, ``unseen ≈ max(0, round(rate × days − known))``:

- scope: ``central`` (scope "Trung ương", or a ViLeOn document without a scope, since ViLeOn holds central documents
  only) and ``local`` (every other document, a vbpl.vn document without a scope included);
- rate: distinct documents ended per day (the affected documents of replaced, repealed and superseded events with an
  effective date) over the latest 12 complete calendar months that end before the month of the OLDER source
  snapshot: a window every source reported in full;
- days: from the scope's data date to the date asked. The data date is the newest snapshot among the sources that
  cover the scope: central documents come from ViLeOn and vbpl.vn (so ViLeOn's, the newer one), local documents
  from vbpl.vn only;
- known: endings the pack already holds with an effective date after the data date and up to the date asked
  (announced before the snapshot): those are not unseen.

Caveats: a past rate is a rough guide (legislation comes in waves, around 1 January and 1 July); central documents
that only vbpl.vn lists are as fresh as vbpl.vn's snapshot, not ViLeOn's; the estimate counts documents, not how
often they are cited (central laws are cited far more than local decisions); an adopter's metadata source is listed
(its date and how many documents it covers) but not used, since it may cover only part of the corpus.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import polars as pl

ENDING_KINDS = ("replaced", "repealed", "superseded")
WINDOW_MONTHS = 12
CENTRAL = "Trung ương"
SCOPE_SOURCES: dict[str, tuple[str, ...]] = {"central": ("vileon", "vbpl"), "local": ("vbpl",)}
METHOD = ("distinct documents ended (replaced, repealed, superseded) per day over the window, by scope; "
          "unseen = rate × days since the scope's data date − endings the pack already knows after it")


def _scope_expr() -> pl.Expr:
    central = (pl.col("scope") == CENTRAL) | (pl.col("scope").is_null() & pl.col("source").str.contains("vileon"))
    return pl.when(central).then(pl.lit("central")).otherwise(pl.lit("local"))


def window(snapshots: dict[str, str]) -> dict[str, Any] | None:
    """The 12 complete calendar months that end before the month of the older of ViLeOn's and vbpl.vn's snapshots."""
    dates = [snapshots[s] for s in ("vileon", "vbpl") if snapshots.get(s)]
    if not dates:
        return None
    older = dt.date.fromisoformat(min(dates))
    end = dt.date(older.year, older.month, 1)
    start = dt.date(end.year - WINDOW_MONTHS // 12, end.month, 1)
    return {"start": start.isoformat(), "end": end.isoformat(), "months": WINDOW_MONTHS, "days": (end - start).days}


def compute(documents: pl.DataFrame, events: pl.DataFrame, snapshots: dict[str, str], *,
            metadata_documents: int | None = None) -> dict[str, Any]:
    """The ``freshness`` section of a manifest from the pack's documents (doc_id, source, scope) and events (kind,
    affected_doc_id, effective_date)."""
    win = window(snapshots)
    docs = documents.select("doc_id", _scope_expr().alias("fscope"))
    sizes = dict(docs.group_by("fscope").len().iter_rows())
    ends = (events.filter(pl.col("kind").is_in(ENDING_KINDS) & pl.col("effective_date").is_not_null())
            .select(pl.col("affected_doc_id").alias("doc_id"), "effective_date")
            .join(docs, on="doc_id", how="inner"))
    scopes: dict[str, Any] = {}
    for scope, sources in SCOPE_SOURCES.items():
        dates = {s: snapshots[s] for s in sources if snapshots.get(s)}
        if not sizes.get(scope) or not dates:
            continue
        data_date = max(dates.values())
        mine = ends.filter(pl.col("fscope") == scope)
        ended = 0
        if win is not None:
            ended = int(mine.filter((pl.col("effective_date") >= win["start"]) & (pl.col("effective_date") < win["end"]))
                        ["doc_id"].n_unique())
        after = (mine.filter(pl.col("effective_date") > data_date).group_by("effective_date")
                 .agg(pl.col("doc_id").n_unique().alias("n")).sort("effective_date"))
        scopes[scope] = {
            "documents": int(sizes[scope]), "data_date": data_date,
            "data_source": next(s for s in sources if dates.get(s) == data_date),
            "ended_in_window": ended, "rate_per_day": round(ended / win["days"], 4) if win else 0.0,
            "known_after_data_date": {d: int(n) for d, n in after.iter_rows()},
        }
    meta = None
    if snapshots.get("metadata"):
        meta = {"as_of": snapshots["metadata"], "documents": int(metadata_documents or 0), "used": False}
    return {"version": 1, "method": METHOD, "window": win, "scopes": scopes, "metadata": meta}


def from_pack(pack_dir: str | Path, manifest: dict[str, Any] | None = None) -> dict[str, Any]:
    """The pack's ``freshness`` section, computed from its tables when the manifest predates it."""
    from vn_legal_validity.pack import read_manifest, read_table

    pack_dir = Path(pack_dir)
    m = manifest if manifest is not None else read_manifest(pack_dir, check_format=False)
    if isinstance(m.get("freshness"), dict):
        return m["freshness"]
    docs = read_table(pack_dir, "documents", ["doc_id", "source", "scope", "meta_id"])
    events = read_table(pack_dir, "events", ["kind", "affected_doc_id", "effective_date"])
    meta = int(docs["meta_id"].is_not_null().sum()) if "meta_id" in docs.columns else None
    return compute(docs, events, m.get("snapshots") or {}, metadata_documents=meta)


def _month_before(iso: str) -> str:
    d = dt.date.fromisoformat(iso) - dt.timedelta(days=1)
    return f"{d.year:04d}-{d.month:02d}"


def estimate(fresh: dict[str, Any], on: str) -> dict[str, Any]:
    """Documents that probably ended between each scope's data date and ``on`` without the pack knowing."""
    scopes: dict[str, Any] = {}
    for scope, s in (fresh.get("scopes") or {}).items():
        days = max(0, (dt.date.fromisoformat(on) - dt.date.fromisoformat(s["data_date"])).days)
        expected = s["rate_per_day"] * days
        known = sum(n for d, n in (s.get("known_after_data_date") or {}).items() if d <= on)
        scopes[scope] = {"data_date": s["data_date"], "data_source": s.get("data_source"), "days": days,
                         "rate_per_day": s["rate_per_day"], "expected": round(expected, 1), "known": known,
                         "unseen": max(0, round(expected - known))}
    win = fresh.get("window")
    label = f"{win['start'][:7]}..{_month_before(win['end'])}" if win else None
    return {"on": on, "total": sum(s["unseen"] for s in scopes.values()), "window": label, "scopes": scopes,
            "metadata": fresh.get("metadata")}


def text(est: dict[str, Any]) -> str:
    """One line: "estimated documents ended since then: ~N (central ~a since <date>, local ~b since <date>) ..."."""
    parts = ", ".join(f"{scope} ~{s['unseen']:,} since {s['data_date']}" for scope, s in est["scopes"].items())
    rate = f" at the {est['window']} rate" if est.get("window") else ""
    return f"estimated documents ended since then: ~{est['total']:,} ({parts}){rate}"
