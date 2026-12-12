"""The scheduled refresh (`ci/run.sh refresh`) end to end, on a Layer-2 `stable` pack (PACK-1, O7), against local
stand-ins only: a pack registry (tests/test_distribution.py), a server laid out like Hugging Face (the revision and
tree APIs, resolve/) and a copy of ViLeOn's git repository with one release tag. `uv` and `python3` are stand-ins
that run this environment's CLI and interpreter; nothing leaves 127.0.0.1. Synthetic inputs and texts only.

Before the fix every due refresh of a Layer-2 stable pack built without --texts and failed the gate; now it fetches
the texts at the revision `pack upstream` pinned (each shard checked against its sha256), keeps the article level,
passes the gate and publishes to `latest` (and, with AUTO_PROMOTE=1, to `stable`).
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import polars as pl
import pytest

from tests.synth_texts import REVISION, SHARDS, write_group_inputs, write_texts
from tests.test_distribution import Registry
from vn_legal_validity import distribution as D
from vn_legal_validity.pack import build_pack, read_manifest, read_table

ROOT = Path(__file__).resolve().parents[1]
VBPL_DS, TEXTS_DS = "th1nhng0/vietnamese-legal-documents", "tmquan/thuvienphapluat-vn-vbpl"
VBPL_OLD, VBPL_NEW, TEXTS_NEW = "1" * 40, "2" * 40, "3" * 40
MODIFIED = "2026-12-05T10:00:00.000Z"
CLI = re.search(r"uv run --frozen (\S+) pack pull", (ROOT / "ci" / "run.sh").read_text(encoding="utf-8"))
BIN = Path(sys.executable).parent

pytestmark = pytest.mark.skipif(shutil.which("bash") is None or shutil.which("git") is None or CLI is None
                                or not (BIN / CLI.group(1)).is_file(),
                                reason="needs bash, git and this environment's CLI next to its interpreter")


class Hub:
    """Hugging Face's layout, as far as the refresh reads it: revision/main and tree/<rev> of the API, and resolve/.
    ``files[(dataset, revision)]`` = {path: bytes}; ``main[dataset]`` = the sha main points to."""

    def __init__(self) -> None:
        self.files: dict[tuple[str, str], dict[str, bytes]] = {}
        self.main: dict[str, str] = {}
        self.kg = b""
        self.requests: list[str] = []
        hub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def _send(self, code: int, body: bytes = b"", kind: str = "application/octet-stream") -> None:
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                hub.requests.append(self.path)
                if self.path == "/kg.tar.gz":
                    return self._send(200, hub.kg)
                if m := re.fullmatch(r"/api/datasets/([\w.-]+/[\w.-]+)/revision/main", self.path):
                    sha = hub.main.get(m[1])
                    body = json.dumps({"sha": sha, "lastModified": MODIFIED}).encode()
                    return self._send(200 if sha else 404, body if sha else b"", "application/json")
                if m := re.fullmatch(r"/api/datasets/([\w.-]+/[\w.-]+)/tree/([0-9a-f]{40})(/.*)?", self.path):
                    import hashlib

                    files = hub.files.get((m[1], m[2]))
                    if files is None:
                        return self._send(404)
                    entries = [{"type": "file", "path": p, "size": len(b), "oid": "e" * 40,
                                **({"lfs": {"oid": hashlib.sha256(b).hexdigest(), "size": len(b), "pointerSize": 134}}
                                   if p.endswith(".parquet") else {})} for p, b in files.items()]
                    return self._send(200, json.dumps(entries).encode(), "application/json")
                if m := re.fullmatch(r"/datasets/([\w.-]+/[\w.-]+)/resolve/([0-9a-f]{40})/(.+)", self.path):
                    body = hub.files.get((m[1], m[2]), {}).get(m[3])
                    return self._send(200, body) if body is not None else self._send(404)
                return self._send(404)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _kg_archive(kg: Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        files = {f"kg/{p.name}": p.read_bytes() for p in sorted(kg.glob("*.parquet"))}
        files["kg/release.json"] = json.dumps({"version": "2.0.0", "as_of": "2026-11-08"}).encode()
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _git_repo(where: Path, env: dict[str, str]) -> Path:
    """A copy of ViLeOn's repository: one commit, the release tag v2.0.0 (the stable pack's version)."""
    where.mkdir(parents=True)
    for args in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "release"], ["tag", "v2.0.0"]):
        subprocess.run(["git", *args], cwd=where, env=env, check=True, capture_output=True)
    return where


def _stand_ins(bin_dir: Path) -> None:
    bin_dir.mkdir(parents=True)
    (bin_dir / "uv").write_text(f"""#!/usr/bin/env bash
