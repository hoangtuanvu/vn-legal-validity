"""The pack side's neighbours of RP-1..RP-5 (the publish guard, `pack diff`, `pack gate`) and of
the security fixes RP-8..RP-14 (D15: a token never follows a redirect to another origin or to plain http, paging links
stay on the endpoint, extraction is bounded by bytes, the schema reader is linear). Synthetic packs from
tests/synth_texts.py and local servers only: no request leaves the machine. Every string below is invented."""

from __future__ import annotations

import gzip
import hashlib
import http.server
import io
import json
import shutil
import tarfile
import threading
from pathlib import Path

import polars as pl
import pytest

from tests.synth_texts import write_group_inputs, write_texts
from tests.test_article_events_pack import ON, _build, _restamp, fake_parse
from tests.test_f3_review_pack_pack import _schema_dag
from tests.test_fetch_inputs import F
from vn_legal_validity import article_events as AE
from vn_legal_validity import distribution as D
from vn_legal_validity import upstream as U
from vn_legal_validity.pack import (
    ARTICLE_FILES_CHECK,
    OPTIONAL_FILES,
    PackError,
    diff_markdown,
    diff_packs,
    gate_packs,
    gate_text,
    read_manifest,
    read_table,
)

INVENTED = "một câu bịa đặt không phải mã"          # invented: text where a code belongs
TOKEN = "invented-token-1111"


@pytest.fixture(scope="module")
def art(tmp_path_factory) -> Path:
    inputs = write_group_inputs(tmp_path_factory.mktemp("ops-inputs"))
    return _build(inputs, tmp_path_factory.mktemp("ops-art"), texts_dir=write_texts(tmp_path_factory.mktemp("ops-t")),
                  parse=fake_parse)


def _copy(pack: Path, tmp_path: Path) -> Path:
    dest = tmp_path / "copy" / pack.name
    shutil.copytree(pack, dest)
    return dest


def _rewrite(pack: Path, table: str, *exprs: pl.Expr) -> None:
    read_table(pack, table).with_columns(*exprs).write_parquet(pack / f"{table}.parquet")
    _restamp(pack)


def _first(column: str, value: object, dtype: pl.DataType | None = None) -> pl.Expr:
    lit = pl.lit(value, dtype=dtype) if dtype is not None else pl.lit(value)
    return pl.when(pl.int_range(pl.len()) == 0).then(lit).otherwise(pl.col(column)).alias(column)


# ---------------------------------------------------------- the guard and the optional columns (docs/design.md §4)
def test_the_guard_accepts_the_optional_columns_of_the_contract(art, tmp_path) -> None:
    pack = _copy(art, tmp_path)
    n = read_table(pack, "article_events").height
    assert n >= 2
    _rewrite(pack, "article_events",
             (pl.int_range(pl.len()) % 2 == 0).alias("narrowed"),
             (pl.int_range(pl.len()) == 1).alias("evidence_only"),
             pl.when(pl.int_range(pl.len()) == 0).then(pl.lit("2021-03-04")).otherwise(pl.lit(None, pl.Utf8))
             .alias("uncertain_from"))
    assert AE.publish_problems(pack, OPTIONAL_FILES) == []


def test_the_guard_accepts_an_optional_column_that_holds_only_nulls(art, tmp_path) -> None:
    pack = _copy(art, tmp_path)
    _rewrite(pack, "article_events", pl.lit(None, pl.Utf8).alias("uncertain_from"),
             pl.lit(None, pl.Boolean).alias("narrowed"))
    assert AE.publish_problems(pack, OPTIONAL_FILES) == []


