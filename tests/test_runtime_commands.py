"""`serve` and `mcp` load the real index lazily and fail with a clear message when they cannot."""

from __future__ import annotations

import json
import shutil

import pytest

from vn_legal_validity.cli import main


@pytest.mark.parametrize("command", ["serve", "mcp"])
def test_a_pack_is_required(command: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture) -> None:
    monkeypatch.delenv("VN_LEGAL_VALIDITY_PACK", raising=False)
    assert main([command]) == 2
    assert "VN_LEGAL_VALIDITY_PACK" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["serve", "mcp"])
def test_a_pack_that_cannot_load_is_reported(command: str, tmp_path, capsys: pytest.CaptureFixture) -> None:
    assert main([command, "--pack", str(tmp_path / "missing")]) == 2
    assert capsys.readouterr().err.startswith(f"vn-legal-validity {command}:")


def test_serve_prints_the_openapi_document_without_a_pack(monkeypatch: pytest.MonkeyPatch,
                                                          capsys: pytest.CaptureFixture) -> None:
    pytest.importorskip("fastapi")
    monkeypatch.delenv("VN_LEGAL_VALIDITY_PACK", raising=False)
    assert main(["serve", "--print-openapi"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert "/v1/state" in doc["paths"] and "/admin/reload" not in doc["paths"]


@pytest.mark.parametrize("argv", [["serve"], ["mcp", "--http"]])
def test_bad_token_configuration_stops_the_service(argv: list[str], monkeypatch: pytest.MonkeyPatch, tmp_path,
                                                   capsys: pytest.CaptureFixture) -> None:
    pytest.importorskip("fastapi")
    monkeypatch.setenv("VN_LEGAL_VALIDITY_API_TOKENS_FILE", str(tmp_path / "missing-tokens"))
    assert main([*argv, "--pack", str(tmp_path)]) == 2
    assert "VN_LEGAL_VALIDITY_API_TOKENS_FILE" in capsys.readouterr().err


def test_a_pack_that_fails_verification_stops_serve(fused_pack, tmp_path, capsys: pytest.CaptureFixture) -> None:
    pytest.importorskip("fastapi")
    bad = tmp_path / "bad-pack"
    shutil.copytree(fused_pack, bad)
    manifest = json.loads((bad / "manifest.json").read_text(encoding="utf-8"))
    first = next(iter(manifest["files"]))
    manifest["files"][first] = "0" * 64
    (bad / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    assert main(["serve", "--pack", str(bad)]) == 2
    err = capsys.readouterr().err
    assert err.startswith("vn-legal-validity serve:") and "verification" in err


@pytest.mark.parametrize("command", ["serve", "mcp"])
def test_service_options_are_documented(command: str, capsys: pytest.CaptureFixture) -> None:
    with pytest.raises(SystemExit):
        main([command, "--help"])
    out = capsys.readouterr().out
    for option in ("--log-format", "--max-body-bytes", "--graceful-timeout", "--keep-alive-timeout",
                   "--limit-concurrency"):
        assert option in out, (command, option)
