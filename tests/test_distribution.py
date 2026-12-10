"""pack publish / pull / verify against a local registry (tests/test_distribution.py): no external network."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import shutil
import tarfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

import pytest

from vn_legal_validity import distribution as D
from vn_legal_validity.cli import main
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import build_pack, read_manifest, verify

TOKEN = "glpat-test-0123456789"


class Registry:
    """A tiny generic-package registry: PUT stores, GET serves; it records every request's headers."""

    def __init__(self, require_token: str | None = None) -> None:
        self.files: dict[str, bytes] = {}
        self.redirects: dict[str, str] = {}
        self.requests: list[tuple[str, str, dict[str, str]]] = []
        self.require_token = require_token
        store = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def _deny(self) -> bool:
                if store.require_token and self.headers.get("PRIVATE-TOKEN") != store.require_token:
                    self.send_response(401)
                    self.end_headers()
                    return True
                return False

            def do_GET(self) -> None:
                store.requests.append(("GET", self.path, dict(self.headers)))
                if self.path in store.redirects:
                    self.send_response(302)
                    self.send_header("Location", store.redirects[self.path])
                    self.end_headers()
                    return
                body = store.files.get(self.path)
                if body is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_PUT(self) -> None:
                store.requests.append(("PUT", self.path, dict(self.headers)))
                if self._deny():
                    return
                n = int(self.headers.get("Content-Length") or 0)
                store.files[self.path] = self.rfile.read(n)
                self.send_response(201)
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.origin = f"http://127.0.0.1:{self.server.server_port}"
        self.base = self.origin + "/api/v4/projects/1/packages/generic/vn-legal-validity-pack"

    def path(self, name: str, file: str) -> str:
        return urlsplit(D.file_url(self.base, name, file)).path

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def registry():
    r = Registry()
    yield r
    r.close()


@pytest.fixture
def token(monkeypatch) -> str:
    monkeypatch.setenv(D.TOKEN_ENV, TOKEN)
    monkeypatch.delenv("CI_JOB_TOKEN", raising=False)
    return TOKEN


def _leftovers(packs: Path) -> list[str]:
    return sorted(p.name for p in packs.iterdir()) if packs.exists() else []


def test_publish_then_pull_round_trip_sends_the_token_only_as_a_header(fused_pack, registry, token, tmp_path,
                                                                        capsys) -> None:
    urls = D.publish(fused_pack, base=registry.base)
    name = read_manifest(fused_pack)["name"]
    assert [u.rsplit("/", 1)[1] for u in urls] == [f"{D.quote_name(name)}.tar.gz", f"{D.quote_name(name)}.tar.gz.sha256",
                                                  "manifest.json"]
    puts = [h for method, _, h in registry.requests if method == "PUT"]
    assert len(puts) == 3 and all({k.lower(): v for k, v in h.items()}.get("private-token") == token for h in puts)
    packs = tmp_path / "packs"
    installed = D.pull(name, base=registry.base, packs_dir=packs)
    assert installed == packs / name and verify(installed) == []
    assert ValidityIndex.load(installed).info()["documents"] > 0
    assert _leftovers(packs) == [name]                       # no temp folder left behind
    out = capsys.readouterr()
    assert token not in out.out + out.err


def test_the_archive_is_deterministic(fused_pack, tmp_path) -> None:
    a, da = D.make_archive(fused_pack, tmp_path / "a")
    b, db = D.make_archive(fused_pack, tmp_path / "b")
    assert da == db and a.read_bytes() == b.read_bytes()


def test_a_published_pack_is_immutable(fused_pack, registry, token) -> None:
    D.publish(fused_pack, base=registry.base)
    with pytest.raises(D.DistributionError, match="already published"):
        D.publish(fused_pack, base=registry.base)