@pytest.mark.parametrize(("expr", "words"), [
    (lambda: pl.lit("true").alias("narrowed"), "narrowed is String, expected Boolean"),
    (lambda: pl.lit(1).cast(pl.Int64).alias("evidence_only"), "evidence_only is Int64, expected Boolean"),
    (lambda: pl.lit(20210304).alias("uncertain_from"), "uncertain_from is Int32, expected String"),
    (lambda: _first("uncertain_from", INVENTED * 2, pl.Utf8), "uncertain_from holds a value of"),
    (lambda: _first("uncertain_from", INVENTED, pl.Utf8), "value(s) of uncertain_from are not of the form"),
    (lambda: _first("uncertain_from", "04/03/2021", pl.Utf8), "value(s) of uncertain_from are not of the form"),
], ids=["narrowed-text", "evidence-int", "uncertain-int", "uncertain-long", "uncertain-sentence", "uncertain-dmy"])
def test_the_guard_refuses_an_optional_column_of_another_type_or_form(art, tmp_path, expr, words) -> None:
    pack = _copy(art, tmp_path)
    _rewrite(pack, "article_events", pl.lit("2021-03-04").alias("uncertain_from"))     # a valid column first
    _rewrite(pack, "article_events", expr())
    problems = AE.publish_problems(pack, OPTIONAL_FILES)
    assert any(words in p for p in problems), problems
    assert all(INVENTED not in p and "04/03/2021" not in p for p in problems)     # never a value