# a stand-in for uv: `uv sync` does nothing, `uv run [--frozen] CMD ARGS` runs CMD from the test's environment
set -euo pipefail
case "${{1:-}}" in
  sync) exit 0 ;;
  run) shift; if [ "${{1:-}}" = "--frozen" ]; then shift; fi; cmd="$1"; shift; exec "{BIN}/$cmd" "$@" ;;
  *) echo "uv stand-in: $*" >&2; exit 2 ;;
esac
""", encoding="utf-8")
    (bin_dir / "python3").write_text(f'#!/usr/bin/env bash\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    for f in ("uv", "python3"):
        (bin_dir / f).chmod(0o755)


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A Layer-2 stable pack on a local registry, the upstream stand-ins, and a checkout holding ci/."""
    for var in ("VN_LEGAL_VALIDITY_PACK_TOKEN", "VN_LEGAL_VALIDITY_GITLAB_TOKEN", "CI_JOB_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    kg, vb = write_group_inputs(tmp_path / "inputs")
    texts = write_texts(tmp_path / "texts")                     # a snapshot folder named by REVISION
    stable = build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision=VBPL_OLD, vbpl_as_of=MODIFIED[:10],
                        texts_dir=texts, out_dir=tmp_path / "built", count_on="2026-12-09")
    assert read_manifest(stable)["sources"][-1]["revision"] == REVISION
    registry, hub = Registry(), Hub()
    D.publish(stable, base=registry.base, channel="stable")
    hub.kg = _kg_archive(kg)
    hub.files[(VBPL_DS, VBPL_NEW)] = {f"data/{f.name}": f.read_bytes() for f in vb.glob("*.parquet")}
    hub.main = {VBPL_DS: VBPL_NEW, TEXTS_DS: TEXTS_NEW}
    # a texts commit that touched the card only: the shards are byte for byte the stable pack's
    hub.files[(TEXTS_DS, TEXTS_NEW)] = {"README.md": b"card", **{n: (texts / n).read_bytes() for n in SHARDS}}
    checkout = tmp_path / "checkout"
    (checkout / "ci").mkdir(parents=True)
    for f in ("run.sh", "fetch_inputs.py"):
        shutil.copy2(ROOT / "ci" / f, checkout / "ci" / f)
    gitconfig = tmp_path / "gitconfig"
    gitconfig.write_text("", encoding="utf-8")
    git_env = {**os.environ, "GIT_CONFIG_GLOBAL": str(gitconfig), "GIT_CONFIG_NOSYSTEM": "1",
               "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
               "GIT_COMMITTER_EMAIL": "t@example.invalid"}
    vileon = _git_repo(tmp_path / "ViLeOn", git_env)
    _stand_ins(tmp_path / "bin")
    env = {**git_env, "PATH": f"{tmp_path / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}",
           "VN_LEGAL_VALIDITY_PACK_URL": registry.base, "VILEON_KG_URL": f"{hub.base}/kg.tar.gz",
           "HF_ENDPOINT": hub.base, "VBPL_HF_BASE": hub.base, "VN_LEGAL_VALIDITY_VILEON_GIT": str(vileon),
           "VN_LEGAL_VALIDITY_PACKS": str(tmp_path / "packs-cache"), "TEXTS_CACHE_DIR": str(tmp_path / "texts-cache")}
    for var in ("VN_LEGAL_VALIDITY_PACK", "VN_LEGAL_VALIDITY_PACK_TOKEN", "VN_LEGAL_VALIDITY_GITLAB_TOKEN", "CI_JOB_TOKEN",
                "AUTO_PROMOTE"):
        env.pop(var, None)
    yield {"stable": stable, "registry": registry, "hub": hub, "checkout": checkout, "env": env, "texts": texts}
    registry.close()
    hub.close()


def _refresh(w: dict, **extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(w["checkout"] / "ci" / "run.sh"), "refresh"], cwd=w["checkout"],
                          env={**w["env"], **extra}, capture_output=True, text=True, timeout=600)


def _index(registry: Registry) -> dict:
    return json.loads(registry.files[registry.path(D.INDEX_NAME, D.INDEX_FILE)])


