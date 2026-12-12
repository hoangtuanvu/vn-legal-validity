"""The core commands through the CLI dispatcher, on synthetic packs."""

from __future__ import annotations

import io
import json

from vn_legal_validity.cli import main


def test_pack_build_info_selftest(inputs, tmp_path, monkeypatch, capsys) -> None:
    kg, vb = inputs
    assert main(["pack", "build", "--vileon", str(kg), "--vbpl", str(vb), "--vbpl-revision", "abcdef0123",
                 "--out", str(tmp_path), "--count-on", "2026-12-09"]) == 0
    out = capsys.readouterr().out.strip()
    assert out.endswith("vileon-2.0.0+vbpl-abcdef0")
    monkeypatch.setenv("VN_LEGAL_VALIDITY_PACKS", str(tmp_path))
    assert main(["pack", "info"]) == 0
    info = capsys.readouterr().out
    assert "vbpl 'Thay thế' → replaced" in info and "checksums: ok" in info
    assert main(["pack", "info", "--json"]) == 0 and json.loads(capsys.readouterr().out)["verified"] is True
    assert main(["selftest"]) == 0
    assert capsys.readouterr().out.count("PASS") == 5


def test_state_resolve_check(fused_pack, monkeypatch, capsys, tmp_path) -> None:
    monkeypatch.setenv("VN_LEGAL_VALIDITY_PACK", str(fused_pack))
    assert main(["state", "10/2012/QH13", "--on", "9/12/2026"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Bộ luật Lao động (10/2012/QH13)\nkhông còn hiệu lực tại ngày 2026-12-09") and "→ replaced" in out
    assert main(["resolve", "25/2024/QĐ-UBND"]) == 1 and "number_ambiguous" in capsys.readouterr().out
    assert main(["resolve", "25/2024/QĐ-UBND", "--issuer", "UBND tỉnh An Giang"]) == 0
    assert capsys.readouterr().out.startswith("vbpl:Q1")
    assert main(["state", "45/2019/QH14", "--json", "--on", "2026-12-01"]) == 0
    assert json.loads(capsys.readouterr().out)["validity"]["state"] == "in_force"
    assert main(["state", "45/2019/QH14", "--on", "31/31/2026"]) == 2
    f = tmp_path / "answer.txt"
    f.write_text("Theo Điều 35 Bộ luật Lao động 10/2012/QH13 thì ...", encoding="utf-8")
    assert main(["check", str(f), "--on", "2026-12-09"]) == 1
    out = capsys.readouterr().out
    assert out.startswith("ended") and "45/2019/QH14" in out and "Hãy sửa câu trả lời" in out
    monkeypatch.setattr("sys.stdin", io.StringIO("Điều 35 Bộ luật Lao động 45/2019/QH14"))
    assert main(["check", "--json", "--on", "2026-12-09"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True


def test_missing_pack_is_reported(monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.setenv("VN_LEGAL_VALIDITY_PACKS", str(tmp_path))
    monkeypatch.delenv("VN_LEGAL_VALIDITY_PACK", raising=False)
    assert main(["state", "45/2019/QH14"]) == 2          # an error, not "not resolved" (1): CONS-6
    assert "build one" in capsys.readouterr().err
    assert main(["resolve", "45/2019/QH14"]) == 2
    assert "build one" in capsys.readouterr().err
    assert main(["selftest"]) == 1


def test_check_says_why_it_cannot_read_the_answer(fused_pack, tmp_path, capsys) -> None:
    """The answer text given where a file name goes (or a file that is not UTF-8) is a clear error, exit 2."""
    assert main(["check", "--pack", str(fused_pack), "Theo Điều 35 Bộ luật Lao động 10/2012/QH13"]) == 2
    err = capsys.readouterr().err
    assert "cannot read 'Theo Điều 35 Bộ luật Lao động 10/2012/QH13': no such file" in err and "stdin" in err
    f = tmp_path / "utf16.txt"
    f.write_bytes("Điều 35".encode("utf-16"))
    assert main(["check", "--pack", str(fused_pack), str(f)]) == 2
    assert "not UTF-8 text" in capsys.readouterr().err