@pytest.mark.parametrize("damage", ["truncated", "not_parquet"])
def test_the_guard_reports_an_unreadable_parses_file_and_never_raises(art, tmp_path, damage) -> None:
    pack = _copy(art, tmp_path)
    f = pack / "amendment_parses.parquet"
    f.write_bytes(f.read_bytes()[: f.stat().st_size // 2] if damage == "truncated" else b"PAR1 invented")
    _restamp(pack)
    problems = AE.publish_problems(pack, OPTIONAL_FILES)
    assert len(problems) == 1 and problems[0].startswith("amendment_parses.parquet: cannot be read ("), problems


def test_the_guard_reports_documents_it_cannot_read_and_never_raises(art, tmp_path) -> None:
    pack = _copy(art, tmp_path)
    (pack / "documents.parquet").write_bytes(b"invented")
    problems = AE.publish_problems(pack, OPTIONAL_FILES)
    assert problems and problems[-1].startswith("documents.parquet: cannot be read to check")


# ------------------------------------------------------------------------------- `pack diff` (RP-2, RP-4, RP-5)
@pytest.mark.parametrize("spelling", [("true", "false"), ("1", "0"), ("YES", "no"), ("t", " f ")])
def test_diff_reads_text_flags_as_the_index_does(art, tmp_path, spelling) -> None:
    """A text ``attached`` column: true-like spellings true, anything else false, as the index reads it (RP-2)."""
    yes, no = spelling
    pack = _copy(art, tmp_path)
    ev = read_table(pack, "article_events")
    attached = ev["attached"].to_list()
    _rewrite(pack, "article_events", pl.Series("attached", [yes if a else no for a in attached], dtype=pl.Utf8))
    d = diff_packs(art, pack, on=ON)
    assert (d["article_events"]["added"], d["article_events"]["removed"]) == (0, 0)


def test_diff_counts_evidence_only_rows_apart(art, tmp_path) -> None:
    """D10's rows (a change no event links) are never counted among the changes (as the manifest counts them): the
    diff counts them apart, and the gate's bounds see the changes only."""
    pack = _copy(art, tmp_path)
    ev = read_table(pack, "article_events")
    # the builder keeps D10's rows itself (the synthetic texts hold changes no event links): count from what it wrote
    was = ev["evidence_only"].fill_null(False) if "evidence_only" in ev.columns else pl.Series([False] * ev.height)
    n, e = int((~was).sum()), int(was.sum())
    first_change = int((~was).arg_true()[0])
    _rewrite(pack, "article_events", (pl.col("evidence_only").fill_null(False)
                                      | (pl.int_range(pl.len()) == first_change)).alias("evidence_only"))
    d = diff_packs(art, pack, on=ON)
    a = d["article_events"]
    assert (a["old"], a["new"], a["removed"], a["added"]) == (n, n - 1, 1, 0)
    assert a["evidence"] == {"old": e, "new": e + 1, "added": 1, "removed": 0}
    assert "evidence only" in diff_markdown(d)
    plain = diff_packs(art, art, on=ON)["article_events"]
    assert plain["old"] == plain["new"] == n and plain["added"] == plain["removed"] == 0   # changes only, unmoved
    assert "evidence" not in plain or plain["evidence"] == {"old": e, "new": e, "added": 0, "removed": 0}


def test_reports_count_an_unknown_status_as_other(art, tmp_path) -> None:
    pack = _copy(art, tmp_path)
    _rewrite(pack, "amendment_parses", _first("status", INVENTED))
    d = diff_packs(art, pack, on=ON)
    assert d["amendment_parses"]["statuses_new"].get("other") == 1
    assert INVENTED not in json.dumps(d, ensure_ascii=False) and INVENTED not in diff_markdown(d)


def test_diff_refuses_a_base_file_that_differs_from_its_manifest(art, tmp_path) -> None:
    pack = _copy(art, tmp_path)
    ev = read_table(pack, "events")
    ev.head(ev.height - 1).write_parquet(pack / "events.parquet")
    with pytest.raises(PackError, match="events.parquet: checksum differs"):
        diff_packs(pack, art, on=ON)                         # the old pack is verified too


def test_diff_turns_a_read_error_into_one_line_without_a_value(art, tmp_path) -> None:
    """A file that verifies but does not read (a doctored pack re-hashed): PackError naming the error class only."""
    pack = _copy(art, tmp_path)
    f = pack / "events.parquet"
    f.write_bytes(f.read_bytes()[: f.stat().st_size // 2])
    _restamp(pack)
    with pytest.raises(PackError, match=r"^the packs could not be read \(ComputeError\)$|cannot be read"):
        diff_packs(art, pack, on=ON)


# ------------------------------------------------------------------------------------------- `pack gate` (RP-3)
def test_the_gate_runs_the_guard_on_a_good_pack(art) -> None:
    g = gate_packs(art, art, on=ON)
    check = next(c for c in g["checks"] if c["check"] == ARTICLE_FILES_CHECK)
    assert check["passed"] and g["passed"]


def test_the_gate_refuses_an_optional_column_the_guard_refuses_and_says_so_without_a_value(art, tmp_path) -> None:
    pack = _copy(art, tmp_path)
    _rewrite(pack, "article_events", pl.lit(INVENTED).alias("uncertain_from"))
    g = gate_packs(art, pack, on=ON, max_article_removed_share=1.0)
    check = next(c for c in g["checks"] if c["check"] == ARTICLE_FILES_CHECK)
    assert not check["passed"] and not g["passed"] and "uncertain_from" in check["detail"]
    assert INVENTED not in gate_text(g) and INVENTED not in json.dumps(g, ensure_ascii=False, default=str)


def test_the_gate_refuses_one_article_file_without_the_other(art, tmp_path) -> None:
    pack = _copy(art, tmp_path)
    m = read_manifest(pack)
    del m["files"]["amendment_parses.parquet"]
    (pack / "manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=1), encoding="utf-8")
    g = gate_packs(art, pack, on=ON, max_article_removed_share=1.0)
    check = next(c for c in g["checks"] if c["check"] == ARTICLE_FILES_CHECK)
    assert not check["passed"] and "without the other article-level file" in check["detail"]


def test_a_pack_without_article_files_has_no_article_files_check(art, tmp_path, tmp_path_factory) -> None:
    inputs = write_group_inputs(tmp_path_factory.mktemp("ops-plain"))
    plain = _build(inputs, tmp_path / "plain")
    g = gate_packs(plain, plain, on=ON)
    assert ARTICLE_FILES_CHECK not in {c["check"] for c in g["checks"]} and g["passed"]


# ----------------------------------------------------------------------------- credentials on redirects (D15)
@pytest.mark.parametrize(("old", "new", "keeps"), [
    ("https://registry.example/a", "https://registry.example/b", True),
    ("https://registry.example/a", "https://REGISTRY.example:443/b", True),        # the default port, any case
    ("https://registry.example/a", "http://registry.example/b", False),            # plain http: never (RP-9)
    ("https://registry.example/a", "https://registry.example:8443/b", False),      # another port
    ("https://registry.example/a", "https://storage.example/b", False),            # another host
    ("https://registry.example/a", "https://registry.example.evil/b", False),
    ("http://registry.example/a", "http://registry.example/b", False),             # http on the same host too
    ("https://registry.example/a", "https://registry.example:x/b", False),         # a port that is not one
    ("https://user@registry.example/a", "https://registry.example/b", True),       # userinfo is not the origin
])
def test_credentials_stay_on_their_https_origin(old, new, keeps) -> None:
    assert D.keeps_credentials(old, new) is keeps
    assert F.keeps_credentials(old, new) is keeps                    # ci/fetch_inputs.py's own copy agrees


class _Redirector:
    """A local server that redirects /start to ``target`` (an absolute URL, or a path on itself) and records the
    headers each path got."""

    def __init__(self, target: str = "/end") -> None:
        self.received: dict[str, dict[str, str]] = {}
        store = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                store.received[self.path] = {k.lower(): v for k, v in self.headers.items()}
                if self.path == "/start":
                    self.send_response(302)
                    self.send_header("Location", store.target)
                    self.end_headers()
                    return
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"invented bytes")

            def log_message(self, *args) -> None:
                pass

        self.target = target
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def test_the_kg_token_is_dropped_on_a_same_host_redirect_over_plain_http(tmp_path) -> None:
    """Plain http never carries the token along a redirect, even on the same host and port (D15)."""
    srv = _Redirector("/end")
    try:
        F.download(f"{srv.base}/start", tmp_path / "kg.tar.gz", {"PRIVATE-TOKEN": TOKEN})
    finally:
        srv.close()
    assert srv.received["/start"].get("private-token") == TOKEN          # the first request has it
    assert "private-token" not in srv.received["/end"]
    assert (tmp_path / "kg.tar.gz").read_bytes() == b"invented bytes"


def test_the_registry_token_is_dropped_on_a_same_host_redirect_over_plain_http(monkeypatch) -> None:
    srv = _Redirector("/end")
    monkeypatch.setenv(D.PACK_TOKEN_ENV, TOKEN)
    try:
        assert D._get_small(f"{srv.base}/start") == b"invented bytes"
    finally:
        srv.close()
    assert srv.received["/start"].get("private-token") == TOKEN
    assert "private-token" not in srv.received["/end"]


# ------------------------------------------------------------------------------- tree pages (RP-10, RP-11)
@pytest.mark.parametrize(("link", "followed"), [
    ("/api/datasets/a/b/tree/main?cursor=2", True),                                 # relative: the same endpoint
    ("https://huggingface.co/api/datasets/a/b/tree/main?cursor=2", True),
    ("https://huggingface.co:443/api/datasets/a/b/tree/main?cursor=2", False),     # spelled otherwise: refused
    ("http://huggingface.co/api/datasets/a/b/tree/main?cursor=2", False),
    ("https://elsewhere.example/api/datasets/a/b/tree/main", False),
    ("file:///invented/elsewhere.json", False),
])
def test_a_next_page_is_followed_only_on_the_endpoint(monkeypatch, link, followed) -> None:
    monkeypatch.delenv(U.HF_ENDPOINT_ENV, raising=False)
    requested: list[str] = []

    def answer(url: str, timeout: int) -> tuple[list, str | None]:
        requested.append(url)
        return [{"type": "file", "path": f"p{len(requested)}"}], (link if len(requested) == 1 else None)

    monkeypatch.setattr(U, "_get_json", answer)
    if followed:
        assert len(U.hf_tree("a/b", "main")) == 2 and len(requested) == 2
    else:
        with pytest.raises(U.UpstreamError, match="outside"):
            U.hf_tree("a/b", "main")
        assert len(requested) == 1


def test_a_mirror_keeps_its_pages_under_its_own_path(monkeypatch) -> None:
    monkeypatch.setenv(U.HF_ENDPOINT_ENV, "https://mirror.example/hf")
    assert U.on_endpoint("https://mirror.example/hf/api/datasets/a/b/tree/main?cursor=2")
    assert not U.on_endpoint("https://mirror.example/other/api/datasets/a/b/tree/main")
    assert not U.on_endpoint("https://mirror.example/hfx/api")


@pytest.mark.parametrize("entries", [
    [{"type": "file", "path": "documents-00000-of-00001.parquet", "lfs": ["not", "an", "object"]}],
    [{"type": "file", "path": "documents-00000-of-00001.parquet", "lfs": {"oid": 7}}],
    [{"type": "file", "path": "documents-00000-of-00001.parquet"}],
    "not a list",
    ["not an entry"],
], ids=["lfs-list", "oid-int", "no-lfs", "not-a-list", "not-an-entry"])
def test_a_malformed_tree_is_an_unreachable_source(entries) -> None:
    manifest = {"name": "invented", "sources": [{"name": "texts", "dataset": "someone/invented-dataset",
                                                 "revision": "0" * 40,
                                                 "inputs": {"documents-00000-of-00001.parquet": "f" * 64}}]}
    report = U.check(manifest, git=lambda url: {}, hf=lambda dataset, revision: {"sha": "1" * 40},
                     tree=lambda dataset, revision, path="": entries)
    assert report["unreachable"] == ["texts"] and report["sources"][0]["error"]


def test_a_revision_answer_of_an_unexpected_shape_is_an_unreachable_source() -> None:
    manifest = {"name": "invented", "sources": [{"name": "vbpl", "dataset": "someone/invented", "revision": "1" * 40}]}
    report = U.check(manifest, git=lambda url: {}, hf=lambda dataset, revision: {"no": "sha"})
    assert report["unreachable"] == ["vbpl"] and "no commit sha" in report["sources"][0]["error"]


# ------------------------------------------------------------------------------------- extraction (RP-13)
def _archive(path: Path, name: str, members: list[tuple[str, bytes]]) -> None:
    raw = io.BytesIO()
    with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz, tarfile.open(fileobj=gz, mode="w") as tar:
        for member, data in members:
            info = tarfile.TarInfo(f"{name}/{member}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    path.write_bytes(raw.getvalue())


def test_extraction_refuses_a_file_the_manifest_does_not_name_before_writing_it(tmp_path) -> None:
    _archive(tmp_path / "a.tar.gz", "p", [("manifest.json", b"{}"), ("notes.txt", b"invented")])
    with pytest.raises(D.DistributionError, match="does not name"):
        D._safe_extract(tmp_path / "a.tar.gz", tmp_path / "out", "p", expected=frozenset({"manifest.json"}))
    assert not (tmp_path / "out" / "notes.txt").exists()


def test_extraction_stops_at_its_byte_bound_and_takes_exactly_the_bound(tmp_path) -> None:
    _archive(tmp_path / "a.tar.gz", "p", [("manifest.json", b"x" * 600), ("documents.parquet", b"y" * 400)])
    D._safe_extract(tmp_path / "a.tar.gz", tmp_path / "ok", "p", max_bytes=1000)
    assert (tmp_path / "ok" / "documents.parquet").stat().st_size == 400
    with pytest.raises(D.DistributionError, match="more than 999 bytes"):
        D._safe_extract(tmp_path / "a.tar.gz", tmp_path / "over", "p", max_bytes=999)
    assert not (tmp_path / "over" / "documents.parquet").exists()          # refused before it was written


def test_pull_from_a_folder_still_installs_a_real_release(art, tmp_path) -> None:
    D.write_release(art, tmp_path / "release")
    got = D.pull(art.name, base=(tmp_path / "release").as_uri(), packs_dir=tmp_path / "packs")
    assert got.is_dir() and sorted(p.name for p in got.iterdir()) == sorted(["manifest.json",
                                                                             *read_manifest(art)["files"]])


# ----------------------------------------------------------------------------------- the schema reader (RP-14)
@pytest.mark.parametrize("depth", [8, 16, 32])
def test_shared_children_cost_one_read_per_field_up_to_the_allowed_depth(depth) -> None:
    found = D.arrow_schema_metadata(_schema_dag(depth))
    assert len(found) == depth + 1 and {w for w, _ in found} == {f"field f{i}" for i in range(depth + 1)}


def test_a_polars_written_schema_still_reads_and_holds_no_metadata(art) -> None:
    footer = pl.read_parquet_metadata(art / "article_events.parquet")
    assert D.arrow_schema_metadata(footer["ARROW:schema"]) == []


def test_the_schema_walk_is_bounded_in_all() -> None:
    """The total of vector entries walked is bounded (a schema has a few dozen): a crafted wide one is unreadable,
    which the guard reports (fail-closed), never a hang."""
    encoded = _schema_dag(3)
    assert D.arrow_schema_metadata(encoded)
    import vn_legal_validity.distribution as dist

    old = dist.MAX_SCHEMA_ENTRIES
    try:
        dist.MAX_SCHEMA_ENTRIES = 3
        with pytest.raises(ValueError, match="too many entries"):
            D.arrow_schema_metadata(encoded)
    finally:
        dist.MAX_SCHEMA_ENTRIES = old


def test_the_digest_of_a_release_is_its_archive(art, tmp_path) -> None:
    files = D.write_release(art, tmp_path / "r")
    archive, sha = files[0], files[1]
    assert sha.read_text(encoding="utf-8").split()[0] == hashlib.sha256(archive.read_bytes()).hexdigest()


# ------------------------------------------------------------------ the refresh's KG archive (FIX4-OPSMEM-2, D15)
def _kg_archive(path: Path, members: dict[str, bytes]) -> None:
    raw = io.BytesIO()
    with gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz, tarfile.open(fileobj=gz, mode="w") as tar:
        for name, data in members.items():
            info = tarfile.TarInfo(f"kg/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    path.write_bytes(raw.getvalue())


def test_the_kg_archive_unpacks_at_most_its_bound(tmp_path) -> None:
    """ci/fetch_inputs.fetch_kg read every member whole into memory with no bound: a few KB that unpack to GBs filled
    the runner first. Now each member's size counts before it is written, and members stream to disk."""
    small = {"documents.parquet": b"d" * 300, "changes.parquet": b"c" * 300, "articles.parquet": b"a" * 300}
    _kg_archive(tmp_path / "kg.tar.gz", small)
    got = F.fetch_kg((tmp_path / "kg.tar.gz").as_uri(), tmp_path / "ok", max_bytes=900)
    assert got["documents.parquet"] == hashlib.sha256(b"d" * 300).hexdigest()
    assert (tmp_path / "ok" / "articles.parquet").read_bytes() == b"a" * 300
    _kg_archive(tmp_path / "bomb.tar.gz", {**small, "documents.parquet": b"\0" * 5_000_000})
    assert (tmp_path / "bomb.tar.gz").stat().st_size < 100_000
    with pytest.raises(F.FetchError, match="more than 1,000,000 bytes"):
        F.fetch_kg((tmp_path / "bomb.tar.gz").as_uri(), tmp_path / "bomb", max_bytes=1_000_000)
    assert not (tmp_path / "bomb" / "documents.parquet").exists()


@pytest.mark.parametrize("files", [5, ["documents.parquet"], {"documents.parquet": 7}, None],
                         ids=["a-number", "a-list", "a-number-checksum", "missing"])
def test_pull_refuses_a_published_manifest_without_its_file_list(art, tmp_path, files) -> None:
    """A registry's manifest whose `files` is not a mapping of names to checksums: a clear refusal before anything is
    downloaded, never a TypeError."""
    D.write_release(art, tmp_path / "release")
    folder = tmp_path / "release" / art.name
    m = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    m["files"] = files
    (folder / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    with pytest.raises(D.DistributionError, match="does not list its files"):
        D.pull(art.name, base=(tmp_path / "release").as_uri(), packs_dir=tmp_path / "packs")
    assert not (tmp_path / "packs" / art.name).exists()
