"""The notebooks in notebooks/.

- Every notebook runs top to bottom against the synthetic pack (marker `notebooks`; needs `uv sync --group
  notebooks`, skips without nbclient).
- The committed copies are executed, have no error outputs, and their outputs show no local path, token or
  traceback (runs in the normal suite: no kernel needed).
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOKS = sorted((ROOT / "notebooks").glob("*.ipynb"))
EXPECTED = ["00_quickstart", "01_validity_aware_retrieval", "02_citation_guard", "03_coverage_and_conflicts",
            "04_agent_middleware", "05_service", "06_freshness", "07_your_own_data"]
# never in a committed output: local paths, tokens, tracebacks
FORBIDDEN = re.compile(r"/Users/|/home/|/private/|/var/folders/|[A-Za-z]:\\\\|Bearer [A-Za-z0-9_-]{8,}|PRIVATE-TOKEN"
                       r"|nvapi-|Traceback")
TEXT_KINDS = ("text/plain", "text/html", "text/markdown")


def _text_of(output: dict) -> str:
    if output.get("output_type") == "stream":
        return "".join(output.get("text", ""))
    data = output.get("data") or {}
    return "\n".join("".join(data[k]) if isinstance(data[k], list) else str(data[k]) for k in TEXT_KINDS if k in data)


def test_the_eight_notebooks_are_there() -> None:
    assert [p.stem for p in NOTEBOOKS] == EXPECTED


@pytest.mark.parametrize("path", NOTEBOOKS, ids=lambda p: p.stem)
def test_committed_notebooks_are_executed_and_clean(path: Path) -> None:
    nb = json.loads(path.read_text(encoding="utf-8"))
    first = "".join(nb["cells"][0]["source"])
    assert nb["cells"][0]["cell_type"] == "markdown" and "What this shows" in first and "Data:" in first
    for cell in nb["cells"]:
        if cell["cell_type"] != "code":
            continue
        assert cell.get("execution_count") is not None, f"{path.name}: a code cell was not executed"
        for output in cell.get("outputs", []):
            assert output["output_type"] != "error", f"{path.name}: {output.get('ename')}: {output.get('evalue')}"
            hit = FORBIDDEN.search(_text_of(output))
            assert hit is None, f"{path.name}: an output shows {hit.group(0)!r}"


@pytest.mark.notebooks
@pytest.mark.parametrize("path", NOTEBOOKS, ids=lambda p: p.stem)
def test_notebook_runs_against_the_synthetic_pack(path: Path, fused_pack: Path, monkeypatch) -> None:
    nbformat = pytest.importorskip("nbformat")
    nbclient = pytest.importorskip("nbclient")
    monkeypatch.setenv("VN_LEGAL_VALIDITY_PACK", str(fused_pack))
    nb = nbformat.read(path, as_version=4)
    nbclient.NotebookClient(nb, timeout=600, kernel_name="python3", record_timing=False,
                            resources={"metadata": {"path": str(path.parent)}}).execute()


def test_notebook_07_shows_no_real_document_with_an_invented_status() -> None:
    """07's exports invent statuses for real documents: those may show as counts only. Every document number in its
    sources and saved outputs is a synthetic one (951-953/2026, numbers that exist in no source)."""
    nb = json.loads((ROOT / "notebooks" / "07_your_own_data.ipynb").read_text(encoding="utf-8"))
    texts = ["".join(c["source"]) for c in nb["cells"]]
    texts += [_text_of(o) for c in nb["cells"] for o in c.get("outputs", [])]
    texts += ["".join(o.get("text", "")) for c in nb["cells"] for o in c.get("outputs", []) if o.get("name") == "stderr"]
    numbers = {m.group(0) for t in texts for m in re.finditer(r"\d{1,5}[a-z]?/(?:\d{4}/)?[A-ZĐ][\w-]*", t)}
    assert numbers and all(re.match(r"95[1-3]/2026/", n) for n in numbers), sorted(numbers)
