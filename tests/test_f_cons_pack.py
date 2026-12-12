"""Findings of the consumer review in the pack area (pack.py's gate) and the release tooling (tools/export_public.py,
next to ci/). Each test is one finding, ``xfail(strict=True)`` until it is fixed; the records are in the consumer review's
findings file. Synthetic data only (tests/synth_texts.py: invented amending texts read by the rules parser).
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.synth_texts import write_group_inputs, write_texts
from vn_legal_validity.pack import OPTIONAL_FILES, build_pack, gate_packs, read_manifest

ROOT = Path(__file__).resolve().parents[1]
COUNT_ON = "2026-12-09"


@pytest.fixture(scope="module")
def art_pack(tmp_path_factory) -> Path:
    """A pack built as `pack build --texts` builds it (a texts source and stats.articles in its manifest)."""
    kg, vb = write_group_inputs(tmp_path_factory.mktemp("cons-pack-inputs"))
    return build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", count_on=COUNT_ON,
                      out_dir=tmp_path_factory.mktemp("cons-pack-packs"),
                      texts_dir=write_texts(tmp_path_factory.mktemp("cons-pack-texts")))


def _old_overlay(art_pack: Path, where: Path) -> Path:
    """What `pack overlay` of a version without the article files makes of ``art_pack``: the base's sources and
    stats (the texts source, stats.articles) copied, the two article files left out."""
    out = where / f"{art_pack.name}+meta-0000000"
    shutil.copytree(art_pack, out)
    m = read_manifest(out, check_format=False)
    for f in OPTIONAL_FILES:
        (out / f).unlink()
    m["files"] = {f: sha for f, sha in m["files"].items() if f not in OPTIONAL_FILES}
    m["name"] = out.name
    m["base"] = {"name": art_pack.name, "manifest_sha256": "0" * 64}       # what an overlay records of its base
    (out / "manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def test_cons_10_the_gate_says_how_to_fix_an_overlay_that_lost_the_article_files(art_pack, tmp_path) -> None:
    """CONS-10 (fixed): the gate told an overlay made by an older version (article files dropped, texts source kept)
    to "build it with --texts"; an adopter has no texts: it says to rebuild the overlay with this version, as `pack
    info` and `doctor` do. A pack built without --texts still gets the --texts advice."""
    old = _old_overlay(art_pack, tmp_path)
    report = gate_packs(art_pack, old, on=COUNT_ON)
    check = next(c for c in report["checks"] if c["check"] == "article level")
    assert not report["passed"] and not check["passed"]
    assert "overlay" in check["detail"] and "--texts" not in check["detail"], check["detail"]
    assert f"pack overlay {art_pack.name} --metadata" in check["detail"]

    plain = tmp_path / "plain" / art_pack.name                  # no texts source, no stats: built without --texts
    shutil.copytree(old, plain)
    m = read_manifest(plain, check_format=False)
    m["sources"] = [s for s in m["sources"] if s["name"] != "texts"]
    m["stats"].pop("articles")
    m.pop("base")
    (plain / "manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    detail = next(c for c in gate_packs(art_pack, plain, on=COUNT_ON)["checks"] if c["check"] == "article level")
    assert not detail["passed"] and "build it with --texts" in detail["detail"] and "overlay" not in detail["detail"]


def test_a_pack_listing_one_article_file_gets_its_own_reason(art_pack, tmp_path) -> None:
    one = tmp_path / "one" / art_pack.name
    shutil.copytree(art_pack, one)
    m = read_manifest(one, check_format=False)
    del m["files"]["amendment_parses.parquet"]
    (one / "manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    report = gate_packs(art_pack, one, on=COUNT_ON)
    check = next(c for c in report["checks"] if c["check"] == "article level")
    assert not report["passed"] and not check["passed"]
    assert "lists article_events.parquet without the other article-level file" in check["detail"]


def _export_tool():
    spec = importlib.util.spec_from_file_location("export_public_cons", ROOT / "tools" / "export_public.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["export_public_cons"] = module          # its dataclass needs the module registered
    spec.loader.exec_module(module)
    return module


@pytest.mark.skipif(shutil.which("git") is None or not (ROOT / ".git").exists()
                    or not (ROOT / "tools" / "export_public.py").is_file(),
                    reason="needs git, this repository's checkout and its export tool")
def test_cons_7_the_exported_article_level_tests_pass(tmp_path) -> None:
    """CONS-7 (fixed): the export renamed the documents column `vn_legal_validity` in tests/synth_articles.py (and
    tests/test_twins.py), so the public tree's synthetic documents lost ViLeOn's validity and 96 article-level tests
    failed. Both files keep the data name now (KEEP), and the export refuses a quoted literal of that name it cannot
    classify (tests/test_export_public.py). Both suites that write documents rows of their own run in the export."""
    out = tmp_path / "public"
    _export_tool().build_tree(out)
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-o", "addopts=", "-p", "no:cacheprovider",
                        "tests/test_article_validity.py", "tests/test_twins.py"], cwd=out, capture_output=True,
                       text=True, timeout=900,
                       env={**os.environ, "PYTHONPATH": os.pathsep.join([str(out / "src"), str(out)])})
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-1000:]
    assert " passed" in r.stdout and " failed" not in r.stdout
