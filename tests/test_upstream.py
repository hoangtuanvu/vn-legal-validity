"""pack upstream (E1): is ViLeOn or vbpl.vn newer than the pack? Fetchers are mocked: no network."""

from __future__ import annotations

import json

import pytest

from tests.synth import write_inputs
from vn_legal_validity import upstream as U
from vn_legal_validity.cli import main
from vn_legal_validity.pack import build_pack, read_manifest

C1, C2, TAGOBJ, HEAD = "1" * 40, "2" * 40, "a" * 40, "f" * 40
VBPL_REV = "8977887f17be2defae4c5171d55562e1cde7d695"
REFS = {"HEAD": HEAD, "refs/heads/main": HEAD, "refs/tags/v1.0.0": C1, "refs/tags/v2.0": TAGOBJ,
        "refs/tags/v2.0^{}": C2, "refs/tags/site-2026": "e" * 40}


def _manifest(version="2.0.0", revision=VBPL_REV, commit=None) -> dict:
    v = {"name": "vileon", "version": version, **({"commit": commit} if commit else {})}
    return {"name": "p", "sources": [v, {"name": "vbpl", "dataset": U.VBPL_DATASET, "revision": revision},
                                     {"name": "metadata", "dataset": "adopter.csv"}]}


def test_the_latest_release_is_the_highest_version_tag_and_its_commit() -> None:
    assert U.latest_release(REFS) == {"tag": "v2.0", "version": "2.0.0", "commit": C2}
    assert U.latest_release({"HEAD": HEAD}) is None
    assert U.version_tuple("v2.0") == U.version_tuple("2.0.0") < U.version_tuple("2.0.1")


def test_up_to_date_and_rebuild_due() -> None:
    def hf(dataset, revision="main"):
        return {"sha": VBPL_REV, "last_modified": "2026-08-08T00:00:00.000Z"}

    up = U.check(_manifest(), git=lambda url: REFS, hf=hf)
    assert not up["rebuild_due"] and up["unreachable"] == []
    assert [r["rebuild_due"] for r in up["sources"]] == [False, False, False]
    assert up["sources"][2]["note"].startswith("not checked")
    older = U.check(_manifest(version="1.0.0", revision="8977887"), git=lambda url: REFS,
                    hf=lambda d, r="main": {"sha": "9" * 40, "last_modified": None})
    assert older["rebuild_due"] and [r["rebuild_due"] for r in older["sources"][:2]] == [True, True]
    assert U.check(_manifest(revision=None), git=lambda url: REFS, hf=hf)["sources"][1]["rebuild_due"]


def test_an_unreachable_upstream_is_reported_not_fatal() -> None:
    def broken(url):
        raise U.UpstreamError("git ls-remote: no answer within 30 s")

    up = U.check(_manifest(), git=broken, hf=lambda d, r="main": {"sha": VBPL_REV, "last_modified": None})
    assert up["unreachable"] == ["vileon"] and not up["rebuild_due"]
    assert "unreachable" in U.text(up) and "could not check: vileon" in U.text(up)


def test_git_refs_parses_ls_remote_and_peels_tags(monkeypatch) -> None:
    out = f"{HEAD}\tHEAD\n{TAGOBJ}\trefs/tags/v2.0\n{C2}\trefs/tags/v2.0^{{}}\n"

    class Done:
        stdout = out

    monkeypatch.setattr(U.subprocess, "run", lambda *a, **k: Done())
    assert U.git_refs() == {"HEAD": HEAD, "refs/tags/v2.0": C2}


def test_cli_json_and_exit_codes(tmp_path, monkeypatch, capsys) -> None:
    kg, vb = write_inputs(tmp_path / "in")
    (kg / "release.json").write_text(json.dumps({"version": "2.0.0", "as_of": "2026-11-08", "commit": C2}),
                                     encoding="utf-8")
    assert main(["pack", "build", "--vileon", str(kg), "--vbpl", str(vb), "--vbpl-revision", VBPL_REV,
                 "--out", str(tmp_path / "packs"), "--count-on", "2026-12-09"]) == 0
    pack = capsys.readouterr().out.strip().splitlines()[-1]
    m = read_manifest(pack)
    assert m["sources"][0]["commit"] == C2 and m["sources"][0]["version"] == "2.0.0"
    monkeypatch.setattr(U, "git_refs", lambda url=U.VILEON_GIT, timeout=30: REFS)
    monkeypatch.setattr(U, "hf_revision", lambda dataset, revision="main", timeout=20: {"sha": VBPL_REV,
                                                                                        "last_modified": None})
    assert main(["pack", "upstream", pack, "--json"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["rebuild_due"] is False and report["sources"][0]["current"]["commit"] == C2

    def unreachable(dataset, revision="main", timeout=20):
        raise U.UpstreamError("GET …: HTTP 503")

    monkeypatch.setattr(U, "hf_revision", unreachable)
    assert main(["pack", "upstream", pack]) == 3
    assert "vbpl: built from 8977887f17be" in capsys.readouterr().out


@pytest.mark.parametrize("answer", [{"sha": "not-a-sha"}, ["x"]])
def test_a_malformed_hf_answer_is_an_upstream_error(monkeypatch, answer) -> None:
    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n):
            return json.dumps(answer).encode()

    monkeypatch.setattr(U.urllib.request, "urlopen", lambda req, timeout: Resp())
    with pytest.raises(U.UpstreamError, match="no commit sha"):
        U.hf_revision()


def test_build_records_the_commit_given_on_the_command_line(inputs, tmp_path) -> None:
    kg, vb = inputs
    p = build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", out_dir=tmp_path, count_on="2026-12-09",
                   vileon_commit=C1)
    assert read_manifest(p)["sources"][0]["commit"] == C1


