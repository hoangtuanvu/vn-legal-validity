"""The docs review: claims of the 0.4.0 docs that the code or the export can check mechanically.

Each test states a claim a doc makes and checks it against the code (or against the public export's own transforms);
a strict xfail marks a claim found false. Only repository files and synthetic objects are read: no pack, no real text.
The internal docs and the export tool are this repository's own, so the module runs only where the tool is.
"""

from __future__ import annotations

import fnmatch
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

from vn_legal_validity import __version__, footprint

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "export_public.py"
pytestmark = pytest.mark.skipif(not TOOL.is_file(), reason="the internal repository's docs and export tool")


def _doc(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def _export_module():
    """tools/export_public.py, loaded as tests/test_export_public.py loads it (it is not a package)."""
    if "export_public" in sys.modules:
        return sys.modules["export_public"]
    spec = importlib.util.spec_from_file_location("export_public", TOOL)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["export_public"] = mod         # its dataclass needs the module registered
    spec.loader.exec_module(mod)
    return mod


def _public(rel: str) -> str:
    """The text the public export writes for ``rel``: the same chain of transforms as export_public.build_tree."""
    E = _export_module()
    text = _doc(rel)
    if rel in E.SECTION_STRIPS:
        text = E.strip_sections(text, E.SECTION_STRIPS[rel], rel)
    if rel in E.REWRITES:
        text = E.apply_rewrites(text, E.REWRITES[rel], rel)
    text = E.apply_generic(text)
    E.check_data_names(text, E.KEEP.get(rel, ()), rel)
    text = E.rename(text, E.KEEP.get(rel, ()), rel)
    return E.readme_public(text, ROOT) if rel == "README.md" else text      # build_tree's last step for the README


def _public_docs() -> list[str]:
    """The Markdown files the export publishes (README, CHANGELOG, NOTICE, docs/), as repository paths."""
    E = _export_module()
    rels = ["README.md", "CHANGELOG.md", "NOTICE.md"]
    rels += sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "docs").rglob("*.md"))
    return [r for r in rels if not any(fnmatch.fnmatch(r, pat) for pat in E.EXCLUDE)]


# ------------------------------------------------------------------------------------- requirements.md §2.5
def _mib(cell: str) -> float:
    m = re.search(r"([\d.,]+)\s*MiB", cell)
    assert m, cell
    return float(m.group(1).replace(",", ""))


def test_the_disk_table_states_the_pack_footprint_and_doctor_measure() -> None:
    rows = {line.split("|")[1].strip(): line.split("|")[2].strip()
            for line in _doc("docs/requirements.md").splitlines() if line.startswith("| ") and line.count("|") >= 3}
    files = next(v for k, v in rows.items() if k.startswith("Pack: its files"))
    pull = next(v for k, v in rows.items() if k.startswith("Free space for `pack pull`"))
    measured = footprint.MEASURED_PACK_MIB                 # the pack the floors were measured with (14.56 MiB)
    assert abs(_mib(files.split("/")[0]) - measured) / measured < 0.1, files
    need = 3 * measured + 16                               # what doctor asks for a pull (commands/doctor.py)
    assert abs(_mib(pull) - need) / need < 0.25, pull


# ------------------------------------------------------------------------------------------ the public export
KEPT_COLUMN = "vileon" + "_validity"         # the documents column both builds keep (export_public.KEEP)


def test_the_public_changelog_names_the_kept_documents_column_as_it_is() -> None:
    E = _export_module()
    assert any(KEPT_COLUMN in k for k in E.KEEP["src/vn_legal_validity/pack.py"])   # the column keeps its name
    public = _public("CHANGELOG.md")
    assert "documents column `vn_legal_validity`" not in public
    assert "quoted `vn_legal_validity`" not in public


def test_no_published_doc_names_a_file_the_export_leaves_out() -> None:
    E = _export_module()
    left_out = [p for p in E.EXCLUDE if "*" not in p]
    hits = [(rel, p) for rel in _public_docs() for p in left_out if p in _public(rel)]
    assert hits == []


def test_published_docs_name_no_internal_decision_ids() -> None:
    hits = [(rel, m.group(0)) for rel in _public_docs() for m in re.finditer(r"\bD[1-9]\b", _public(rel))]
    assert hits == []


# --------------------------------------------------------------------------------------- docs/recipes/rest.md
def test_the_rest_recipe_names_every_date_form_the_service_accepts() -> None:
    from vn_legal_validity.adapters._common import norm_date

    accepted = {"YYYY-MM-DD": "2031-06-01", "D/M/YYYY": "1/6/2031", "DD-MM-YYYY": "01-06-2031"}
    assert {form: norm_date(s) for form, s in accepted.items()} == dict.fromkeys(accepted, "2031-06-01")
    line = next(x for x in _doc("docs/recipes/rest.md").splitlines() if x.startswith("- Dates"))
    assert [form for form in accepted if form not in line] == []


def test_every_error_answer_is_as_the_rest_recipe_says() -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from tests.fakes import FakeIndex
    from vn_legal_validity.adapters.server import create_app

    claims_text = 'Every error answer is `{"detail": "<why>"}`' in _doc("docs/recipes/rest.md")
    r = TestClient(create_app(FakeIndex())).post("/v1/check", json={"answer": "x" * 200_001})
    assert r.status_code == 422
    assert not (claims_text and not isinstance(r.json()["detail"], str)), str(r.json()["detail"])[:200]


# --------------------------------------------------------------------------------------------- versions
def test_the_runbook_names_the_package_and_chart_versions() -> None:
    chart = _doc("deploy/helm/vn-legal-validity/Chart.yaml")
    chart_version = re.search(r"^version:\s*(\S+)", chart, re.M).group(1)
    app_version = re.search(r'^appVersion:\s*"?([^"\s]+)', chart, re.M).group(1)
    runbook = _doc("docs/production.md")
    m = re.search(r"\(chart ([^,]+), appVersion ([^)]+)\)", runbook)
    assert m and (m.group(1), m.group(2)) == (chart_version, app_version), (m and m.groups(), chart_version)
    v = re.search(r"^Version (\S+?)\.\s", runbook, re.M)
    assert v and v.group(1) == __version__, v and v.group(1)


def test_the_readme_and_the_openapi_document_name_the_package_version() -> None:
    # set by hand at a release like the runbook's line, and nothing else checked them (0.5.0 shipped with both on 0.4.0)
    s = re.search(r"^Status: (\S+?)[.,]\s", _doc("README.md"), re.M)
    assert s and s.group(1) == __version__, s and s.group(1)
    assert json.loads(_doc("docs/openapi.json"))["info"]["version"] == __version__, "serve --print-openapi > docs/openapi.json"
