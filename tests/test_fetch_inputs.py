"""ci/fetch_inputs.py (E6): the scheduled refresh's downloads, against a local server laid out like Hugging Face."""

from __future__ import annotations

import importlib.util
import io
import json
import tarfile
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from tests.synth import vbpl_tables, vileon_tables

ROOT = Path(__file__).resolve().parents[1]
REV = "8977887f17be2defae4c5171d55562e1cde7d695"
DATASET = "th1nhng0/vietnamese-legal-documents"


def _load():
    spec = importlib.util.spec_from_file_location("fetch_inputs", ROOT / "ci" / "fetch_inputs.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


F = _load()


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass


@pytest.fixture
def served(tmp_path):
    root = tmp_path / "www"
    data = root / "datasets" / DATASET / "resolve" / REV / "data"
    data.mkdir(parents=True)
    meta, rels = vbpl_tables()
    meta.write_parquet(data / "metadata.parquet")
    rels.write_parquet(data / "relationships.parquet")
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield root, f"http://127.0.0.1:{server.server_port}"
    server.shutdown()
    server.server_close()


def _kg_tar(path: Path, extra: dict[str, bytes] | None = None, drop: str | None = None) -> None:
    with tarfile.open(path, "w:gz") as tar:
        files: dict[str, bytes] = {}
        for name, df in vileon_tables().items():
            buf = io.BytesIO()
            df.write_parquet(buf)
            files[f"kg-2.1.0/{name}.parquet"] = buf.getvalue()
        files["kg-2.1.0/release.json"] = json.dumps({"version": "2.1.0", "as_of": "2026-12-01"}).encode()
        files["kg-2.1.0/README.md"] = b"ignored"
        files.update(extra or {})
        for name, data in files.items():
            if drop and name.endswith(drop):
                continue
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))


def _upstream(path: Path, revision: str = REV) -> Path:
    path.write_text(json.dumps({"sources": [
        {"name": "vileon", "current": {"version": "2.0.0"}, "latest": {"version": "2.1.0"}},
        {"name": "vbpl", "current": {"dataset": DATASET, "revision": "0" * 40},
         "latest": {"revision": revision, "last_modified": "2026-12-05T10:00:00.000Z"}}]}), encoding="utf-8")
    return path


def test_fetch_kg_and_vbpl(served, tmp_path) -> None:
    root, base = served
    _kg_tar(root / "kg.tar.gz")
    out = tmp_path / "inputs"
    assert F.main(["--upstream", str(_upstream(tmp_path / "up.json")), "--kg-url", f"{base}/kg.tar.gz",
                   "--out", str(out), "--hf-base", base]) == 0
    assert sorted(p.name for p in (out / "kg").iterdir()) == ["articles.parquet", "changes.parquet",
                                                              "documents.parquet", "release.json", "sources.parquet"]
    assert sorted(p.name for p in (out / "vbpl").iterdir()) == ["metadata.parquet", "relationships.parquet"]
    assert (out / "build.env").read_text() == f"VBPL_REVISION={REV}\nVBPL_AS_OF=2026-12-05\nVBPL_DATASET={DATASET}\n"
    fetched = json.loads((out / "fetched.json").read_text())
    assert fetched["kg"]["url"] == f"{base}/kg.tar.gz" and len(fetched["vbpl"]["files"]) == 2


def test_an_unsafe_or_incomplete_archive_fails(served, tmp_path, capsys) -> None:
    root, base = served
    _kg_tar(root / "evil.tar.gz", extra={"../evil.parquet": b"x"})
    assert F.main(["--upstream", str(_upstream(tmp_path / "up.json")), "--kg-url", f"{base}/evil.tar.gz",
                   "--out", str(tmp_path / "a"), "--hf-base", base]) == 1
    assert "unsafe path" in capsys.readouterr().err
    _kg_tar(root / "short.tar.gz", drop="changes.parquet")
    assert F.main(["--upstream", str(_upstream(tmp_path / "up.json")), "--kg-url", f"{base}/short.tar.gz",
                   "--out", str(tmp_path / "b"), "--hf-base", base]) == 1
    assert "lacks ['changes.parquet']" in capsys.readouterr().err


def test_a_malformed_report_or_a_missing_url_fails(served, tmp_path, capsys, monkeypatch) -> None:
    root, base = served
    _kg_tar(root / "kg.tar.gz")
    assert F.main(["--upstream", str(_upstream(tmp_path / "up.json", revision="main; rm -rf /")),
                   "--kg-url", f"{base}/kg.tar.gz", "--out", str(tmp_path / "c"), "--hf-base", base]) == 1
    assert "malformed" in capsys.readouterr().err
    monkeypatch.delenv("VILEON_KG_URL", raising=False)
    assert F.main(["--upstream", str(_upstream(tmp_path / "up.json")), "--out", str(tmp_path / "d")]) == 1
    assert "VILEON_KG_URL" in capsys.readouterr().err
