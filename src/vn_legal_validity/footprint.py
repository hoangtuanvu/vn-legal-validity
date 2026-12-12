"""How much memory a pack needs, from measurements (docs/requirements.md, bench/requirements.py).

Measured 2026-12-11: the REST service (``serve``, this version) in Linux containers (Docker 29.7.2, kernel
7.0.12-linuxkit, arm64, a VM with 18 CPUs; images python:3.12-slim, python:3.13-slim and python:3.12-slim-bookworm,
the base of deploy/Dockerfile), memory limits without swap in 32 MiB steps, no CPU limit: load the pack, answer 600
checks (POST /v1/check), and reload it (POST /admin/reload, the guard off). A limit counts when three runs in a row
pass. Packs: vileon-2.0.0+vbpl-8977887 (169,632 documents; Layer 1, no article files) and the same documents with
82,595 article events (vileon-2.0.0+vbpl-8977887+art-705ade5; Layer 2).

- the smallest limit that loaded and served: 416 MiB, both packs, every image (384 MiB: killed in 6 of 11 runs);
  with one CPU (``--cpus 1``) 384 MiB; again on 2026-12-11 with that day's Layer-2 pack (169,653 documents, 88,974
  article events): 416 MiB 18 of 18 runs over three images and both layers, 384 MiB with one CPU 6 of 6;
- settled once loaded: ~323 MiB resident (Layer 1), ~344 MiB (Layer 2: the article level is ~21 MiB);
- a hot reload: the smallest limit that survived it, 640 MiB (608 MiB for Layer 1 on the slim images); afterwards the
  process holds ~500-545 MiB.

The service tells polars' allocator to give freed memory back at once and turns transparent huge pages (THP) off for
its process (:mod:`vn_legal_validity._allocator`); these are the service's figures. On a host whose THP mode is
``always``, a process that keeps them (``VN_LEGAL_VALIDITY_THP=system``) settles up to ~100 MiB higher (2026-12-11: 369-425
MiB instead of ~323-344, CT-2..CT-5). A process with polars' default allocator options (an operator's
``_RJEM_MALLOC_CONF`` without ``dirty_decay_ms:0``; the library) needs 160-224 MiB more: :data:`UNTUNED_EXTRA_MIB`.

Another pack: the part above the base scales with its documents (rows of documents.parquet, which the index loads
whole), and its article level adds a cost per article event (rows, not bytes: the article files are 0.7 MiB on disk
and ~21 MiB in memory). An estimate, not a measurement, far from these sizes. :func:`needs` scales from the Layer-1
figures; :func:`floor_mib` is the smallest limit as measured, which doctor enforces: 416 MiB held both measured packs
(384 MiB with one CPU), so the article level adds to it only beyond the measured article events
(:data:`MEASURED_ARTICLE_EVENTS`): a 32 MiB ladder cannot see the ~22 MiB between the two packs (D13, CT-1).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

MEASURED_DOCUMENTS = 169_632  # rows of documents.parquet in both measured packs
MEASURED_PACK_MIB = 14.56     # their document-level files (documents, events, articles) and manifest, as written
BASE_MIB = 77                 # the service before any pack (interpreter, polars, FastAPI, uvicorn, MCP)
MIN_LIMIT_MIB = 416           # both layers: the smallest limit that loaded the pack and answered the 600 checks
MIN_LIMIT_ONE_CPU_MIB = 384   # the same with one CPU (``--cpus 1``: polars starts fewer threads), both layers
MEASURED_ARTICLE_EVENTS = 94_318   # the Layer-2 pack served at MIN_LIMIT_MIB: the final 2026-12 build, 90,767 changes and
                                   # 3,551 evidence rows (9 of 9 runs, three images; the build before: 88,974 rows, 9 of 9)
# doctor loads the pack itself (to report the load's peak) only with this much above the smallest limit: its process
# also verifies the checksums and reads the tables first, and a load at the floor itself was killed (2026-12-11, CT-5:
# 416 MiB, Layer 1, transparent huge pages on). Measured with THP off for doctor's process (D13): its load peaked at
# 413-431 MiB under a 480 MiB limit. When THP stays on for the process on a host whose mode is ``always`` (the
# operator's VN_LEGAL_VALIDITY_THP=system), the load reached a 480 MiB limit itself: the margin doubles.
DOCTOR_LOAD_MARGIN_MIB = 64
DOCTOR_LOAD_MARGIN_THP_MIB = 128
SERVE_LIMIT_MIB = 512         # what we recommend without hot reloads: ~100 MiB above the minimum
MEASURED_SETTLED_MIB = 323    # Layer 1: resident once loaded (the median of 23 runs)
RELOAD_LIMIT_MIB = 640        # Layer 1: the smallest limit that survived a hot reload (python:3.12-slim-bookworm)
RELOAD_EXTRA_MIB = RELOAD_LIMIT_MIB - MEASURED_SETTLED_MIB      # what a hot reload adds on top of the settled process
RECOMMENDED_LIMIT_MIB = 1024  # hot reloads with room to spare (a second one after the first left ~545 MiB)
# The article level, per 100,000 article events (measured with 82,595 on top of Layer 1's documents): resident once
# loaded (the settled medians differ by 21 MiB), and once more while a reload holds two copies.
ARTICLE_MIB = 25
ARTICLE_RELOAD_MIB = 25
# A process with polars' default allocator options (python:3.12-slim-bookworm, 18 CPUs, the same ladders) needs more:
UNTUNED_EXTRA_MIB = 160         # to load and serve: 576 MiB for both packs instead of 416
UNTUNED_RELOAD_MIB = 224        # to survive a hot reload: 800 MiB (Layer 1), 864 MiB (Layer 2) instead of 640
UNTUNED_RELOAD_EXTRA_MIB = 162  # what a reload adds over the settled process beyond the tuned figure: (864 - 406)
                                # - (640 - 344), the settled process being higher too


@dataclass(frozen=True)
class PackSize:
    """What a pack's memory depends on: its documents and article events (rows), and its files' size on disk."""

    mib: float
    documents: int | None = None      # None: unknown, the size on disk scales instead
    article_events: int = 0


def _scale(size: PackSize | float) -> tuple[float, float]:
    """(the document level relative to the measured packs, the article level in units of 100,000 events)."""
    if not isinstance(size, PackSize):
        return max(float(size), 0.0) / MEASURED_PACK_MIB, 0.0
    if size.documents is not None:
        docs = max(size.documents, 0) / MEASURED_DOCUMENTS
    else:
        docs = max(size.mib, 0.0) / MEASURED_PACK_MIB
    return docs, max(size.article_events, 0) / 100_000


def _scaled(limit_mib: int, docs: float, floor: int) -> float:
    return max(floor, BASE_MIB + (limit_mib - BASE_MIB) * docs)


def needs(size: PackSize | float, *, tuned: bool = True) -> dict[str, int]:
    """Container memory limits (MiB) for a pack (a :class:`PackSize`, or its size on disk in MiB), scaled from the
    Layer-1 figures by rows (every article event counts). ``tuned``: the process gives polars' freed memory back at
    once, as the service does (:mod:`vn_legal_validity._allocator`). The smallest limit as measured, which doctor
    enforces, is :func:`floor_mib`."""
    docs, art = _scale(size)
    extra, reload_more = (0, 0) if tuned else (UNTUNED_EXTRA_MIB, UNTUNED_RELOAD_MIB)
    reload_limit = (_scaled(MEASURED_SETTLED_MIB, docs, BASE_MIB) + ARTICLE_MIB * art + reload_extra_mib(size)
                    + reload_more)
    return {"minimum_limit_mib": int(round(_scaled(MIN_LIMIT_MIB, docs, BASE_MIB + 64) + ARTICLE_MIB * art + extra)),
            "serve_limit_mib": int(round(_scaled(SERVE_LIMIT_MIB, docs, BASE_MIB + 96) + ARTICLE_MIB * art + extra)),
            "reload_limit_mib": int(round(max(reload_limit, BASE_MIB + 160 + reload_more))),
            "recommended_limit_mib": int(round(_scaled(RECOMMENDED_LIMIT_MIB, docs, BASE_MIB + 224)
                                               + (ARTICLE_MIB + ARTICLE_RELOAD_MIB) * art + reload_more))}


def floor_mib(size: PackSize | float, *, tuned: bool = True, cpus: float | None = None) -> int:
    """The smallest container limit (MiB) measured to load a pack and serve it: :data:`MIN_LIMIT_MIB` for both
    measured packs (Layer 1, and Layer 2 up to :data:`MEASURED_ARTICLE_EVENTS`), :data:`MIN_LIMIT_ONE_CPU_MIB` with one
    CPU or less (``cpus``: the effective CPUs; None: unknown); a bigger pack adds what :func:`needs` adds per row
    beyond them (documents, article events past the measured count), polars' default allocator options
    :data:`UNTUNED_EXTRA_MIB`. doctor fails a machine below it (D13, CT-1)."""
    docs, art = _scale(size)
    beyond = max(art - MEASURED_ARTICLE_EVENTS / 100_000, 0.0)
    floor = MIN_LIMIT_ONE_CPU_MIB if cpus is not None and cpus <= 1 else MIN_LIMIT_MIB
    return int(round(_scaled(floor, docs, BASE_MIB + 64) + ARTICLE_MIB * beyond
                     + (0 if tuned else UNTUNED_EXTRA_MIB)))


def reload_extra_mib(size: PackSize | float, *, tuned: bool = True) -> int:
    """About how much more memory loading a pack again takes in a running service (the guard adds it to what the
    process holds: :func:`vn_legal_validity.service.reload_headroom_problem`)."""
    docs, art = _scale(size)
    return max(64, int(round(RELOAD_EXTRA_MIB * docs + ARTICLE_RELOAD_MIB * art
                             + (0 if tuned else UNTUNED_RELOAD_EXTRA_MIB))))


def pack_mib(pack_dir: str | Path) -> float | None:
    """The size on disk of the files a pack's manifest lists (None when there is no readable manifest)."""
    d = Path(pack_dir)
    try:
        manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    names = ["manifest.json", *sorted(manifest.get("files") or {})]
    return sum((d / n).stat().st_size for n in names if (d / n).is_file()) / 2**20


def _rows(path: Path) -> int | None:
    """Rows of a parquet file, from its footer (None when it cannot be read)."""
    try:
        import polars as pl

        return int(pl.scan_parquet(path).select(pl.len()).collect().item())
    except Exception:            # a missing or damaged file: the size on disk speaks instead
        return None


def pack_size(pack_dir: str | Path) -> PackSize | None:
    """A pack's :class:`PackSize` (None when there is no readable manifest). Rows come from the parquet footers of the
    files the manifest lists; an article file it does not list is never loaded, so it counts for nothing."""
    d = Path(pack_dir)
    mib = pack_mib(d)
    if mib is None:
        return None
    files = json.loads((d / "manifest.json").read_text(encoding="utf-8")).get("files") or {}
    documents = _rows(d / "documents.parquet") if "documents.parquet" in files else None
    events = (_rows(d / "article_events.parquet") or 0) if "article_events.parquet" in files else 0
    return PackSize(mib=mib, documents=documents, article_events=events)


def round_up(mib: float, step: int = 64) -> int:
    """``mib`` rounded up to a multiple of ``step`` (how limits are usually written)."""
    return int(-(-mib // step) * step)
