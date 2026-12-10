"""How much memory a pack needs, from measurements (docs/requirements.md, bench/requirements.py).

Measured 2026-12-09: the REST service in its image (Python 3.12, linux/arm64, one process) with the fused pack
vileon-2.0.0+vbpl-8977887 (169,632 documents; its files total 18.86 MiB, 21.3 MiB allocated on disk), under
Docker memory limits without swap:

- 77 MiB resident before any pack (interpreter, polars, FastAPI, uvicorn, MCP);
- ~320 MiB resident once the pack is loaded and settled; the container's peak while loading 415-472 MiB;
- limits of 256, 320 and 384 MiB: killed for memory before ready; 448 MiB: loads and serves (tight);
- a hot reload (SIGHUP or /admin/reload) holds two packs for a moment: killed at 448, 512 and 640 MiB, survived
  at 768 and 1024 MiB (container peak 650-680 MiB, ~490 MiB resident afterwards).

Other packs scale the pack-dependent part (above the base) by their size on disk: an estimate, not a measurement.
"""

from __future__ import annotations

import json
from pathlib import Path

MEASURED_PACK_MIB = 18.86     # the sum of the pack's files, as pack_mib() counts them
BASE_MIB = 77
MIN_LIMIT_MIB = 448           # the smallest limit that loaded and served
SERVE_LIMIT_MIB = 512         # what we recommend without hot reloads: ~40-100 MiB above the measured peaks
RELOAD_LIMIT_MIB = 768        # the smallest limit that survived a hot reload
RECOMMENDED_LIMIT_MIB = 1024  # hot reloads with room to spare
RELOAD_EXTRA_MIB = 360        # what a hot reload adds on top of the settled process


def _scaled(limit_mib: int, pack_mib: float, floor: int) -> int:
    scale = max(pack_mib, 0.0) / MEASURED_PACK_MIB
    return max(floor, int(round(BASE_MIB + (limit_mib - BASE_MIB) * scale)))


def needs(pack_mib: float) -> dict[str, int]:
    """Container memory limits (MiB) for a pack of ``pack_mib`` on disk."""
    return {"minimum_limit_mib": _scaled(MIN_LIMIT_MIB, pack_mib, BASE_MIB + 64),
            "serve_limit_mib": _scaled(SERVE_LIMIT_MIB, pack_mib, BASE_MIB + 96),
            "reload_limit_mib": _scaled(RELOAD_LIMIT_MIB, pack_mib, BASE_MIB + 160),
            "recommended_limit_mib": _scaled(RECOMMENDED_LIMIT_MIB, pack_mib, BASE_MIB + 224)}


def reload_extra_mib(pack_mib: float) -> int:
    """About how much more memory loading a pack of ``pack_mib`` again takes in a running service."""
    return max(64, int(round(RELOAD_EXTRA_MIB * max(pack_mib, 0.0) / MEASURED_PACK_MIB)))


def pack_mib(pack_dir: str | Path) -> float | None:
    """The size on disk of the files a pack's manifest lists (None when there is no readable manifest)."""
    d = Path(pack_dir)
    try:
        manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    names = ["manifest.json", *sorted(manifest.get("files") or {})]
    return sum((d / n).stat().st_size for n in names if (d / n).is_file()) / 2**20


def round_up(mib: float, step: int = 64) -> int:
    """``mib`` rounded up to a multiple of ``step`` (how limits are usually written)."""
    return int(-(-mib // step) * step)
