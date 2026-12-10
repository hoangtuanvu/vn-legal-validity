"""Run every notebook in place against a real pack to refresh its saved outputs, and print how long each took.

    uv sync --group notebooks
    VN_LEGAL_VALIDITY_PACK=<pack> uv run python notebooks/execute.py [name ...]
    uv run pytest tests/test_notebooks.py        # then check the outputs: executed, no error, no path or token
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import nbformat
from nbclient import NotebookClient

HERE = Path(__file__).resolve().parent
HOME = str(Path.home())


def scrub_home(nb) -> int:
    """Replace the home directory with "~" in every saved output (defence in depth: a cell should already show no
    local path, and tests/test_notebooks.py fails on one). Returns how many outputs changed."""
    changed = 0
    for cell in nb.cells:
        for out in cell.get("outputs", []):
            if "text" in out and HOME in out["text"]:
                out["text"] = out["text"].replace(HOME, "~")
                changed += 1
            for mime, value in (out.get("data") or {}).items():
                if isinstance(value, str) and HOME in value:
                    out["data"][mime] = value.replace(HOME, "~")
                    changed += 1
    return changed


def main(argv: list[str]) -> int:
    if not os.environ.get("VN_LEGAL_VALIDITY_PACK"):
        print("set VN_LEGAL_VALIDITY_PACK to the pack whose outputs to save", file=sys.stderr)
        return 2
    for name in argv or [p.stem for p in sorted(HERE.glob("*.ipynb"))]:
        path = HERE / f"{name}.ipynb"
        nb = nbformat.read(path, as_version=4)
        start = time.perf_counter()
        NotebookClient(nb, timeout=900, kernel_name="python3", record_timing=False,
                       resources={"metadata": {"path": str(HERE)}}).execute()
        scrubbed = scrub_home(nb)
        nbformat.write(nb, path)
        note = f" ({scrubbed} output(s) had the home directory: fix the cell)" if scrubbed else ""
        print(f"{name}: {time.perf_counter() - start:.1f} s{note}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
