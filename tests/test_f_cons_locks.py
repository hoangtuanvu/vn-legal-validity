"""Consumer-track (CONS) locks: what an adopter meets in 0.4.0, checked and found right. Synthetic data only.

The world (tests/synth_articles.py): Nghị định 803/2024/NĐ-CP (C803) repeals Điều 6 of Nghị định 801/2019/NĐ-CP
(A801, articles 1-12) from 2025-01-01 and is known article by article; ``l2_pack`` holds the article files,
``l1_pack`` the same documents without them (Layer 1). tests/synth.py adds the replaced labour code, an ambiguous
local number and an unknown one.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.fakes import FakeIndex
from tests.synth_articles import world_index, write_article_pack
from vn_legal_validity.cli import main

ROOT = Path(__file__).resolve().parents[1]
ON = "2025-06-01"
EVENTS = [("C803", "A801", "amended", "2025-01-01")]
CHANGES = [("C803", "A801", "6", None, None, "repealed", "2025-01-01", "52")]
PARSES = [("C803", "A801", "parsed", 1)]
CITED = "Điều 6 Nghị định 801/2019/NĐ-CP"
REPEALED = "Điều 6 Nghị định 801/2019/NĐ-CP bị bãi bỏ từ 2025-01-01 (Điều 52 Nghị định 803/2024/NĐ-CP)"
EVERY_KIND = ("Theo Điều 35 Bộ luật Lao động 10/2012/QH13, Điều 1 Quyết định 25/2024/QĐ-UBND, Điều 3 Nghị định "
              "99/2099/NĐ-CP và Điều 6 Nghị định 801/2019/NĐ-CP, quy định như sau.")


@pytest.fixture(scope="module")
def world(fused_pack):
    return world_index(fused_pack, events=EVENTS, changes=CHANGES, parses=PARSES)


@pytest.fixture(scope="module")
def l2_pack(fused_pack, tmp_path_factory) -> Path:
    return write_article_pack(fused_pack, tmp_path_factory.mktemp("cons-l2") / "pack", events=EVENTS,
                              changes=CHANGES, parses=PARSES)


@pytest.fixture(scope="module")
def l1_pack(fused_pack, tmp_path_factory) -> Path:
    return write_article_pack(fused_pack, tmp_path_factory.mktemp("cons-l1") / "pack", events=EVENTS, changes=None,
                              parses=None)


def _verdicts(idx, text: str) -> list[tuple[str, str | None, str | None]]:
    return [(c.flag, c.article, c.clause) for c in idx.check_answer(text, ON).citations]


# ------------------------------------------------------------------------------- answers the article level reads
def test_the_article_citation_forms_that_are_read(world) -> None:
    """The forms the CONS-1..3 findings vary: each of these is checked article by article."""
    assert _verdicts(world, f"Theo {CITED}, quy định như sau.") == [("article_repealed", "6", None)]
    assert _verdicts(world, "Theo khoản 2 Điều 6 Nghị định 801/2019/NĐ-CP.") == [("article_repealed", "6", "2")]
    assert _verdicts(world, "Theo quy định tại Điều 6 của Nghị định số 801/2019/NĐ-CP ngày 30/12/2019.") == \
        [("article_repealed", "6", None)]
    assert _verdicts(world, "Theo Điều 5 và Điều 6 Nghị định 801/2019/NĐ-CP.") == \
        [("ok", "5", None), ("article_repealed", "6", None)]
    assert _verdicts(world, "Theo Điều 6, Điều 7 Nghị định 801/2019/NĐ-CP.") == \
        [("article_repealed", "6", None), ("ok", "7", None)]


# ------------------------------------------------------------------------------------------------ check: exit codes
def _check(args: list[str], monkeypatch, capsys, stdin: str | None = None) -> tuple[int, str, str]:
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    code = main(["check", *args])
    out = capsys.readouterr()
    return code, out.out, out.err


def test_check_exit_codes_from_stdin_and_a_file_at_both_layers(l1_pack, l2_pack, tmp_path, monkeypatch,
                                                               capsys) -> None:
    l2, l1 = ["--pack", str(l2_pack), "--on", ON], ["--pack", str(l1_pack), "--on", ON]
    code, out, _ = _check(l2, monkeypatch, capsys, stdin=f"Theo {CITED}.")
    assert code == 1 and "article_repealed" in out and REPEALED in out
    assert _check([*l2, "--articles-only"], monkeypatch, capsys, stdin=f"Theo {CITED}.")[0] == 1
    assert _check(l2, monkeypatch, capsys, stdin="Theo Điều 7 Nghị định 801/2019/NĐ-CP.")[0] == 0   # verified
    code, out, _ = _check(l2, monkeypatch, capsys, stdin="Theo Điều 13 Nghị định 801/2019/NĐ-CP.")
    assert code == 1 and "phantom_article" in out                                         # absent, coverage complete
    answer = tmp_path / "answer.txt"
    answer.write_text(f"Theo {CITED}.", encoding="utf-8")
    code, out, _ = _check([*l1, str(answer)], monkeypatch, capsys)            # Layer 1: a caution, never stale
    assert code == 0 and "article_unverified" in out and "1 caution(s)" in out
    code, out, _ = _check([*l1, "--json", str(answer)], monkeypatch, capsys)
    report = json.loads(out)
    assert (report["ok"], report["cautions"], report["repair_prompt"]) == (True, 1, None)
    assert _check(["--pack", str(l2_pack), "--on", "2025-13-01", str(answer)], monkeypatch, capsys)[0] == 2
    code, _, err = _check([*l2, str(tmp_path / "missing.txt")], monkeypatch, capsys)
    assert code == 2 and "no such file" in err
    (tmp_path / "latin1.txt").write_bytes("Theo Điều 6".encode("utf-16"))
    assert _check([*l2, str(tmp_path / "latin1.txt")], monkeypatch, capsys)[0] == 2


# -------------------------------------------------------------------------- --json: what 0.3.2 emitted stays
VALIDITY = {"doc_id": {"str"}, "label": {"str"}, "on": {"str"}, "state": {"str"}, "start": {"str"}, "end": {"str"},
            "partial": {"bool"}, "successors": {"list"}, "sources": {"list"}, "pack": {"str"}, "data_as_of": {"str"},
            "stale_data": {"bool"}, "text": {"str"}, "issued": {"str"}}
SUCCESSOR = {"doc_id": {"str"}, "kind": {"str"}, "hops": {"number"}, "effective_date": {"str"}, "label": {"str"}}
SOURCE = {"source": {"str"}, "field": {"str"}, "value": {"str"}, "as_of": {"str"}, "event_id": {"str"},
          "evidence": {"str"}}
RESOLUTION = {"doc_id": {"str"}, "method": {"str"}, "candidates": {"list"}}


def _under(prefix: str, keys: dict[str, set[str]]) -> dict[str, set[str]]:
    return {f"{prefix}.{k}": v for k, v in keys.items()}


def _validity_paths(prefix: str) -> dict[str, set[str]]:
    return {**_under(prefix, VALIDITY), **_under(f"{prefix}.successors[]", SUCCESSOR),
            **_under(f"{prefix}.sources[]", SOURCE)}


# The key paths 0.3.2's CLI emitted, and the JSON types of their non-null values (read from its output on the
# published pack: `vn-legal-validity <command> --json`). 0.4.0 must keep every one, with the same types.
V032 = {
    "check": {"$.ok": {"bool"}, "$.repair_prompt": {"str"}, "$.report": {"dict"}, "$.report.on": {"str"},
              "$.report.citations": {"list"},
              **_under("$.report.citations[]", {"text": {"str"}, "start": {"number"}, "end": {"number"},
                                                "article": {"str"}, "resolution": {"dict"}, "validity": {"dict"},
                                                "flag": {"str"}, "suggestion": {"str"}}),
              **_under("$.report.citations[].resolution", RESOLUTION),
              **_validity_paths("$.report.citations[].validity")},
    "state": {"$.resolution": {"dict"}, "$.validity": {"dict"}, **_under("$.resolution", RESOLUTION),
              **_validity_paths("$.validity")},
    "resolve": _under("$", RESOLUTION),
    "audit": {f"$.{k}": t for k, t in {
        "on": {"str"}, "pack": {"str"}, "data_as_of": {"str"}, "answers": {"number"}, "answers_without_text": {"number"},
        "answers_bad_date": {"number"}, "answers_citing": {"number"}, "answers_with_resolved_citation": {"number"},
        "answers_stale": {"number"}, "stale_rate": {"number"}, "citations": {"number"},
        "resolved_citations": {"number"}, "stale_citations": {"number"}, "citation_stale_rate": {"number"},
        "flags": {"dict"}, "states": {"dict"}}.items()},
    "changes": _under("$[]", {"event_id": {"str"}, "source": {"str"}, "kind": {"str"}, "effective_date": {"str"},
                              "acting_doc_id": {"str"}, "acting_label": {"str"}, "affected_doc_id": {"str"},
                              "affected_label": {"str"}}),
    "coverage": {f"$.{k}": t for k, t in {
        "on": {"str"}, "pack": {"str"}, "data_as_of": {"str"}, "rows": {"number"}, "outcomes": {"dict"},
        "known_state": {"number"}, "shares": {"dict"}, "states": {"dict"}, "methods": {"dict"}, "by_type": {"dict"},
        "inputs": {"dict"}, "inputs.number_col": {"str"}, "inputs.type_col": {"bool"},
        "inputs.date_col_in_reference": {"bool"}, "inputs.issuer_col": {"bool"}}.items()},
    "doctor": {"$.version": {"str"}, "$.python": {"str"}, "$.extras": {"dict"}, "$.pack": {"dict"},
               "$.memory_mib": {"number"}, "$.requirements": {"dict"}, "$.checks": {"list"}, "$.freshness": {"dict"},
               **_under("$.pack", {"name": {"str"}, "dir": {"str"}, "format_version": {"number"},
                                   "data_as_of": {"str"}, "age_days": {"number"}, "evidence_included": {"bool"}}),
               **_under("$.checks[]", {"check": {"str"}, "status": {"str"}, "detail": {"str"}})},
    "verify": {"$.pack": {"str"}, "$.verified": {"bool"}, "$.problems": {"list"}},
}


def _jtype(v: Any) -> str:
    return "null" if v is None else "bool" if isinstance(v, bool) else "number" if isinstance(v, (int, float)) else \
        {str: "str", list: "list", dict: "dict"}[type(v)]


def _parents(doc: Any, path: str) -> tuple[list[Any], str]:
    """The containers that must hold the last key of ``path`` ("$.a.b[].c"), and that key."""
    parts = path.removeprefix("$").removeprefix(".").split(".")
    nodes = [doc]
    for part in parts[:-1]:
        key, many = part.removesuffix("[]"), part.endswith("[]")
        step = []
        for n in nodes:
            v = n if key == "" else (n.get(key) if isinstance(n, dict) else None)
            step += (v or []) if many else [v]
        nodes = [n for n in step if n is not None]
    last = parts[-1]
    if last.endswith("[]"):                       # "$[]..." style: the list's items themselves
        return [x for n in nodes for x in (n if last == "[]" else n.get(last[:-2]) or [])], ""
    return [n for n in nodes if isinstance(n, dict)], last


def _keys_kept(doc: Any, required: dict[str, set[str]], seen: set[str]) -> list[str]:
    problems = []
    for path, types in required.items():
        if path.endswith("[]"):
            continue
        if path.startswith("$[]."):
            parents, key = [x for x in doc if isinstance(x, dict)], path.removeprefix("$[].")
        else:
            parents, key = _parents(doc, path)
        for p in parents:
            seen.add(path)
            if key not in p:
                problems.append(f"{path}: missing")
            elif p[key] is not None and _jtype(p[key]) not in types:
                problems.append(f"{path}: {_jtype(p[key])}, 0.3.2 emitted {sorted(types)}")
    return problems


def _json(args: list[str], capsys, monkeypatch, stdin: str | None = None) -> Any:
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    code = main(args)
    out = capsys.readouterr().out
    assert code in (0, 1), (args, code)
    return json.loads(out)


def test_every_key_v032_emitted_stays_with_its_type(l1_pack, l2_pack, tmp_path, capsys, monkeypatch) -> None:
    bank = tmp_path / "answers.jsonl"
    bank.write_text("".join(json.dumps({"id": i, "answer": a, "on": ON}, ensure_ascii=False) + "\n" for i, a in
                            enumerate([EVERY_KIND, f"Theo {CITED}.", "Không dẫn chiếu văn bản nào."])), encoding="utf-8")
    listing = tmp_path / "documents.csv"
    listing.write_text("so,loai\n801/2019/NĐ-CP,Nghị định\n25/2024/QĐ-UBND,Quyết định\n99/2099/NĐ-CP,Nghị định\n,\n",
                       encoding="utf-8")
    seen: set[str] = set()
    problems: list[str] = []
    for pack in (l1_pack, l2_pack):
        p = ["--pack", str(pack)]
        runs = {
            "check": _json(["check", "--on", ON, "--json", *p], capsys, monkeypatch, stdin=EVERY_KIND),
            "state": _json(["state", "Bộ luật Lao động 10/2012/QH13", "--on", ON, "--json", *p], capsys, monkeypatch),
            "resolve": _json(["resolve", "45/2019/QH14", "--json", *p], capsys, monkeypatch),
            "audit": _json(["audit", str(bank), "--date-field", "on", "--format", "json", *p], capsys, monkeypatch),
            "changes": _json(["changes", "--since", "2000-01-01", "--format", "json", *p], capsys, monkeypatch),
            "coverage": _json(["coverage", str(listing), "--number-col", "so", "--type-col", "loai", "--on", ON,
                               "--format", "json", *p], capsys, monkeypatch),
            "doctor": _json(["doctor", "--json", *p], capsys, monkeypatch),
            "verify": _json(["pack", "verify", str(pack), "--json"], capsys, monkeypatch),
        }
        for name, doc in runs.items():
            problems += [f"{pack.name} {name} {x}" for x in _keys_kept(doc, V032[name], seen)]
        # the provision form adds its key, and a state without one keeps 0.3.2's two keys exactly
        art = _json(["state", CITED, "--on", ON, "--json", *p], capsys, monkeypatch)
        assert set(art) == {"resolution", "validity", "article"} and art["article"]["state"] in ("repealed", "unverified")
    assert problems == []
    never = sorted(k for name, req in V032.items() for k in req if k not in seen and not k.endswith("[]"))
    assert never == [], f"these inputs never reach {never}: the lock would not check them"


# -------------------------------------------------------------------- an index written against 0.3.2's protocol
class Index032:
    """A third-party index with every member of v0.3.2's ValidityIndexProtocol and nothing newer (CONS-13/O15: it
    fails isinstance; these locks show the adapters still work with it, reading the v0.4 members with getattr)."""

    def __init__(self) -> None:
        self._inner = FakeIndex()
        self.name = self._inner.name

    def resolve(self, ref, *, on=None, issuer=None):
        return self._inner.resolve(ref, on=on, issuer=issuer)

    def state(self, doc_id, on=None):
        return self._inner.state(doc_id, on)

    def lookup(self, ref, on=None):
        return self._inner.lookup(ref, on)

    def successors(self, doc_id, *, on=None):
        return self._inner.successors(doc_id, on=on)

    def amendments(self, doc_id, *, after=None, until=None):
        return self._inner.amendments(doc_id, after=after, until=until)

    def annotate(self, hits, on=None, *, ref_of=None, policy="annotate_only"):
        return self._inner.annotate(hits, on, ref_of=ref_of, policy=policy)

    def check_answer(self, text, on=None):
        return self._inner.check_answer(text, on)

    def repair_prompt(self, report):
        return self._inner.repair_prompt(report)

    def changes_since(self, since, *, until=None):
        return self._inner.changes_since(since, until=until)

    def info(self):
        return self._inner.info()


STALE_032 = "Theo Điều 35 Bộ luật Lao động 10/2012/QH13, người lao động được nghỉ."


def test_an_index_written_for_v032_works_through_the_rest_service_audit_and_middleware() -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from vn_legal_validity.adapters.server import create_app
    from vn_legal_validity.commands.audit import audit_rows

    idx = Index032()
    assert not hasattr(idx, "article_state")
    client = TestClient(create_app(idx))
    r = client.get("/v1/state", params={"ref": "Điều 35 Bộ luật Lao động 45/2019/QH14", "on": "2026-12-09"})
    assert r.status_code == 200 and r.json()["article"] is None and r.json()["validity"]["state"] == "in_force"
    r = client.post("/v1/check", json={"answer": STALE_032, "on": "2026-12-09"})
    body = r.json()
    assert r.status_code == 200 and body["stale_count"] == 1 and body["caution_count"] == 0
    assert body["citations"][0]["article_validity"] is None and body["citations"][0]["clause"] is None
    _, summary = audit_rows(idx, [{"id": 1, "answer": STALE_032}], text_field="answer", id_field="id",
                            date_field=None, on="2026-12-09")
    assert (summary["answers_stale"], summary["answers_article_repealed"], summary["caution_citations"]) == (1, 0, 0)
    pytest.importorskip("langchain")
    from vn_legal_validity.adapters.langchain import report_to_dict, stale_note

    rep = idx.check_answer(STALE_032, "2026-12-09")
    d = report_to_dict(rep)
    assert d["ok"] is False and d["cautions"] == [] and d["citations"][0]["article_state"] is None
    assert "đã hết hiệu lực" in (stale_note(rep) or "")


def test_an_index_written_for_v032_works_through_the_mcp_tools() -> None:
    pytest.importorskip("mcp")
    import anyio
    from mcp import Client

    from vn_legal_validity.adapters.mcp import TOOL_NAMES, build_server

    calls = {"check_validity": {"reference": "Điều 35 Bộ luật Lao động 45/2019/QH14", "date": "2026-12-09"},
             "find_successors": {"reference": "10/2012/QH13", "date": "2026-12-09"},
             "amendment_history": {"reference": "45/2019/QH14", "date": "2026-12-09"},
             "resolve_reference": {"reference": "45/2019/QH14"},
             "annotate_results": {"results": ["10/2012/QH13"], "date": "2026-12-09"},
             "check_citations": {"answer": STALE_032, "date": "2026-12-09"}, "pack_info": {}}
    assert set(calls) == set(TOOL_NAMES)

    async def go() -> dict[str, tuple[str, bool]]:
        out = {}
        async with Client(build_server(Index032())) as client:
            for name, args in calls.items():
                res = await client.call_tool(name, args)
                out[name] = ("\n".join(c.text for c in res.content if getattr(c, "text", None)), bool(res.is_error))
        return out

    got = anyio.run(go)
    assert not any(err for _, err in got.values()), got
    assert "Theo điều, khoản" not in got["check_validity"][0] and "đã hết hiệu lực" in got["check_citations"][0]


# --------------------------------------------------------------------------------- the real servers, real packs
def test_the_mcp_command_over_stdio_serves_the_article_level(l2_pack) -> None:
    """`vn-legal-validity mcp --pack <pack>` as a client starts it: every tool answers; the article verdict and the
    article-level amendment history come through."""
    pytest.importorskip("mcp")
    import anyio
    from mcp import Client, StdioServerParameters

    script = f"import sys\nfrom vn_legal_validity.cli import main\nsys.exit(main(['mcp', '--pack', {str(l2_pack)!r}]))\n"
    params = StdioServerParameters(command=sys.executable, args=["-c", script], cwd=str(ROOT))

    async def go() -> dict[str, str]:
        out = {}
        with anyio.fail_after(120):
            async with Client(params) as client:
                assert len((await client.list_tools()).tools) == 7
                for name, args in (("check_validity", {"reference": CITED, "date": ON}),
                                   ("amendment_history", {"reference": "Nghị định 801/2019/NĐ-CP", "date": ON}),
                                   ("check_citations", {"answer": f"Theo {CITED}.", "date": ON})):
                    res = await client.call_tool(name, args)
                    assert not res.is_error, name
                    out[name] = "\n".join(c.text for c in res.content if getattr(c, "text", None))
        return out

    got = anyio.run(go)
    assert f"Chi tiết theo điều, khoản: {REPEALED}." in got["check_validity"]          # DOC-12 (g)
    assert "Chi tiết theo điều, khoản: bãi bỏ: Điều 6" in got["amendment_history"]
    assert "điều, khoản này đã bị bãi bỏ" in got["check_citations"] and "Gợi ý sửa câu trả lời" in got["check_citations"]


def _schema(spec: dict[str, Any], path: str, method: str, status: int) -> dict[str, Any]:
    response = spec["paths"][path][method]["responses"][str(status)]
    return {**response["content"]["application/json"]["schema"], "components": spec["components"]}


def test_rest_article_answers_match_the_published_openapi_document(world) -> None:
    pytest.importorskip("fastapi")
    jsonschema = pytest.importorskip("jsonschema")
    from fastapi.testclient import TestClient

    from vn_legal_validity.adapters.server import create_app

    spec = json.loads((ROOT / "docs" / "openapi.json").read_text(encoding="utf-8"))
    client = TestClient(create_app(world))
    for params, state in (({"ref": CITED, "on": ON}, "repealed"),
                          ({"doc_id": "A801", "article": "6", "clause": "2", "on": ON}, "repealed"),
                          ({"ref": "khoản 1 Điều 7 Nghị định 801/2019/NĐ-CP", "on": ON}, "in_force"),
                          ({"ref": "Điều 13 Nghị định 801/2019/NĐ-CP", "on": ON}, "absent"),
                          ({"ref": CITED, "article": "7", "on": ON}, "in_force")):      # article= wins over the ref's
        r = client.get("/v1/state", params=params)
        assert r.status_code == 200 and r.json()["article"]["state"] == state, (params, r.json().get("article"))
        jsonschema.validate(r.json(), _schema(spec, "/v1/state", "get", 200))
    r = client.post("/v1/check", json={"answer": f"Theo {CITED} và Điều 7 Nghị định 801/2019/NĐ-CP.", "on": ON})
    body = r.json()
    assert r.status_code == 200 and [c["flag"] for c in body["citations"]] == ["article_repealed", "ok"]
    assert (body["ok"], body["stale_count"], body["caution_count"]) == (False, 1, 0)
    jsonschema.validate(body, _schema(spec, "/v1/check", "post", 200))
    r = client.get("/v1/state", params={"doc_id": "A801", "article": "sáu", "on": ON})
    assert r.status_code == 400 and "unreadable provision" in r.json()["detail"]
