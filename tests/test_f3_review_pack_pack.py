"""Findings of the pack review on the pack side: the publish guard, `pack diff` and `pack gate` on damaged packs,
the manifest's determinism, the downloads' tokens and the upstream check. Each test reproduces one finding and is a
strict xfail until it is fixed. Synthetic packs only (tests/synth_texts.py); every string below is invented."""

from __future__ import annotations

import base64
import contextlib
import gzip
import hashlib
import http.server
import io
import json
import shutil
import struct
import tarfile
import threading
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import polars as pl
import pytest

from tests.synth_texts import write_group_inputs, write_texts
from tests.test_article_events_pack import ON, _build, _restamp, fake_parse
from tests.test_fetch_inputs import F
from vn_legal_validity import article_events as AE
from vn_legal_validity import distribution as D
from vn_legal_validity import upstream as U
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import (
    OPTIONAL_FILES,
    PackError,
    diff_markdown,
    diff_packs,
    gate_packs,
    gate_text,
    read_manifest,
    read_table,
    verify,
)

INVENTED = "Điều 9 bị bãi bỏ theo văn bản mẫu số 7/2031/NĐ-CP"      # invented: a sentence where a code belongs
TOKEN = "invented-token-0000"


@pytest.fixture(scope="module")
def art(tmp_path_factory) -> Path:
    inputs = write_group_inputs(tmp_path_factory.mktemp("rp-inputs"))
    return _build(inputs, tmp_path_factory.mktemp("rp-art"), texts_dir=write_texts(tmp_path_factory.mktemp("rp-t")),
                  parse=fake_parse)


def _copy(pack: Path, tmp_path: Path) -> Path:
    dest = tmp_path / "copy" / pack.name
    shutil.copytree(pack, dest)
    return dest


def _first(column: str, value: str) -> pl.Expr:
    """``column`` with its first row replaced by ``value``."""
    return pl.when(pl.int_range(pl.len()) == 0).then(pl.lit(value)).otherwise(pl.col(column)).alias(column)