def test_a_due_refresh_of_a_layer2_stable_pack_keeps_the_article_level_and_publishes(world) -> None:
    w = world
    r = _refresh(w)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    art = w["checkout"] / "artifacts"
    up = json.loads((art / "upstream.json").read_text())
    texts = next(s for s in up["sources"] if s["name"] == "texts")
    assert up["rebuild_due"] and not texts["rebuild_due"] and texts["latest"]["changed_shards"] == 0
    gate = json.loads((art / "gate.json").read_text())
    checks = {c["check"]: c for c in gate["checks"]}
    assert gate["passed"] and checks["article level"]["passed"]
    assert checks["article events removed"]["detail"].startswith("0 of ")
    assert checks["parsed pairs lost"]["detail"].startswith("0 of ")
    new = w["checkout"] / (art / "built.txt").read_text().strip().splitlines()[-1]       # relative to the checkout
    m = read_manifest(new)
    assert new.name.endswith(f"+art-{TEXTS_NEW[:7]}") and {"article_events.parquet", "amendment_parses.parquet"} \
        <= set(m["files"])
    t = next(s for s in m["sources"] if s["name"] == "texts")
    assert t["revision"] == TEXTS_NEW and t["inputs"] == read_manifest(w["stable"])["sources"][-1]["inputs"]
    cols = ["acting_doc_id", "affected_doc_id", "article_no", "clause", "point", "op", "effective_date"]
    assert read_table(new, "article_events", cols).sort(cols).equals(
        read_table(w["stable"], "article_events", cols).sort(cols))          # the same article level, rebuilt
    assert _index(w["registry"])["channels"] == {"stable": w["stable"].name, "latest": new.name}
    fetched = [p for p in w["hub"].requests if TEXTS_DS in p and "/resolve/" in p]
    assert sorted(fetched) == sorted(f"/datasets/{TEXTS_DS}/resolve/{TEXTS_NEW}/{n}" for n in SHARDS)
    assert "diff.md" in os.listdir(art) and "Article events:" in (art / "diff.md").read_text()

    # the next due refresh takes every shard from the cache: nothing is downloaded twice
    w["hub"].requests.clear()
    w["hub"].main[VBPL_DS] = VBPL_NEW[:-1] + "f"
    w["hub"].files[(VBPL_DS, VBPL_NEW[:-1] + "f")] = w["hub"].files[(VBPL_DS, VBPL_NEW)]
    again = _refresh(w)
    assert again.returncode == 1 and "already published" in again.stderr     # same pack name: immutable, refused
    assert not [p for p in w["hub"].requests if TEXTS_DS in p and "/resolve/" in p]


def test_auto_promote_moves_stable_to_the_layer2_rebuild(world) -> None:
    r = _refresh(world, AUTO_PROMOTE="1", AUTO_ALLOW_DRIFT_WARNINGS="1")
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    idx = _index(world["registry"])
    assert idx["channels"]["stable"] == idx["channels"]["latest"] != world["stable"].name
    assert idx["history"][-1]["by"] == "auto-promote"


def test_nothing_is_fetched_when_only_the_texts_card_changed(world) -> None:
    w = world
    w["hub"].main[VBPL_DS] = VBPL_OLD                          # vbpl.vn unchanged; the texts commit is the card's
    w["hub"].files[(VBPL_DS, VBPL_OLD)] = w["hub"].files[(VBPL_DS, VBPL_NEW)]
    r = _refresh(w)
    assert r.returncode == 0 and "up to date" in r.stdout, r.stdout + r.stderr
    assert not [p for p in w["hub"].requests if "/resolve/" in p or p == "/kg.tar.gz"]
    assert _index(w["registry"])["channels"] == {"stable": w["stable"].name}


def test_a_changed_shard_is_fetched_at_its_revision_and_the_gate_judges_the_change(world) -> None:
    w = world
    shard = SHARDS[0]
    df = pl.read_parquet(w["texts"] / shard)
    changed = io.BytesIO()
    df.filter(pl.col("id") != df["id"][0]).write_parquet(changed)     # one text withdrawn upstream
    w["hub"].files[(TEXTS_DS, TEXTS_NEW)][shard] = changed.getvalue()
    r = _refresh(w)
    up = json.loads((w["checkout"] / "artifacts" / "upstream.json").read_text())
    texts = next(s for s in up["sources"] if s["name"] == "texts")
    assert texts["rebuild_due"] and texts["latest"]["changed_shards"] == 1
    gate = json.loads((w["checkout"] / "artifacts" / "gate.json").read_text())
    checks = {c["check"]: c for c in gate["checks"]}
    assert checks["article level"]["passed"]                     # kept: the refresh never drops the article level
    # one withdrawn text is a large share of this small world's article level (4 of 18 events, 1 of 11 parsed
    # pairs): the gate stops it and a person reviews, nothing is published
    assert r.returncode == 1 and "a person reviews" in r.stderr, r.stdout[-2000:] + r.stderr[-2000:]
    assert {c["check"] for c in gate["checks"] if not c["passed"]} == {"article events removed", "parsed pairs lost"}
    assert gate["diff"]["article_events"]["removed"] == 4 and gate["diff"]["amendment_parses"]["parsed_lost"] == 1
    assert _index(w["registry"])["channels"] == {"stable": w["stable"].name}
