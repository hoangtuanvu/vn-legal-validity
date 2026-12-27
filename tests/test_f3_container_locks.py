"""Locks for what the container runs verified on Linux (Python 3.11-3.14, the 0.4.0 wheel installed with each extra,
packs mounted read-only): the core needs no extra, a missing extra is one line, doctor knows every extra the package
declares, no command writes into a pack's directory, `doctor --json` keeps its stdout JSON while it loads, doctor
does not block the Layer-1 pack at its documented 416 MiB, and a build with texts leaves the three files 0.3.2 reads
byte for byte as a build without them (vn-legal-validity 0.3.2 from PyPI read the 2026-12 Layer-2 pack in a
container: every document's state equal to its reading of the published pack but for the pack's own 16 flips)."""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tomllib
from pathlib import Path

import polars as pl
import pytest

import vn_legal_validity
from tests.test_article_attached_e2e import _inputs as d1_inputs
from vn_legal_validity import footprint
from vn_legal_validity.cli import main
from vn_legal_validity.commands import doctor
from vn_legal_validity.pack import build_pack, read_manifest

ROOT = Path(__file__).resolve().parents[1]
PKG = vn_legal_validity.__name__
# the packages of the five extras (and what they pull in) that a core command must never import
EXTRA_MODULES = ("fastapi", "uvicorn", "starlette", "mcp", "langchain", "langchain_core", "langgraph", "pymilvus",
                 "grpc", "pandas", "pydantic", "httpx", "duckdb")


def _run(code: str, *args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.endswith("_PACK")}
    return subprocess.run([sys.executable, "-c", code, *args], input=stdin, capture_output=True, text=True,
                          cwd=ROOT, env=env, timeout=300)


def test_the_core_commands_import_no_extra(fused_pack) -> None:
    """The container runs: a core-only install answers check, state, selftest, pack info and doctor; here the extras
    are installed, so a stray import would show in sys.modules."""
    code = (
        "import contextlib, io, sys\n"
        f"from {PKG}.cli import main\n"
        "pack, extra = sys.argv[1], sys.argv[2].split(',')\n"
        "runs = [['check', '--pack', pack, '--on', '2026-12-09'],\n"
        "        ['state', '10/2012/QH13', '--pack', pack, '--on', '2026-12-09', '--json'],\n"
        "        ['selftest', '--pack', pack], ['pack', 'info', pack], ['doctor', '--pack', pack, '--no-load']]\n"
        "codes = []\n"
        "for args in runs:\n"
        "    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):\n"
        "        codes.append(main(args))\n"
        "import json\n"
        "print(json.dumps({'codes': codes, 'imported': sorted(m for m in extra if m in sys.modules)}))\n")
    p = _run(code, str(fused_pack), ",".join(EXTRA_MODULES), stdin="Theo Điều 35 Bộ luật Lao động 10/2012/QH13.\n")
    assert p.returncode == 0, p.stderr[-800:]
    r = json.loads(p.stdout.strip().splitlines()[-1])
    assert r["imported"] == [], f"a core command imported an extra's package: {r['imported']}"
    assert r["codes"][2:] == [0, 0, 0] and all(isinstance(c, int) for c in r["codes"])


@pytest.mark.parametrize(("command", "blocked", "extra"), [
    ("serve", ("uvicorn", "fastapi"), "server"),
    ("mcp", ("mcp",), "mcp"),
])
def test_a_missing_extra_is_one_line_with_the_install_command(fused_pack, command, blocked, extra) -> None:
    """In a core-only venv, `serve` and `mcp` exit 2 with the pip command and no traceback (seen in every image)."""
    code = (
        "import sys\n"
        "for m in sys.argv[3].split(','):\n"
        "    sys.modules[m] = None\n"
        f"from {PKG}.cli import main\n"
        "sys.exit(main([sys.argv[1], '--pack', sys.argv[2]]))\n")
    p = _run(code, command, str(fused_pack), ",".join(blocked))
    assert p.returncode == 2
    assert "Traceback" not in p.stderr
    assert re.search(r"needs the optional extra: pip install '[\w-]+\[" + extra + r"\]'", p.stderr), p.stderr
    assert len(p.stderr.strip().splitlines()) == 1


def test_the_langchain_adapter_names_its_extra_when_langchain_is_missing() -> None:
    code = (
        "import sys\n"
        "for m in ('langchain', 'langchain_core', 'langchain.agents', 'langchain.agents.middleware',\n"
        "          'langchain.agents.middleware.types', 'langchain_core.messages'):\n"
        "    sys.modules[m] = None\n"
        "try:\n"
        f"    import {PKG}.adapters.langchain\n"
        "except ImportError as e:\n"
        "    print('IMPORTERROR', e)\n")
    p = _run(code)
    assert "IMPORTERROR" in p.stdout and "[langchain]" in p.stdout, p.stdout + p.stderr


def test_doctor_checks_every_extra_the_package_declares() -> None:
    """pyproject's extras are the ones doctor reports, each by the import names of its requirements."""
    meta = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    extras = meta["optional-dependencies"]
    assert set(extras) == set(doctor.EXTRAS)
    for name, reqs in extras.items():
        dists = {re.split(r"[<>=!~ ;\[]", r, maxsplit=1)[0].strip().replace("-", "_").lower() for r in reqs}
        assert dists == set(doctor.EXTRAS[name]), name
    assert meta["requires-python"] == ">=3.11"
    assert doctor.TESTED_PYTHON[0] == (3, 11)
    assert doctor._python_check((3, 10))[0] == "fail" and doctor._python_check((3, 11))[0] == "pass"


