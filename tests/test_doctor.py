"""vn-legal-validity doctor: version, extras, the pack (found, format, checksums, data age), memory."""

from __future__ import annotations

import json
import shutil

from vn_legal_validity.cli import main
from vn_legal_validity.commands import doctor


def _run(capsys, *args: str) -> tuple[int, dict]:
    code = main(["doctor", *args, "--json"])
    return code, json.loads(capsys.readouterr().out)


def _status(report: dict) -> dict[str, str]:
    return {c["check"]: c["status"] for c in report["checks"]}


def test_a_healthy_install_passes_and_describes_the_pack(fused_pack, capsys, monkeypatch) -> None:
    monkeypatch.setattr(doctor, "today", lambda: "2026-11-20")     # 12 days after the newest snapshot
    code, r = _run(capsys, "--pack", str(fused_pack))
    s = _status(r)
    assert code == 0 and s["python"] == s["pack"] == s["format"] == s["checksums"] == s["data age"] == "pass"
    assert r["pack"]["data_as_of"] == "2026-11-08" and r["pack"]["age_days"] == 12
    assert s["memory"] in ("pass", "warn") and r["memory_mib"] > 0
    assert set(r["extras"]) == {"mcp", "server", "milvus", "langchain", "query"}


def test_old_data_is_a_warning_not_a_failure(fused_pack, capsys, monkeypatch) -> None:
    monkeypatch.setattr(doctor, "today", lambda: "2026-12-31")
    code, r = _run(capsys, "--pack", str(fused_pack))
    assert code == 0 and _status(r)["data age"] == "warn" and r["pack"]["age_days"] == 53


def test_no_pack_blocks(capsys, monkeypatch) -> None:
    monkeypatch.delenv("VN_LEGAL_VALIDITY_PACK", raising=False)      # conftest: the packs folder is empty
    code, r = _run(capsys)
    assert code == 1 and _status(r)["pack"] == "fail"


def test_a_changed_file_or_an_unsupported_format_blocks(fused_pack, capsys, tmp_path) -> None:
    p = tmp_path / "changed"
    shutil.copytree(fused_pack, p)
    with open(p / "events.parquet", "ab") as f:
        f.write(b"x")
    code, r = _run(capsys, "--pack", str(p))
    assert code == 1 and _status(r)["checksums"] == "fail" and "memory" not in _status(r)
    q = tmp_path / "newer"
    shutil.copytree(fused_pack, q)
    m = json.loads((q / "manifest.json").read_text(encoding="utf-8"))
    (q / "manifest.json").write_text(json.dumps({**m, "format_version": 99}), encoding="utf-8")
    code, r = _run(capsys, "--pack", str(q))
    assert code == 1 and _status(r)["format"] == "fail"


def test_the_text_report_reads_as_a_checklist(fused_pack, capsys) -> None:
    assert main(["doctor", "--pack", str(fused_pack)]) == 0
    out = capsys.readouterr().out
    assert "PASS  checksums" in out and "vn-legal-validity 0." in out
