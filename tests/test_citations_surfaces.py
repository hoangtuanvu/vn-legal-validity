"""How the surfaces show and take citations (CLI check/state/resolve/changes, the MCP and LangChain texts, the REST
service): SEM-23, CONS-5, CONS-6, CONS-11, CONS-12 and their neighbours, and the fused reading through the CLI.

The synthetic world of tests/synth_articles.py: Nghị định 803/2024/NĐ-CP (C803) repeals Điều 6 of Nghị định
801/2019/NĐ-CP (A801, articles 1-12) from 2025-01-01, and C803 is known article by article.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from tests.fakes import FakeIndex
from tests.synth_articles import world_index, write_article_pack
from vn_legal_validity.adapters._common import describe_report
from vn_legal_validity.adapters.langchain import stale_note
from vn_legal_validity.cli import main

ON = "2025-06-01"
A = "Nghị định 801/2019/NĐ-CP"
EVENTS = [("C803", "A801", "amended", "2025-01-01")]
CHANGES = [("C803", "A801", "6", None, None, "repealed", "2025-01-01", "52")]
PARSES = [("C803", "A801", "parsed", 1)]


@pytest.fixture(scope="module")
def fused(fused_pack):
    return world_index(fused_pack, events=EVENTS, changes=CHANGES, parses=PARSES)


@pytest.fixture(scope="module")
def vileon(fused_pack):
    return world_index(fused_pack, profile="vileon", events=EVENTS, changes=CHANGES, parses=PARSES)


@pytest.fixture(scope="module")
def pack(fused_pack, tmp_path_factory) -> Path:
    return write_article_pack(fused_pack, tmp_path_factory.mktemp("surfaces") / "pack", events=EVENTS,
                              changes=CHANGES, parses=PARSES)


# ------------------------------------------------------------------------- SEM-23: how a cited provision is named
def test_profile_vileon_names_the_article_alone_as_v03_and_the_fused_profiles_the_path(fused, vileon) -> None:
    text = f"Theo khoản 2 Điều 6 {A}, quy định như sau."
    fused_report, vileon_report = fused.check_answer(text, ON), vileon.check_answer(text, ON)
    assert f"- khoản 2 Điều 6 {A}: điều, khoản này đã bị bãi bỏ" in describe_report(fused_report, fused)
    assert f"- Điều 6 {A}: còn hiệu lực" in describe_report(vileon_report, vileon)
    label = fused_report.citations[0].validity.label
    assert f"- khoản 2 Điều 6 {label}: " in (stale_note(fused_report) or "")       # the provision first (DOC-12 f)
    assert f"- {label} Điều 6: " in (stale_note(fused_report, units=False) or "")


def test_an_index_that_does_not_say_its_profile_names_the_path(fused) -> None:
    class Other:                     # a third-party index: no ``fused`` attribute
        def repair_prompt(self, report):
            return None

    report = fused.check_answer(f"Theo khoản 2 Điều 6 {A}.", ON)
    assert f"- khoản 2 Điều 6 {A}: " in describe_report(report, Other())


def test_check_prints_the_path_in_the_fused_profiles_and_the_article_in_profile_vileon(pack, monkeypatch,
                                                                                         capsys) -> None:
    answer = f"Theo khoản 2 Điều 6 {A}, quy định như sau."
    monkeypatch.setattr("sys.stdin", io.StringIO(answer))
    assert main(["check", "--pack", str(pack), "--on", ON]) == 1
    assert capsys.readouterr().out.splitlines()[0] == f"article_repealed   khoản 2 Điều 6 {A}"
    monkeypatch.setattr("sys.stdin", io.StringIO(answer))
    assert main(["check", "--pack", str(pack), "--profile", "vileon", "--on", ON]) == 0
    assert capsys.readouterr().out.splitlines()[0] == f"ok                 Điều 6 {A}"


# ----------------------------------------------------------------------------- the fused reading through the CLI
@pytest.mark.parametrize("answer", [
    f"Theo Điều 6 khoản 2 {A}, quy định như sau.", "THEO ĐIỀU 6 NGHỊ ĐỊNH 801/2019/NĐ-CP.",
    f"Theo {A} (Điều 6), quy định như sau.", f"Theo Ðiều 6 {A}.", f"Theo các Điều 5, 6 và 7 {A}.",
    f"Theo từ Điều 5 đến Điều 7 {A}.", "Theo Điều 6 Nghị định 801/2019/NÐ-CP.",
])
def test_check_reads_the_fused_forms_in_the_fused_profiles_only(pack, answer, monkeypatch, capsys) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(answer))
    assert main(["check", "--pack", str(pack), "--on", ON, "--json"]) == 1
    flags = [c["flag"] for c in json.loads(capsys.readouterr().out)["report"]["citations"]]
    assert "article_repealed" in flags
    monkeypatch.setattr("sys.stdin", io.StringIO(answer))
    main(["check", "--pack", str(pack), "--profile", "vileon", "--on", ON, "--json"])
    report = json.loads(capsys.readouterr().out)["report"]
    assert not any(c["flag"].startswith("article_") for c in report["citations"])       # D4: no article level


def test_check_articles_only_reads_the_fused_forms_too(pack, monkeypatch, capsys) -> None:
    monkeypatch.setattr("sys.stdin", io.StringIO(f"Theo Điều 5 và 6 {A}, và {A}."))
    assert main(["check", "--pack", str(pack), "--on", ON, "--articles-only", "--json"]) == 1
    cits = json.loads(capsys.readouterr().out)["report"]["citations"]
    assert [(c["article"], c["flag"]) for c in cits] == [("5", "ok"), ("6", "article_repealed")]


def test_state_reads_a_provision_written_article_first(pack, capsys) -> None:
    assert main(["state", f"Điều 6 khoản 2 {A}", "--pack", str(pack), "--on", ON, "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["resolution"]["doc_id"] == "A801" and out["article"]["clause"] == "2"
    assert out["article"]["state"] == "repealed"
    assert main(["resolve", "Ðiều 6 Nghị định 801/2019/NÐ-CP", "--pack", str(pack)]) == 0
    assert capsys.readouterr().out.startswith("A801\t")


# ------------------------------------------------------------------------------------------ CONS-5, CONS-6
@pytest.mark.parametrize("dates", [["--since", "2025-01-01", "--until", "31/02/2025"], ["--since", ""],
                                   ["--since", "2025-13-01", "--format", "csv"]])
def test_changes_refuses_an_unreadable_date_with_one_line(fused_pack, dates, capsys) -> None:
    assert main(["changes", *dates, "--pack", str(fused_pack)]) == 2
    err = capsys.readouterr().err
    assert "không hợp lệ" in err and "Traceback" not in err and len(err.strip().splitlines()) == 1


def test_changes_with_readable_dates_still_lists_the_events(fused_pack, capsys) -> None:
    assert main(["changes", "--since", "1/1/2019", "--until", "2026-12-09", "--pack", str(fused_pack)]) == 0
    assert isinstance(json.loads(capsys.readouterr().out), list)


@pytest.mark.parametrize("args", [["state", "45/2019/QH14", "--json"], ["resolve", "45/2019/QH14", "--json"],
                                  ["state", "Điều 6 Nghị định 801/2019/NĐ-CP"]])
def test_state_and_resolve_exit_2_without_a_pack(args, tmp_path, capsys) -> None:
    assert main([*args, "--pack", str(tmp_path / "none")]) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and "no pack" in captured.err


def test_state_and_resolve_keep_exit_1_for_a_reference_that_does_not_resolve(fused_pack, capsys) -> None:
    assert main(["state", "99/2099/NĐ-CP", "--pack", str(fused_pack)]) == 1
    assert main(["resolve", "99/2099/NĐ-CP", "--pack", str(fused_pack)]) == 1
    assert "not resolved" in capsys.readouterr().out


# ------------------------------------------------------------------------------- the REST service: CONS-11, CONS-12
@pytest.fixture(scope="module")
def client(fused):
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from vn_legal_validity.adapters.server import create_app

    return TestClient(create_app(fused))


@pytest.mark.parametrize(("params", "unit"), [
    ({"ref": f"Điều 6 {A}", "clause": "2"}, ("6", "2", None)),                 # the clause of the ref's article
    ({"ref": f"khoản 3 Điều 6 {A}", "clause": "2"}, ("6", "2", None)),         # replaces the ref's own clause
    ({"ref": f"điểm a khoản 3 Điều 6 {A}", "clause": "2"}, ("6", "2", None)),  # ... and point
    ({"ref": f"khoản 3 Điều 6 {A}"}, ("6", "3", None)),
    ({"ref": A, "article": "6", "clause": "2", "point": "a"}, ("6", "2", "a")),
    ({"ref": f"Điều 7 {A}", "article": "6"}, ("6", None, None)),
    ({"ref": f"Điều 6 khoản 2 {A}"}, ("6", "2", None)),                         # article first (SEM-16)
    ({"doc_id": "A801", "article": "6", "point": "a"}, ("6", None, "a")),
])
def test_state_reads_the_unit_from_the_parameters_and_the_reference(client, params, unit) -> None:
    r = client.get("/v1/state", params={**params, "on": ON})
    assert r.status_code == 200, r.json()
    art = r.json()["article"]
    assert (art["article"], art["clause"], art["point"]) == unit and art["state"] == "repealed"


@pytest.mark.parametrize("params", [{"doc_id": "A801", "clause": "2"}, {"doc_id": "A801", "point": "a"},
                                    {"ref": A, "clause": "2"}, {"ref": A, "point": "a"},
                                    {"ref": "99/2099/NĐ-CP", "clause": "2"}, {"doc_id": "NO-SUCH", "clause": "2"}])
def test_state_refuses_a_clause_or_point_without_an_article(client, params) -> None:
    r = client.get("/v1/state", params={**params, "on": ON})
    assert r.status_code == 400 and "need an article" in r.json()["detail"]


def test_every_error_answer_is_documented_with_its_body(client) -> None:
    spec = client.app.openapi()
    error = spec["components"]["schemas"]["ErrorModel"]
    assert error["required"] == ["detail"] and error["properties"]["detail"]["type"] == "string"
    want = {("/v1/pack", "get"): {"401", "503"}, ("/v1/resolve", "get"): {"400", "401", "503"},
            ("/v1/state", "get"): {"400", "401", "404", "503"}, ("/v1/annotate", "post"): {"400", "401", "413", "503"},
            ("/v1/check", "post"): {"400", "401", "413", "503"}, ("/v1/changes", "get"): {"400", "401", "503"}}
    for (path, method), codes in want.items():
        responses = spec["paths"][path][method]["responses"]
        assert codes <= set(responses), (path, codes - set(responses))
        for code in codes:
            ref = responses[code]["content"]["application/json"]["schema"]["$ref"]
            assert ref.endswith("/ErrorModel") and responses[code]["description"]
    for params, code in (({"ref": A, "on": "2025-02-30"}, 400), ({"doc_id": "NO-SUCH", "on": ON}, 404),
                         ({"on": ON}, 400)):
        r = client.get("/v1/state", params=params)
        assert r.status_code == code and set(r.json()) == {"detail"} and isinstance(r.json()["detail"], str)


def test_the_published_openapi_document_is_the_generated_one() -> None:
    pytest.importorskip("fastapi")
    from vn_legal_validity.adapters.server import create_app

    saved = json.loads((Path(__file__).resolve().parents[1] / "docs" / "openapi.json").read_text(encoding="utf-8"))
    assert saved["paths"]["/v1/state"]["get"]["responses"].keys() == \
        create_app(FakeIndex()).openapi()["paths"]["/v1/state"]["get"]["responses"].keys()


# ------------------------------------------------------------------------------------------------ the MCP texts
def test_mcp_check_citations_names_the_article_alone_in_profile_vileon(fused, vileon) -> None:
    pytest.importorskip("mcp")
    import anyio
    from mcp import Client

    from vn_legal_validity.adapters.mcp import build_server

    def call(index) -> str:
        async def go() -> str:
            async with Client(build_server(index)) as c:
                res = await c.call_tool("check_citations", {"answer": f"Theo khoản 2 Điều 6 {A}.", "date": ON})
                return "\n".join(x.text for x in res.content if getattr(x, "text", None))
        return anyio.run(go)

    assert f"- khoản 2 Điều 6 {A}: điều, khoản này đã bị bãi bỏ" in call(fused)
    assert f"- Điều 6 {A}: " in call(vileon) and "khoản 2 Điều 6" not in call(vileon)