def _read_only(tree: Path) -> None:
    for p in [*tree.rglob("*"), tree]:
        p.chmod(stat.S_IREAD | stat.S_IEXEC if p.is_dir() else stat.S_IREAD)


def _writable(tree: Path) -> None:
    for p in [tree, *tree.rglob("*")]:
        p.chmod(stat.S_IRWXU if p.is_dir() else stat.S_IREAD | stat.S_IWRITE)


def _outputs(pack: Path, monkeypatch, capsys) -> list[tuple[int, str]]:
    runs: list[tuple[list[str], str | None]] = [
        (["pack", "info", str(pack)], None),
        (["pack", "verify", str(pack)], None),
        (["selftest", "--pack", str(pack)], None),
        (["state", "10/2012/QH13", "--pack", str(pack), "--on", "2026-12-09", "--json"], None),
        (["resolve", "Bộ luật Lao động 45/2019/QH14", "--pack", str(pack)], None),
        (["check", "--pack", str(pack), "--on", "2026-12-09", "--json"],
         "Theo Điều 35 Bộ luật Lao động 10/2012/QH13, người lao động có quyền nghỉ.\n"),
        (["changes", "--pack", str(pack), "--since", "2019-01-01"], None),
        (["doctor", "--pack", str(pack), "--no-load", "--json"], None),
    ]
    out = []
    for args, stdin in runs:
        if stdin is not None:
            monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
        code = main(args)
        text = capsys.readouterr().out.replace(str(pack), "<pack>")
        if args[0] == "doctor":        # the machine's own readings (memory, disk) differ between two calls
            report = json.loads(text)
            text = json.dumps({c["check"]: c["status"] for c in report["checks"] if c["check"] not in
                               ("memory available", "disk", "cpus", "data age")}, sort_keys=True)
        if args[0] == "selftest":      # its timing line
            text = re.sub(r"\d+(\.\d+)? ms", "<ms>", text)
        out.append((code, text))
    return out


def test_no_command_writes_into_a_read_only_pack(fused_pack, tmp_path, monkeypatch, capsys) -> None:
    """The containers mounted the packs read-only and every command answered; a read-only copy here answers exactly as
    a writable one."""
    rw = tmp_path / "rw" / fused_pack.name
    ro = tmp_path / "ro" / fused_pack.name
    shutil.copytree(fused_pack, rw)
    shutil.copytree(fused_pack, ro)
    _read_only(ro)
    try:
        expected = _outputs(rw, monkeypatch, capsys)
        got = _outputs(ro, monkeypatch, capsys)
        assert sorted(p.name for p in ro.iterdir()) == sorted(p.name for p in rw.iterdir())
    finally:
        _writable(ro)
    assert [c for c, _ in expected][:3] == [0, 0, 0]
    assert got == expected


def test_doctor_json_keeps_stdout_json_while_it_loads(fused_pack, capsys) -> None:
    """In the containers `doctor --json` (with the load) printed its progress line on stderr only, so its stdout is
    one JSON document a script can parse."""
    assert main(["doctor", "--pack", str(fused_pack), "--json"]) == 0
    out, err = capsys.readouterr()
    report = json.loads(out)
    assert report["checks"] and "memory_mib" in report
    assert "loading the pack" in err and "loading the pack" not in out


def test_doctor_does_not_block_the_layer_1_pack_at_its_documented_floor(monkeypatch, tmp_path) -> None:
    """416 MiB with 18 CPUs serves the Layer-1 pack (docs; 9 of 9 container runs): doctor warns (under the 512 MiB it
    recommends) but does not fail; 32 MiB below it fails, as the containers did (5 of 6 runs killed at 384 MiB)."""
    size = footprint.PackSize(mib=14.6, documents=169_632, article_events=0)
    statuses = {}
    for limit in (416, 384):
        monkeypatch.setattr(doctor.sysinfo, "memory", lambda *a, _l=limit, **k: {
            "total_mib": 7931, "available_mib": 3000, "cgroup_limit_mib": _l, "effective_mib": _l})
        monkeypatch.setattr(doctor.sysinfo, "cpus", lambda *a, **k: {
            "count": 18, "affinity": 18, "cgroup_quota": None, "effective": 18.0})
        monkeypatch.setattr(doctor._allocator, "service_tuned", lambda: True)
        _, checks = doctor.requirements(size, tmp_path)
        statuses[limit] = next(s for name, s, _ in checks if name == "memory available")
    assert statuses == {416: "warn", 384: "fail"}


def test_a_build_with_texts_leaves_the_files_0_3_2_reads_as_they_are(tmp_path) -> None:
    """0.3.2 reads documents, events and articles and ignores other files (format_version 1): the same inputs built
    with and without a texts dataset give those three files byte for byte, the same manifest format, and the article
    files only beside them."""
    kg, vb, texts = d1_inputs(tmp_path / "in")
    common = {"vileon_dir": kg, "vbpl_dir": vb, "vbpl_revision": "synthetic0", "count_on": "2026-12-09"}
    layer1 = build_pack(**common, out_dir=tmp_path / "l1")
    layer2 = build_pack(**common, out_dir=tmp_path / "l2", texts_dir=texts)
    m1, m2 = read_manifest(layer1), read_manifest(layer2)
    assert m1["format_version"] == m2["format_version"] == 1
    assert set(m2["files"]) - set(m1["files"]) == {"article_events.parquet", "amendment_parses.parquet"}
    for name in ("documents.parquet", "events.parquet", "articles.parquet"):
        assert m1["files"][name] == m2["files"][name], name               # the checksums: the same bytes
        assert pl.read_parquet_schema(layer1 / name) == pl.read_parquet_schema(layer2 / name)
    assert m1["state_counts"] == m2["state_counts"] and m1["profiles"] == m2["profiles"]
