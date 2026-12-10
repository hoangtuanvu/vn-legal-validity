"""Release hygiene: one version, a changelog entry for it, and packs of an unsupported format refused clearly."""

from __future__ import annotations

import json
import shutil
from importlib.metadata import version
from pathlib import Path

import pytest

import vn_legal_validity
from vn_legal_validity.cli import main
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import SUPPORTED_FORMAT_VERSIONS, PackError, read_manifest, verify

ROOT = Path(__file__).resolve().parents[1]


def test_the_version_has_one_source() -> None:
    assert vn_legal_validity.__version__ == version("vn-legal-validity")


def test_the_changelog_has_an_entry_for_this_version() -> None:
    assert f"## {vn_legal_validity.__version__} " in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")


def _newer(pack: Path, tmp_path: Path) -> Path:
    p = tmp_path / "newer-pack"
    shutil.copytree(pack, p)
    m = json.loads((p / "manifest.json").read_text(encoding="utf-8"))
    m["format_version"] = 99
    (p / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    return p


def test_a_pack_of_an_unsupported_format_is_refused_naming_the_supported_versions(fused_pack, tmp_path) -> None:
    p = _newer(fused_pack, tmp_path)
    supported = ", ".join(map(str, SUPPORTED_FORMAT_VERSIONS))
    with pytest.raises(PackError, match=rf"format_version 99 .*supported: {supported}"):
        ValidityIndex.load(p)
    assert read_manifest(p, check_format=False)["format_version"] == 99     # inspection tools can still read it
    assert any("format_version 99" in problem for problem in verify(p))


def test_pack_info_shows_an_unsupported_pack_and_fails(fused_pack, tmp_path, capsys) -> None:
    p = _newer(fused_pack, tmp_path)
    assert main(["pack", "info", str(p)]) == 1
    assert "format_version 99" in capsys.readouterr().out
