"""ci/fetch_inputs.py (E6): the scheduled refresh's downloads, against a local server laid out like Hugging Face."""

from __future__ import annotations

import hashlib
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


GETS: list[str] = []          # the paths the local server was asked for, in order


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass

    def do_GET(self) -> None:
        GETS.append(self.path)
        super().do_GET()


@pytest.fixture
def served(tmp_path):
    GETS.clear()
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
    assert (out / "build.env").read_text() == (f"VBPL_REVISION={REV}\nVBPL_AS_OF=2026-12-05\nVBPL_DATASET={DATASET}\n"
                                               "TEXTS_REVISION=\nTEXTS_DATASET=\n")    # no texts source: Layer 1
    assert not (out / "texts").exists()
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


# ------------------------------------------------------------------- the texts of a Layer-2 pack (PACK-1)
TEXTS_DS = "tmquan/thuvienphapluat-vn-vbpl"
TEXTS_REV = "9" * 40


def _texts(root: Path, rev: str = TEXTS_REV, folder: str = "") -> dict[str, str]:
    """Two invented shards served like Hugging Face's resolve/ (at the top, or in ``folder``); {path: sha256}."""
    from tests.synth_texts import SHARDS, write_texts

    src = write_texts(root / "src")
    where = root / "www" / "datasets" / TEXTS_DS / "resolve" / rev / folder
    where.mkdir(parents=True)
    out = {}
    for name in SHARDS:
        data = (src / name).read_bytes()
        (where / name).write_bytes(data)
        out[f"{folder}{name}"] = hashlib.sha256(data).hexdigest()
    return out


def _layer2(path: Path, shards: dict[str, str], revision: str = TEXTS_REV) -> Path:
    report = json.loads(_upstream(path).read_text(encoding="utf-8"))
    report["sources"].append({"name": "texts", "current": {"dataset": TEXTS_DS, "revision": "0" * 40, "shards": 2},
                              "latest": {"revision": revision, "last_modified": None, "shards": shards,
                                         "changed_shards": 0}, "rebuild_due": False})
    path.write_text(json.dumps(report), encoding="utf-8")
    return path


def _run(base: str, report: Path, out: Path, *extra: str) -> int:
    return F.main(["--upstream", str(report), "--kg-url", f"{base}/kg.tar.gz", "--out", str(out), "--hf-base", base,
                   *extra])


@pytest.mark.parametrize("folder", ["", "data/"])
def test_a_layer2_pack_gets_its_texts_at_the_pinned_revision_each_shard_checked(served, tmp_path, folder) -> None:
    root, base = served
    _kg_tar(root / "kg.tar.gz")
    shards = _texts(tmp_path, folder=folder)
    out = tmp_path / "inputs"
    assert _run(base, _layer2(tmp_path / "up.json", shards), out) == 0
    got = out / "texts" / TEXTS_REV
    assert sorted(p.name for p in got.iterdir()) == sorted(p.rsplit("/", 1)[-1] for p in shards)
    for path, sha in shards.items():
        assert hashlib.sha256((got / path.rsplit("/", 1)[-1]).read_bytes()).hexdigest() == sha
    env = (out / "build.env").read_text()
    assert f"TEXTS_REVISION={TEXTS_REV}\n" in env and f"TEXTS_DATASET={TEXTS_DS}\n" in env
    fetched = json.loads((out / "fetched.json").read_text())
    assert fetched["texts"]["revision"] == TEXTS_REV and fetched["texts"]["downloaded"] == 2
    assert all(f"/resolve/{TEXTS_REV}/" in p for p in GETS if TEXTS_DS in p)      # pinned: never main


def test_a_shard_that_differs_from_its_sha256_stops_the_fetch(served, tmp_path, capsys) -> None:
    root, base = served
    _kg_tar(root / "kg.tar.gz")
    shards = _texts(tmp_path)
    first = next(iter(shards))
    shards[first] = "f" * 64                                      # the tree said another file
    out = tmp_path / "inputs"
    assert _run(base, _layer2(tmp_path / "up.json", shards), out) == 1
    assert "differs from the tree's" in capsys.readouterr().err
    assert not (out / "build.env").exists()                         # nothing for the build to source
    assert not any(p.name.endswith(".part") for p in (out / "texts" / TEXTS_REV).iterdir())


@pytest.mark.parametrize(("change", "words"), [
    (lambda e: e["latest"].update(revision="main"), "texts revision or dataset is malformed"),
    (lambda e: e["latest"].update(revision="9999999"), "texts revision or dataset is malformed"),
    (lambda e: e["current"].update(dataset="../../etc"), "texts revision or dataset is malformed"),
    (lambda e: e["latest"].pop("shards"), "lists no texts shards"),
    (lambda e: e["latest"]["shards"].update({"../evil.parquet": "0" * 64}), "shards are malformed"),
    (lambda e: e["latest"]["shards"].update({"documents-00000-of-00002.parquet": "not-a-sha"}), "shards are malformed"),
    (lambda e: e["latest"]["shards"].pop("documents-00001-of-00002.parquet"), "incomplete set"),
])
def test_a_texts_entry_that_is_not_safe_to_fetch_stops_before_any_download(served, tmp_path, capsys, change,
                                                                          words) -> None:
    root, base = served
    _kg_tar(root / "kg.tar.gz")
    report = _layer2(tmp_path / "up.json", _texts(tmp_path))
    data = json.loads(report.read_text())
    change(data["sources"][-1])
    report.write_text(json.dumps(data), encoding="utf-8")
    out = tmp_path / "inputs"
    assert _run(base, report, out) == 1
    assert words in capsys.readouterr().err
    assert GETS == [] and not out.exists()                           # checked before anything is downloaded


def test_the_texts_cache_spares_the_downloads_and_heals_a_damaged_entry(served, tmp_path) -> None:
    root, base = served
    _kg_tar(root / "kg.tar.gz")
    shards = _texts(tmp_path)
    report, cache = _layer2(tmp_path / "up.json", shards), tmp_path / "cache"
    assert _run(base, report, tmp_path / "a", "--texts-cache", str(cache)) == 0
    assert sorted(p.name for p in cache.iterdir()) == sorted(f"{sha}.parquet" for sha in shards.values())
    GETS.clear()
    assert _run(base, report, tmp_path / "b", "--texts-cache", str(cache)) == 0
    assert not any(TEXTS_DS in p for p in GETS)                      # every shard from the cache, checked
    assert json.loads((tmp_path / "b" / "fetched.json").read_text())["texts"]["downloaded"] == 0
    damaged = cache / f"{next(iter(shards.values()))}.parquet"
    damaged.write_bytes(b"not the shard")
    assert _run(base, report, tmp_path / "c", "--texts-cache", str(cache)) == 0
    assert json.loads((tmp_path / "c" / "fetched.json").read_text())["texts"]["downloaded"] == 1
    assert hashlib.sha256(damaged.read_bytes()).hexdigest() == next(iter(shards.values()))
