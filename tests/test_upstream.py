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