TEXTS_REV = "705ade585384108ded5fc30f40a06fe110bdff22"
SHARD_SHA = {f"documents-0000{i}-of-00003.parquet": f"{i}" * 64 for i in range(3)}


def _tree(shards: dict[str, str] | None = None, folder: str = "", calls: list | None = None):
    """A stand-in for the Hugging Face tree API: the card, a folder of embeddings and the shards (in ``folder``)."""
    shards = SHARD_SHA if shards is None else shards

    def tree(dataset, revision, path=""):
        if calls is not None:
            calls.append((dataset, revision, path))
        files = [{"type": "file", "path": f"{folder}{n}", "size": 10, "oid": "a" * 40,
                  "lfs": {"oid": sha, "size": 10, "pointerSize": 134}} for n, sha in shards.items()]
        top = [{"type": "file", "path": "README.md", "size": 5, "oid": "b" * 40},
               {"type": "directory", "path": "embeddings", "size": 0, "oid": "c" * 40}]
        if folder:
            return top + [{"type": "directory", "path": "data", "size": 0, "oid": "d" * 40}] if not path else files
        return top + files
    return tree


def _texts_manifest(revision=TEXTS_REV, inputs=SHARD_SHA) -> dict:
    return {"name": "p", "sources": [{"name": "texts", "dataset": U.TEXTS_DATASET, "revision": revision,
                                      **({"inputs": dict(inputs)} if inputs is not None else {})}]}


def test_the_texts_dataset_of_an_article_level_pack_is_checked_like_vbpl() -> None:
    asked, listed = [], []

    def hf(dataset, revision="main"):
        asked.append(dataset)
        return {"sha": TEXTS_REV, "last_modified": None}

    up = U.check(_texts_manifest(), git=lambda url: REFS, hf=hf, tree=_tree(calls=listed))
    assert asked == [U.TEXTS_DATASET] and not up["rebuild_due"] and listed == [(U.TEXTS_DATASET, TEXTS_REV, "")]
    assert "note" not in up["sources"][0] and "texts: built from 705ade585384" in U.text(up)
    assert up["sources"][0]["latest"]["shards"] == SHARD_SHA          # what ci/fetch_inputs.py downloads and checks
    changed = dict(SHARD_SHA, **{"documents-00001-of-00003.parquet": "f" * 64})
    newer = U.check(_texts_manifest(), git=lambda url: REFS, hf=lambda d, r="main": {"sha": "9" * 40,
                                                                                      "last_modified": None},
                    tree=_tree(changed))
    assert newer["rebuild_due"] and newer["sources"][0]["rebuild_due"]
    assert newer["sources"][0]["latest"]["changed_shards"] == 1 and "3 shards, 1 changed" in U.text(newer)


def test_a_texts_commit_that_changes_no_shard_is_not_a_rebuild() -> None:
    """PACK-1: any commit to the texts dataset (its card, an embeddings folder) made a 2.8 GB rebuild due; only a
    documents shard that differs from the pack's does now."""
    up = U.check(_texts_manifest(), git=lambda url: REFS, hf=lambda d, r="main": {"sha": "9" * 40,
                                                                                   "last_modified": None},
                 tree=_tree())
    src = up["sources"][0]
    assert not up["rebuild_due"] and src["latest"]["revision"] == "9" * 40 and src["latest"]["changed_shards"] == 0
    assert "3 shards, none changed: up to date" in U.text(up)
    in_data = U.check(_texts_manifest(), git=lambda url: REFS, hf=lambda d, r="main": {"sha": "9" * 40,
                                                                                        "last_modified": None},
                      tree=_tree(folder="data/"))
    assert not in_data["rebuild_due"]
    assert list(in_data["sources"][0]["latest"]["shards"]) == [f"data/{n}" for n in SHARD_SHA]
    removed = dict(SHARD_SHA)
    removed.pop("documents-00002-of-00003.parquet")
    two = {f"documents-0000{i}-of-00002.parquet": f"{i}" * 64 for i in range(2)}      # re-sharded: different names
    assert U.check(_texts_manifest(), git=lambda url: REFS, hf=lambda d, r="main": {"sha": "9" * 40,
                                                                                     "last_modified": None},
                   tree=_tree(two))["rebuild_due"]