def test_a_pack_with_evidence_is_never_published(inputs, registry, token, tmp_path) -> None:
    kg, vb = inputs
    p = build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", out_dir=tmp_path, evidence=True,
                   count_on="2026-12-09")
    with pytest.raises(D.DistributionError, match="evidence"):
        D.publish(p, base=registry.base)
    assert not [r for r in registry.requests if r[0] == "PUT"]


def test_a_changed_pack_is_not_published(fused_pack, registry, token, tmp_path) -> None:
    p = tmp_path / "changed"
    shutil.copytree(fused_pack, p)
    with open(p / "documents.parquet", "ab") as f:
        f.write(b"x")
    with pytest.raises(D.DistributionError, match="checksum"):
        D.publish(p, base=registry.base)


def test_a_rejected_token_fails_without_showing_it(fused_pack, token, capsys) -> None:
    r = Registry(require_token="something-else")
    try:
        with pytest.raises(D.DistributionError, match="HTTP 401") as e:
            D.publish(fused_pack, base=r.base)
        assert token not in str(e.value)
        assert main(["pack", "publish", str(fused_pack), "--url", r.base]) == 1
        out = capsys.readouterr()
        assert "HTTP 401" in out.err and token not in out.out + out.err
    finally:
        r.close()


def test_a_corrupted_archive_is_refused_and_nothing_is_installed(fused_pack, registry, token, tmp_path) -> None:
    D.publish(fused_pack, base=registry.base)
    name = read_manifest(fused_pack)["name"]
    key = registry.path(name, D.archive_name(name))
    data = bytearray(registry.files[key])
    data[len(data) // 2] ^= 0xFF
    registry.files[key] = bytes(data)
    packs = tmp_path / "packs"
    with pytest.raises(D.DistributionError, match="sha256"):
        D.pull(name, base=registry.base, packs_dir=packs)
    assert _leftovers(packs) == []


def _serve_archive(registry: Registry, name: str, manifest: bytes, members: list[tuple[tarfile.TarInfo, bytes]]):
    raw = io.BytesIO()
    with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz, tarfile.open(fileobj=gz, mode="w") as tar:
        for info, body in members:
            tar.addfile(info, io.BytesIO(body) if body is not None else None)
    blob = raw.getvalue()
    digest = hashlib.sha256(blob).hexdigest()
    registry.files[registry.path(name, D.archive_name(name))] = blob
    registry.files[registry.path(name, D.archive_name(name) + ".sha256")] = f"{digest}  {D.archive_name(name)}\n".encode()
    registry.files[registry.path(name, "manifest.json")] = manifest


def _file(name: str, body: bytes) -> tuple[tarfile.TarInfo, bytes]:
    info = tarfile.TarInfo(name)
    info.size = len(body)
    return info, body


def test_path_traversal_and_links_in_the_archive_are_refused(fused_pack, registry, tmp_path) -> None:
    name = read_manifest(fused_pack)["name"]
    manifest = (fused_pack / "manifest.json").read_bytes()
    packs = tmp_path / "area" / "packs"
    _serve_archive(registry, name, manifest, [_file(f"{name}/manifest.json", manifest), _file("../evil.txt", b"x")])
    with pytest.raises(D.DistributionError, match="unsafe"):
        D.pull(name, base=registry.base, packs_dir=packs)
    assert not (tmp_path / "area" / "evil.txt").exists() and _leftovers(packs) == []
    link = tarfile.TarInfo(f"{name}/documents.parquet")
    link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
    _serve_archive(registry, name, manifest, [_file(f"{name}/manifest.json", manifest), (link, None)])
    with pytest.raises(D.DistributionError, match="link"):
        D.pull(name, base=registry.base, packs_dir=packs)
    assert _leftovers(packs) == []


def test_a_file_that_differs_from_the_manifest_is_refused(fused_pack, registry, tmp_path) -> None:
    name = read_manifest(fused_pack)["name"]
    manifest = (fused_pack / "manifest.json").read_bytes()
    members = [_file(f"{name}/manifest.json", manifest)]
    for f in json.loads(manifest)["files"]:
        body = (fused_pack / f).read_bytes()
        members.append(_file(f"{name}/{f}", body + (b"tampered" if f == "events.parquet" else b"")))
    _serve_archive(registry, name, manifest, members)
    with pytest.raises(D.DistributionError, match="events.parquet"):
        D.pull(name, base=registry.base, packs_dir=tmp_path / "packs")


def test_a_redirect_to_another_origin_does_not_carry_the_token(fused_pack, registry, token, tmp_path) -> None:
    D.publish(fused_pack, base=registry.base)
    name = read_manifest(fused_pack)["name"]
    storage = Registry()
    try:
        key = registry.path(name, D.archive_name(name))
        storage.files["/blob"] = registry.files[key]
        registry.redirects[key] = storage.origin + "/blob"
        assert D.pull(name, base=registry.base, packs_dir=tmp_path / "packs").is_dir()
        (_, _, headers), = [r for r in storage.requests if r[1] == "/blob"]
        assert "PRIVATE-TOKEN" not in {k.upper() for k in headers} and TOKEN not in headers.values()
    finally:
        storage.close()


def test_an_unsupported_format_or_another_name_is_refused_before_download(fused_pack, registry, tmp_path) -> None:
    name = read_manifest(fused_pack)["name"]
    m = json.loads((fused_pack / "manifest.json").read_text(encoding="utf-8"))
    registry.files[registry.path(name, "manifest.json")] = json.dumps({**m, "format_version": 99}).encode()
    with pytest.raises(D.DistributionError, match="format_version 99"):
        D.pull(name, base=registry.base, packs_dir=tmp_path / "packs")
    registry.files[registry.path(name, "manifest.json")] = json.dumps({**m, "name": "other"}).encode()
    with pytest.raises(D.DistributionError, match="names 'other'"):
        D.pull(name, base=registry.base, packs_dir=tmp_path / "packs")
    assert not [r for r in registry.requests if r[1].endswith(".tar.gz")]


def test_pulling_an_installed_pack_is_a_no_op_and_force_replaces_it(fused_pack, registry, token, tmp_path) -> None:
    D.publish(fused_pack, base=registry.base)
    name = read_manifest(fused_pack)["name"]
    packs = tmp_path / "packs"
    first = D.pull(name, base=registry.base, packs_dir=packs)
    n = len(registry.requests)
    assert D.pull(name, base=registry.base, packs_dir=packs) == first
    assert not [r for r in registry.requests[n:] if r[1].endswith(".tar.gz")]   # nothing downloaded again
    (first / "documents.parquet").write_bytes(b"broken")
    with pytest.raises(D.DistributionError, match="--force"):
        D.pull(name, base=registry.base, packs_dir=packs)
    assert verify(D.pull(name, base=registry.base, packs_dir=packs, force=True)) == []
    assert _leftovers(packs) == [name]


def test_an_archive_over_the_size_limit_is_refused(fused_pack, registry, token, tmp_path) -> None:
    D.publish(fused_pack, base=registry.base)
    name = read_manifest(fused_pack)["name"]
    with pytest.raises(D.DistributionError, match="larger than"):
        D.pull(name, base=registry.base, packs_dir=tmp_path / "packs", max_bytes=1000)


def test_cli_pull_publish_verify(fused_pack, registry, token, tmp_path, capsys) -> None:
    assert main(["pack", "publish", str(fused_pack), "--url", registry.base]) == 0
    name = read_manifest(fused_pack)["name"]
    packs = tmp_path / "packs"
    assert main(["pack", "pull", name, "--url", registry.base, "--packs-dir", str(packs)]) == 0
    assert main(["pack", "verify", str(packs / name)]) == 0
    (packs / name / "articles.parquet").write_bytes(b"broken")
    assert main(["pack", "verify", str(packs / name)]) == 1
    out = capsys.readouterr()
    assert "articles.parquet" in out.out + out.err and token not in out.out + out.err


def test_a_pack_with_an_adopters_metadata_is_never_published(fused_pack, registry, token, tmp_path) -> None:
    """An adopter's own validity metadata (format 2) stays with that adopter."""
    import json
    import shutil

    from vn_legal_validity import distribution as D

    pack = tmp_path / fused_pack.name
    shutil.copytree(fused_pack, pack)
    manifest = json.loads((pack / "manifest.json").read_text(encoding="utf-8"))
    manifest["format_version"] = 2
    (pack / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(D.DistributionError, match="adopter's own validity metadata"):
        D.publish(pack, base=registry.base)


def test_the_helm_token_name_is_accepted(monkeypatch) -> None:
    """The Helm init container sets VN_LEGAL_VALIDITY_PACK_TOKEN; it is sent as a header like the others."""
    from vn_legal_validity import distribution as D

    for env in ("VN_LEGAL_VALIDITY_GITLAB_TOKEN", "CI_JOB_TOKEN"):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setenv("VN_LEGAL_VALIDITY_PACK_TOKEN", "x" * 24)
    assert D._auth() == {"PRIVATE-TOKEN": "x" * 24}


def test_archive_writes_what_publish_uploads_and_pull_installs_it_from_a_folder(fused_pack, registry, tmp_path) -> None:
    name = read_manifest(fused_pack)["name"]
    files = D.write_release(fused_pack, tmp_path / "rel")
    assert [f.name for f in files] == [f"{name}.tar.gz", f"{name}.tar.gz.sha256", "manifest.json"]
    assert all(f.parent == tmp_path / "rel" / name for f in files)
    assert sorted(p.name for p in (tmp_path / "rel").iterdir()) == [name]          # no temp folder left behind
    D.publish(fused_pack, base=registry.base)                                        # the bytes a registry gets
    for f in files:
        assert registry.files[registry.path(name, f.name)] == f.read_bytes()
    installed = D.pull(name, base=(tmp_path / "rel").as_uri(), packs_dir=tmp_path / "packs")
    assert verify(installed) == [] and ValidityIndex.load(installed).info()["documents"] > 0
    with pytest.raises(D.DistributionError, match="never changes"):
        D.write_release(fused_pack, tmp_path / "rel")


def test_pulling_a_name_a_folder_does_not_hold_says_not_found(tmp_path) -> None:
    (tmp_path / "rel").mkdir()
    with pytest.raises(D.DistributionError, match="not found"):
        D.pull("vileon-0.0.0", base=(tmp_path / "rel").as_uri(), packs_dir=tmp_path / "packs")
    assert not (tmp_path / "packs").exists()


def test_archive_refuses_what_publish_refuses(inputs, tmp_path) -> None:
    kg, vb = inputs
    p = build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", out_dir=tmp_path / "ev", evidence=True,
                   count_on="2026-12-09")
    with pytest.raises(D.DistributionError, match="evidence"):
        D.write_release(p, tmp_path / "rel")
    assert not (tmp_path / "rel").exists()


def test_cli_archive_then_pull_from_the_folder(fused_pack, tmp_path, capsys) -> None:
    name = read_manifest(fused_pack)["name"]
    rel, packs = tmp_path / "rel", tmp_path / "packs"
    assert main(["pack", "archive", str(fused_pack), "--out", str(rel)]) == 0
    printed = capsys.readouterr().out.split()
    assert [Path(x).name for x in printed] == [f"{name}.tar.gz", f"{name}.tar.gz.sha256", "manifest.json"]
    assert main(["pack", "pull", name, "--url", rel.as_uri(), "--packs-dir", str(packs)]) == 0
    assert verify(packs / name) == []
    assert main(["pack", "archive", str(fused_pack), "--out", str(rel)]) == 1