# --------------------------------------------------------------------------------- the publish guard (RP-1)
@pytest.mark.parametrize("damage", ["truncated", "not_parquet"])
def test_an_unreadable_article_file_is_refused_with_the_guards_message(art, tmp_path, damage) -> None:
    pack = _copy(art, tmp_path)
    f = pack / "article_events.parquet"
    f.write_bytes(f.read_bytes()[: f.stat().st_size // 2] if damage == "truncated" else b"not parquet")
    _restamp(pack)
    assert verify(pack) == []           # the checksums match: only the guard reads the file
    with pytest.raises(D.DistributionError, match=r"article_events\.parquet"):
        D.write_release(pack, tmp_path / "release")
    assert not (tmp_path / "release" / pack.name).exists()


# ------------------------------------------------------------------------------------ `pack diff` (RP-2, RP-5)
def test_diff_reads_a_text_attached_column_as_the_index_does(art, tmp_path) -> None:
    pack = _copy(art, tmp_path)
    ev = read_table(pack, "article_events")
    ev.with_columns(pl.col("attached").cast(pl.Utf8).str.to_lowercase()).write_parquet(pack / "article_events.parquet")
    _restamp(pack)
    assert ValidityIndex.load(pack).article_level          # the reader takes the spellings
    d = diff_packs(art, pack, on=ON)
    assert (d["article_events"]["added"], d["article_events"]["removed"]) == (0, 0)


def test_diff_refuses_an_article_file_that_differs_from_its_manifest(art, tmp_path) -> None:
    pack = _copy(art, tmp_path)
    ev = read_table(pack, "article_events")
    ev.head(ev.height - 1).write_parquet(pack / "article_events.parquet")       # the manifest is not restamped
    assert verify(pack) == ["article_events.parquet: checksum differs from the manifest"]
    with pytest.raises(PackError, match="checksum"):
        diff_packs(art, pack, on=ON)


# ------------------------------------------------------------------------------------- `pack gate` (RP-3, RP-4)
@pytest.mark.parametrize(("table", "change"), [
    ("article_events", lambda: pl.lit(INVENTED).alias("note")),
    ("article_events", lambda: _first("method", INVENTED)),
    ("amendment_parses", lambda: _first("method", INVENTED)),
], ids=["column-outside-the-contract", "events-method-text", "parses-method-text"])
def test_the_gate_refuses_article_files_the_publish_guard_refuses(art, tmp_path, table, change) -> None:
    pack = _copy(art, tmp_path)
    read_table(pack, table).with_columns(change()).write_parquet(pack / f"{table}.parquet")
    _restamp(pack)
    assert AE.publish_problems(pack, OPTIONAL_FILES)                    # the guard refuses the pack ...
    g = gate_packs(art, pack, on=ON, max_article_removed_share=1.0, max_parsed_lost_share=1.0)
    assert not g["passed"]                                              # ... and so should the gate


def test_reports_never_echo_an_article_value_of_no_known_form(art, tmp_path) -> None:
    pack = _copy(art, tmp_path)
    read_table(pack, "article_events").with_columns(_first("op", INVENTED)).write_parquet(
        pack / "article_events.parquet")
    _restamp(pack)
    d = diff_packs(art, pack, on=ON)
    g = gate_packs(art, pack, on=ON, max_article_removed_share=1.0)
    for report in (diff_markdown(d), json.dumps(d, ensure_ascii=False), gate_text(g),
                   json.dumps(g, ensure_ascii=False, default=str)):
        assert INVENTED not in report


# ------------------------------------------------------------------------------------------ determinism (RP-6)
class _Clock:
    """A monotonic clock whose every reading is ``step`` seconds after the last: a run of that length."""

    def __init__(self, step: float) -> None:
        self.now, self.step = 0.0, step

    def monotonic(self) -> float:
        self.now += self.step
        return self.now


def test_two_builds_of_the_same_inputs_differ_only_in_built_at(tmp_path, monkeypatch) -> None:
    inputs, texts = write_group_inputs(tmp_path / "in"), write_texts(tmp_path / "t")
    manifests = []
    for step in (1.0, 2.0):                         # two runs of the article step that took different times
        monkeypatch.setattr(AE, "time", _Clock(step))
        m = read_manifest(_build(inputs, tmp_path / f"out-{step}", texts_dir=texts, parse=fake_parse))
        m.pop("built_at")
        manifests.append(m)
    assert manifests[0] == manifests[1]


# ------------------------------------------------------------------------------------------- tokens (RP-8, RP-9)
@contextlib.contextmanager
def _two_origins() -> Iterator[tuple[str, dict[str, dict[str, str]]]]:
    """Two local servers (two origins: two ports): the first redirects every GET to the second, which answers and
    records the headers it got, by path. Yields (the first's base URL, those headers)."""
    received: dict[str, dict[str, str]] = {}

    class Second(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            received[self.path] = {k.lower(): v for k, v in self.headers.items()}
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"invented bytes")

        def log_message(self, *args) -> None:
            pass

    second = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Second)

    class First(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{second.server_port}{self.path}")
            self.end_headers()

        def log_message(self, *args) -> None:
            pass

    first = http.server.ThreadingHTTPServer(("127.0.0.1", 0), First)
    for s in (first, second):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        yield f"http://127.0.0.1:{first.server_port}", received
    finally:
        for s in (first, second):
            s.shutdown()
            s.server_close()


def test_the_kg_token_never_follows_a_redirect_to_another_origin(tmp_path) -> None:
    with _two_origins() as (base, received):
        F.download(f"{base}/kg.tar.gz", tmp_path / "kg.tar.gz", {"PRIVATE-TOKEN": TOKEN})
    assert received["/kg.tar.gz"].get("user-agent") == "vn-legal-validity-ci"      # the download did go there
    assert "private-token" not in received["/kg.tar.gz"]


def test_the_registry_token_never_rides_a_redirect_to_plain_http() -> None:
    req = urllib.request.Request("https://registry.example/p/x.tar.gz", headers={"PRIVATE-TOKEN": TOKEN})
    new = D._SameOriginAuth().redirect_request(req, None, 302, "Found", {}, "http://registry.example/p/x.tar.gz")
    assert new is not None and not new.has_header("Private-token")


# --------------------------------------------------------------------------------- `pack upstream` (RP-10, RP-11)
def test_tree_pages_stay_on_the_endpoint(monkeypatch) -> None:
    requested: list[str] = []

    def answer(url: str, timeout: int) -> tuple[list, str | None]:
        requested.append(url)
        return [], ("file:///invented/elsewhere.json" if len(requested) == 1 else None)

    monkeypatch.setattr(U, "_get_json", answer)
    with contextlib.suppress(U.UpstreamError):
        U.hf_tree("someone/invented-dataset", "0" * 40)
    assert all(u.startswith(U.hf_endpoint() + "/") for u in requested), requested


def test_a_malformed_tree_entry_is_reported_never_raised() -> None:
    manifest = {"name": "invented", "sources": [{"name": "texts", "dataset": "someone/invented-dataset",
                                                 "revision": "0" * 40,
                                                 "inputs": {"documents-00000-of-00001.parquet": "f" * 64}}]}
    report = U.check(manifest, git=lambda url: {}, hf=lambda dataset, revision: {"sha": "1" * 40},
                     tree=lambda dataset, revision, path="": [
                         {"type": "file", "path": "documents-00000-of-00001.parquet", "lfs": "not an object"}])
    assert report["unreachable"] == ["texts"]


# --------------------------------------------------------------------------------------- extraction size (RP-13)
def test_pull_never_unpacks_more_than_it_may_download(art, tmp_path, monkeypatch) -> None:
    release = tmp_path / "release"
    D.write_release(art, release)
    folder = release / art.name
    archive = folder / f"{art.name}.tar.gz"
    raw = io.BytesIO()
    with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz, tarfile.open(fileobj=gz, mode="w") as tar:
        for name, data in (("manifest.json", (folder / "manifest.json").read_bytes()),
                           ("documents.parquet", b"\0" * 5_000_000)):        # 5 MB that compress to a few KB
            info = tarfile.TarInfo(f"{art.name}/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    archive.write_bytes(raw.getvalue())
    (folder / f"{archive.name}.sha256").write_text(f"{hashlib.sha256(raw.getvalue()).hexdigest()}  {archive.name}\n",
                                                  encoding="utf-8")
    assert archive.stat().st_size < 100_000
    unpacked = [0]
    real_copy = shutil.copyfileobj

    def counting(src, dst, length=0):
        data = src.read()
        unpacked[0] += len(data)
        dst.write(data)

    monkeypatch.setattr(D.shutil, "copyfileobj", counting)
    with pytest.raises(D.DistributionError):
        D.pull(art.name, base=release.as_uri(), packs_dir=tmp_path / "pulled", max_bytes=1_000_000)
    monkeypatch.setattr(D.shutil, "copyfileobj", real_copy)
    assert unpacked[0] <= 1_000_000


# ------------------------------------------------------------------------------- the Arrow schema reader (RP-14)
def _schema_dag(depth: int) -> str:
    """An Arrow IPC schema message as parquet stores it (base64), crafted: fields F0..F<depth>, each but the last
    listing the next one twice as its children (flatbuffer vectors may share a table), each with one metadata key."""
    buf = bytearray(4)                                   # the root offset, set below

    def align() -> None:
        while len(buf) % 4:
            buf.append(0)

    def table(nfields: int) -> tuple[int, int]:
        align()
        vt = len(buf)
        buf.extend(struct.pack("<HH", 4 + 2 * nfields, 4 + 4 * nfields) + b"\0\0" * nfields)
        align()
        t = len(buf)
        buf.extend(struct.pack("<i", t - vt) + b"\0" * (4 * nfields))
        return vt, t

    def slot(vt: int, t: int, n: int) -> int:
        struct.pack_into("<H", buf, vt + 4 + 2 * n, 4 + 4 * n)
        return t + 4 + 4 * n

    def point(at: int, target: int) -> None:
        struct.pack_into("<I", buf, at, target - at)

    def string(s: str) -> int:
        align()
        at = len(buf)
        buf.extend(struct.pack("<I", len(s)) + s.encode() + b"\0")
        return at

    def vector(n: int) -> tuple[int, list[int]]:
        align()
        at = len(buf)
        buf.extend(struct.pack("<I", n) + b"\0" * (4 * n))
        return at, [at + 4 + 4 * i for i in range(n)]

    mvt, m = table(5)
    point(0, m)
    struct.pack_into("<B", buf, slot(mvt, m, 1), 1)                 # the header is a Schema
    header = slot(mvt, m, 2)
    svt, schema = table(3)
    point(header, schema)
    fields = slot(svt, schema, 1)
    v, pending = vector(1)
    point(fields, v)
    for i in range(depth + 1):
        fvt, f = table(7)
        for at in pending:
            point(at, f)
        name, kvs = slot(fvt, f, 0), slot(fvt, f, 6)
        point(name, string(f"f{i}"))
        kv_vector, (kv,) = vector(1)
        point(kvs, kv_vector)
        kvt_vt, kvt = table(2)
        point(kv, kvt)
        point(slot(kvt_vt, kvt, 0), string("k"))
        if i < depth:
            children = slot(fvt, f, 5)
            cv, pending = vector(2)
            point(children, cv)
    return base64.b64encode(b"\xff\xff\xff\xff" + struct.pack("<i", len(buf)) + bytes(buf)).decode()


def test_a_schema_whose_fields_share_their_children_is_read_once_per_field() -> None:
    found = D.arrow_schema_metadata(_schema_dag(16))
    assert len(found) <= 17


# ------------------------------------------------------------------------------------------ the pack name (RP-12)
def test_an_upper_case_texts_revision_is_recorded_as_its_snapshot_folder_spells_it(tmp_path) -> None:
    rev = "abcdef0123456789abcdef0123456789abcdef01"
    snapshot = tmp_path / rev
    snapshot.mkdir()
    assert AE.texts_revision(snapshot, rev.upper()) == rev