def test_a_pack_without_recorded_shards_compares_the_revision() -> None:
    hf = lambda d, r="main": {"sha": TEXTS_REV, "last_modified": None}      # noqa: E731
    assert not U.check(_texts_manifest(inputs=None), git=lambda url: REFS, hf=hf, tree=_tree())["rebuild_due"]
    assert U.check(_texts_manifest(revision="9" * 40, inputs=None), git=lambda url: REFS, hf=hf,
                   tree=_tree())["rebuild_due"]


@pytest.mark.parametrize(("shards", "words"), [
    ({}, "no documents-*.parquet shards"),
    ({"documents-00000-of-00003.parquet": "0" * 64}, "an incomplete set of shards"),
    ({"documents-00000-of-00001.parquet": "not-a-sha256"}, "has no sha256"),
])
def test_a_texts_tree_that_cannot_be_checked_is_unreachable_not_up_to_date(shards, words) -> None:
    up = U.check(_texts_manifest(), git=lambda url: REFS, hf=lambda d, r="main": {"sha": "9" * 40,
                                                                                   "last_modified": None},
                 tree=_tree(shards))
    assert up["unreachable"] == ["texts"] and words in up["sources"][0]["error"]


@pytest.mark.parametrize("revision", ["7", "705ade", "main", "", "unknown", "7O5ade5"])
def test_a_revision_too_short_or_symbolic_never_pins_vbpl_or_texts(revision) -> None:
    sha = TEXTS_REV
    m = {"name": "p", "sources": [{"name": "vbpl", "dataset": U.VBPL_DATASET, "revision": revision},
                                  {"name": "texts", "dataset": U.TEXTS_DATASET, "revision": revision}]}
    up = U.check(m, git=lambda url: REFS, hf=lambda d, r="main": {"sha": sha, "last_modified": None}, tree=_tree())
    assert [r["rebuild_due"] for r in up["sources"]] == [True, True]
    assert not U.check({"name": "p", "sources": [{"name": "vbpl", "revision": "705ade5"}]}, git=lambda url: REFS,
                       hf=lambda d, r="main": {"sha": sha, "last_modified": None})["rebuild_due"]


def test_the_tree_api_is_read_page_by_page_from_the_endpoint_hf_endpoint_names(monkeypatch) -> None:
    pages = {"/api/datasets/o/d/tree/" + "9" * 40: ([{"type": "file", "path": "a"}],
                                                    '<http://mirror.invalid/page2>; rel="next"'),
             "/page2": ([{"type": "file", "path": "b"}], None)}
    seen = []

    class Resp:
        def __init__(self, url):
            from urllib.parse import urlsplit

            self.body, link = pages[urlsplit(url).path]
            self.headers = {"Link": link} if link else {}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n):
            return json.dumps(self.body).encode()

    def urlopen(req, timeout):
        seen.append(req.full_url)
        return Resp(req.full_url)

    monkeypatch.setenv(U.HF_ENDPOINT_ENV, "http://mirror.invalid/")
    monkeypatch.setattr(U.urllib.request, "urlopen", urlopen)
    assert [e["path"] for e in U.hf_tree("o/d", "9" * 40)] == ["a", "b"]
    assert seen == ["http://mirror.invalid/api/datasets/o/d/tree/" + "9" * 40, "http://mirror.invalid/page2"]


def test_the_vileon_repository_may_be_a_copy(monkeypatch) -> None:
    got = []

    class Done:
        stdout = f"{HEAD}\tHEAD\n"

    def run(cmd, **kw):
        got.append(cmd)
        return Done()

    monkeypatch.setattr(U.subprocess, "run", run)
    monkeypatch.setenv(U.VILEON_GIT_ENV, "/srv/mirror/ViLeOn.git")
    U.git_refs()
    monkeypatch.delenv(U.VILEON_GIT_ENV)
    U.git_refs()
    assert [c[-1] for c in got] == ["/srv/mirror/ViLeOn.git", U.VILEON_GIT]


@pytest.mark.parametrize(("pages", "words"), [
    ([({"not": "a list"}, None)], "not a list of entries"),
    # endless pages on the endpoint itself (a next link elsewhere is refused at once: RP-10)
    ([([], f"{U.HF_ENDPOINT}/api/datasets/o/d/tree/again")] * (U.MAX_TREE_PAGES + 1), "more than"),
])
def test_a_tree_answer_that_is_not_a_listing_is_an_upstream_error(monkeypatch, pages, words) -> None:
    answers = iter(pages)
    monkeypatch.setattr(U, "_get_json", lambda url, timeout: next(answers))
    with pytest.raises(U.UpstreamError, match=words):
        U.hf_tree("o/d", "9" * 40)
