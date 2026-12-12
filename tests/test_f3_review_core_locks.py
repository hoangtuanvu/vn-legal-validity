"""The core review: behaviour of the core checked and found right, locked (passing tests).

- D4: profile ``vileon`` answers a battery of answers exactly as 0.3.2 did (frozen from 0.3.2's code on the same
  invented world), the forms only the fused profiles read included.
- Compatibility with 0.3.2: the public names, the dataclasses' fields and order, the protocol's members, MCP's tool
  names and input schemas, REST's routes, parameters and models (OpenAPI), the core commands' options, and the JSON
  keys of ``state --json`` in profile ``vileon``.
- The hot reload: every REST route and MCP tool reads the served index once per request, so a request sees one pack.
- Threads share an index: answers checked from several threads while the article rows' cache clears are the answers
  checked one by one.

Everything here is invented (tests/synth_articles.py's world); 0.3.2's facts are frozen as literals.
"""

from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor

import pytest

import vn_legal_validity
from tests.synth_articles import world_index, write_article_pack
from vn_legal_validity import types as T
from vn_legal_validity.cli import COMMANDS, main
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.service import IndexHolder

ON = "2025-06-01"
A = "Nghị định 801/2019/NĐ-CP"
WORLD_EVENTS = [("B802", "A801", "amended", "2022-01-01"), ("C803", "A801", "amended", "2025-01-01"),
                ("A801", "H814", "replaced", "2020-01-01")]

# --------------------------------------------------------------------------------------------- D4: the battery
# (answer, date, documents, [(article, flag, doc_id, method)], sha256[:16] of the whole result as 0.3.2 gives it:
# every citation's text, start, end, article, flag, suggestion, doc_id and method, and the repair prompt)
BATTERY_0_3_2 = [
    ("Theo Điều 4A Luật Mẫu Tổ chức 811/2017/QH14, quy định như sau.", "2025-06-01", True, [(None, 'ok', 'L811', 'number')], "a4f58abcb76bd172"),
    ("Theo Điều 7 khoản 2 Nghị định 801/2019/NĐ-CP, quy định như sau.", "2025-06-01", True, [(None, 'ok', 'A801', 'number')], "fc968d548cf2d3ba"),
    ("Theo điểm a1 khoản 2 Điều 7 Nghị định 801/2019/NĐ-CP.", "2025-06-01", True, [('7', 'ok', 'A801', 'number')], "36ed714aa66d11be"),
    ("Theo từ Điều 5 đến Điều 7 Nghị định 801/2019/NĐ-CP.", "2025-06-01", True, [('7', 'ok', 'A801', 'number')], "aca834087e3ab0d7"),
    ("Theo các Điều 5, 6 và 7 Nghị định 801/2019/NĐ-CP.", "2025-06-01", True, [(None, 'ok', 'A801', 'number')], "979b7bf80bdab0de"),
    ("THEO ĐIỀU 6 NGHỊ ĐỊNH 801/2019/NĐ-CP.", "2025-06-01", True, [(None, 'ok', 'A801', 'number')], "5cc41bacd696aa97"),
    ("Theo Nghị định 801/2019/NĐ-CP (Điều 6), quy định như sau.", "2025-06-01", True, [(None, 'ok', 'A801', 'number')], "e027e7665438f419"),
    ("Theo Ðiều 6 Nghị định 801/2019/NĐ-CP, quy định như sau.", "2025-06-01", True, [(None, 'ok', 'A801', 'number')], "94282e0cbd669d4d"),
    ("Theo Điều 6 Nghị định 801/2019/NÐ-CP, quy định như sau.", "2025-06-01", True, [('6', 'not_found', None, 'number_not_in_kg')], "c70f24369c21445b"),
    ("Theo khoản 1, 2 Điều 5 Nghị định 814/2015/NĐ-CP, nay là Nghị định 801/2019/NĐ-CP.", "2025-06-01", True, [('5', 'superseded_mention', 'H814', 'number'), (None, 'ok', 'A801', 'number')], "3f257e8c516ade58"),
    ("Theo Điều 99 Luật Mẫu Tổ chức 811/2017/QH14 và Điều 3 Nghị định 814/2015/NĐ-CP.", "2025-06-01", True, [('99', 'phantom_article', 'L811', 'number'), ('3', 'ended', 'H814', 'number')], "e82c2b88d94537f1"),
    ("Trả lời.\n```json\n{\"citations\": [{\"document\": \"Nghị định 801/2019/NĐ-CP\", \"article\": \"5\", \"clause\": \"2\", \"point\": \"a\"}, {\"document\": \"811/2017/QH14\", \"dieu\": 6}]}\n```", "2025-06-01", True, [('5', 'ok', 'A801', 'number'), ('6', 'ok', 'L811', 'number')], "03773aff2fba6a3e"),
    ("{\"citations\": [{\"van_ban\": \"Nghị định 814/2015/NĐ-CP\", \"dieu\": \"Điều 5\", \"khoan\": \"khoản 2\"}]} và thêm lời giải thích.", "2025-06-01", True, [('5', 'ended', 'H814', 'number')], "a55ad187523eb5be"),
    ("Luật Mẫu Tổ chức 811/2017/QH14 quy định tổ chức. Theo Điều 6 của Luật này, người đứng đầu chịu trách nhiệm.", "2025-06-01", True, [('6', 'ok', 'L811', 'number')], "f94bc1b66dbd6a15"),
    ("Theo Điều 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53, 54, 55 Nghị định 801/2019/NĐ-CP.", "2025-06-01", True, [(None, 'ok', 'A801', 'number')], "feca5e2e2de74c85"),
    ("Theo Điều 6 Nghị định 801/2019/NĐ-CP (được sửa đổi, bổ sung bởi Nghị định 802/2021/NĐ-CP), và Điều 7 Nghị định 814/2015/NĐ-CP đã bị bãi bỏ.", "2025-06-01", True, [('6', 'ok', 'A801', 'number'), ('7', 'superseded_mention', 'H814', 'number'), (None, 'ok', 'B802', 'number')], "3f2305ffa9b66db1"),
    ("Theo Điều 7, khoản 2, điểm a Nghị định 801/2019/NĐ-CP và Quyết định 901/2025/QĐ-UBND của UBND tỉnh An Giang.", "2025-06-01", True, [(None, 'ok', 'A801', 'number'), (None, 'not_found', None, 'number_not_in_kg')], "3da8f94ac1300783"),
    ("Theo Điều 5 Nghị định 814/2015/NĐ-CP và Điều 6 Nghị định 801/2019/NĐ-CP.", "2025-06-01", False, [('5', 'ended', 'H814', 'number'), ('6', 'ok', 'A801', 'number')], "38dd4e386f7d9649"),
    ("Theo điểm a khoản 2 Điều 7 và khoản 3 Điều 8 Nghị định 801/2019/NĐ-CP.", "2025-06-01", False, [('7', 'ok', 'A801', 'number'), ('8', 'ok', 'A801', 'number')], "3af57ca651d4e140"),
    ("Theo Luật Mẫu Tổ chức năm 2017, Điều 5 Luật Mẫu Tổ chức 2017 quy định như sau.", "2019-06-01", True, [('5', 'ok', 'L811', 'name+year')], "fde67ba2b0026a10"),
    ("Theo Điều 3 Nghị định 801/2019/NĐ-CP, trước đây theo Điều 3 Nghị định 814/2015/NĐ-CP.", "2025-06-01", True, [('3', 'ok', 'A801', 'number'), ('3', 'superseded_mention', 'H814', 'number')], "b1a5765b66c46558"),
]


def _result(idx: ValidityIndex, text: str, on: str, documents: bool) -> dict:
    rep = idx.check_answer(text, on, documents=documents)
    return {"cits": [[c.text, c.start, c.end, c.article, c.flag, c.suggestion, c.resolution.doc_id,
                      c.resolution.method] for c in rep.citations], "repair": idx.repair_prompt(rep)}


@pytest.fixture(scope="module")
def vileon_world(fused_pack) -> ValidityIndex:
    return world_index(fused_pack, profile="vileon", events=WORLD_EVENTS, changes=None, parses=None)


@pytest.mark.parametrize(("text", "on", "documents", "cits", "digest"), BATTERY_0_3_2,
                         ids=[f"answer-{i}" for i in range(len(BATTERY_0_3_2))])
def test_profile_vileon_answers_the_battery_as_0_3_2(vileon_world, text, on, documents, cits, digest) -> None:
    res = _result(vileon_world, text, on, documents)
    assert [(c[3], c[4], c[6], c[7]) for c in res["cits"]] == cits
    assert hashlib.sha256(json.dumps(res, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16] == digest


def test_profile_vileon_ignores_the_article_files_in_the_battery(fused_pack, vileon_world) -> None:
    """With article files that repeal what the battery cites, profile vileon answers as without them (D4)."""
    changes = [("B802", "A801", a, None, None, "repealed", "2022-01-01", "1") for a in ("3", "5", "6", "7", "8")]
    with_files = world_index(fused_pack, profile="vileon", events=WORLD_EVENTS, changes=changes,
                             parses=[("B802", "A801", "parsed")])
    for text, on, documents, _, _ in BATTERY_0_3_2:
        assert _result(with_files, text, on, documents) == _result(vileon_world, text, on, documents)


# ------------------------------------------------------------------------------------ compatibility with 0.3.2
ALL_0_3_2 = ["AnnotatedHit", "CitationCheck", "CitationReport", "Event", "Flag", "PackError", "Policy", "Resolution",
             "STALE_FLAGS", "Source", "State", "Successor", "Validity", "ValidityIndex", "ValidityIndexProtocol",
             "__version__"]
FIELDS_0_3_2 = {
    "Source": ["source", "field", "value", "as_of", "event_id", "evidence"],
    "Resolution": ["doc_id", "method", "candidates"],
    "Successor": ["doc_id", "kind", "hops", "effective_date", "label"],
    "Event": ["event_id", "source", "kind", "acting_doc_id", "affected_doc_id", "effective_date", "evidence"],
    "Validity": ["doc_id", "label", "on", "state", "start", "end", "partial", "successors", "sources", "pack",
                 "data_as_of", "stale_data", "text", "issued"],
    "AnnotatedHit": ["hit", "resolution", "validity", "badge", "rank"],
    "CitationCheck": ["text", "start", "end", "article", "resolution", "validity", "flag", "suggestion"],
    "CitationReport": ["on", "citations"]}
PROTOCOL_0_3_2 = ["amendments", "annotate", "changes_since", "check_answer", "info", "lookup", "repair_prompt",
                  "resolve", "state", "successors"]


def test_every_public_name_of_0_3_2_is_still_exported() -> None:
    assert set(ALL_0_3_2) <= set(vn_legal_validity.__all__)
    for name in ALL_0_3_2:
        assert getattr(vn_legal_validity, name) is not None
    assert frozenset({"ended", "not_issued", "suspended"}) == vn_legal_validity.STALE_FLAGS


@pytest.mark.parametrize("name", sorted(FIELDS_0_3_2))
def test_the_dataclasses_keep_0_3_2s_fields_in_order_and_only_append_defaults(name) -> None:
    fields = dataclasses.fields(getattr(T, name))
    old = FIELDS_0_3_2[name]
    assert [f.name for f in fields[:len(old)]] == old
    no_default = (dataclasses.MISSING, dataclasses.MISSING)
    assert all((f.default, f.default_factory) != no_default for f in fields[len(old):])     # positional use still works


def test_the_protocol_keeps_0_3_2s_members_and_the_index_satisfies_both(fused_pack) -> None:
    assert sorted(n for n in dir(T.ValidityIndexProtocol) if not n.startswith("_")) == PROTOCOL_0_3_2
    idx = world_index(fused_pack, changes=None, parses=None)
    assert isinstance(idx, T.ValidityIndexProtocol) and isinstance(idx, T.ArticleIndexProtocol)


def test_0_3_2_positional_construction_still_works() -> None:
    r = T.Resolution(None, "no_number")
    c = T.CitationCheck("X", 0, 1, "5", r, None, "not_found", None)
    assert (c.clause, c.point, c.article_validity) == (None, None, None)
    assert T.AnnotatedHit("hit", r, None, "[badge]", 1).article_validity is None
    assert T.CitationReport("2025-06-01", (c,)).ok


MCP_0_3_2 = {"amendment_history": (["after", "date", "issuer", "reference"], ["reference"]),
             "annotate_results": (["date", "policy", "results"], ["results"]),
             "check_citations": (["answer", "date"], ["answer"]),
             "check_validity": (["date", "issuer", "reference"], ["reference"]),
             "find_successors": (["date", "issuer", "reference"], ["reference"]),
             "pack_info": ([], []),
             "resolve_reference": (["date", "issuer", "reference"], ["reference"])}


def test_the_mcp_tools_and_their_input_schemas_are_0_3_2s(fused_pack) -> None:
    pytest.importorskip("mcp")
    from vn_legal_validity.adapters.mcp import build_server

    tools = asyncio.run(build_server(world_index(fused_pack, changes=None, parses=None)).list_tools())
    got = {t.name: (sorted(t.input_schema.get("properties", {})), sorted(t.input_schema.get("required", [])))
           for t in tools}
    assert got == MCP_0_3_2


PATHS_0_3_2 = {"GET /healthz": [], "GET /v1/pack": [], "GET /v1/resolve": ["issuer", "on", "ref"],
               "GET /v1/state": ["doc_id", "issuer", "on", "ref"], "POST /v1/annotate": [], "POST /v1/check": [],
               "GET /v1/changes": ["since", "until"]}
MODELS_0_3_2 = {
    "AnnotateRequest": (["hits", "on", "policy"], ["hits"]),
    "AnnotatedHitModel": (["hit", "resolution", "validity", "badge", "rank"],
                          ["badge", "hit", "rank", "resolution", "validity"]),
    "CheckRequest": (["answer", "on"], ["answer"]),
    "CitationCheckModel": (["text", "start", "end", "article", "resolution", "validity", "flag", "suggestion"],
                           ["article", "end", "flag", "resolution", "start", "suggestion", "text", "validity"]),
    "CitationReportModel": (["on", "ok", "stale_count", "citations", "repair_prompt"],
                            ["citations", "ok", "on", "repair_prompt", "stale_count"]),
    "EventModel": (["event_id", "source", "kind", "acting_doc_id", "affected_doc_id", "effective_date", "evidence"],
                   ["acting_doc_id", "affected_doc_id", "effective_date", "event_id", "kind", "source"]),
    "LookupModel": (["resolution", "validity"], ["resolution", "validity"]),
    "ResolutionModel": (["doc_id", "method", "candidates"], ["doc_id", "method"]),
    "SourceModel": (["source", "field", "value", "as_of", "event_id", "evidence"], ["as_of", "field", "source", "value"]),
    "SuccessorModel": (["doc_id", "kind", "hops", "effective_date", "label"],
                       ["doc_id", "effective_date", "hops", "kind", "label"]),
    "ValidityModel": (["doc_id", "label", "on", "state", "in_force", "start", "end", "partial", "successors", "sources",
                       "pack", "data_as_of", "stale_data", "text", "issued"],
                      ["data_as_of", "doc_id", "end", "in_force", "label", "on", "pack", "partial", "sources",
                       "stale_data", "start", "state", "successors", "text"])}


def test_rest_keeps_0_3_2s_routes_parameters_and_models(fused_pack) -> None:
    pytest.importorskip("fastapi")
    from vn_legal_validity.adapters.server import create_app

    doc = create_app(world_index(fused_pack, changes=None, parses=None)).openapi()
    for route, params in PATHS_0_3_2.items():
        method, path = route.split(" ")
        op = doc["paths"][path][method.lower()]
        now = {p["name"]: p.get("required", False) for p in op.get("parameters", [])}
        assert set(params) <= set(now), route
        assert not any(req for name, req in now.items() if name not in params and req), route   # nothing new required
    schemas = doc["components"]["schemas"]
    for name, (props, required) in MODELS_0_3_2.items():
        assert list(schemas[name]["properties"])[:len(props)] == props, name
        assert sorted(schemas[name].get("required", [])) == required, name


OPTIONS_0_3_2 = {
    "audit": ["--date-field", "--format", "--id-field", "--on", "--out", "--pack", "--per-answer", "--text-field"],
    "changes": ["--evidence", "--format", "--out", "--pack", "--since", "--until"],
    "check": ["--articles-only", "--json", "--on", "--pack", "--profile"],
    "coverage": ["--date-col", "--format", "--issuer-col", "--number-col", "--on", "--out", "--pack", "--type-col"],
    "doctor": ["--json", "--no-load", "--pack"],
    "resolve": ["--issuer", "--json", "--on", "--pack", "--profile"],
    "selftest": ["--pack", "--profile"],
    "state": ["--issuer", "--json", "--on", "--pack", "--profile"]}
POSITIONAL_0_3_2 = {"audit": ["input"], "changes": [], "check": ["file"], "coverage": ["input"], "doctor": [],
                    "resolve": ["reference"], "selftest": [], "state": ["reference"]}


@pytest.mark.parametrize("command", sorted(OPTIONS_0_3_2))
def test_the_core_commands_keep_0_3_2s_options_and_arguments(command) -> None:
    import argparse
    import importlib

    parser = argparse.ArgumentParser(prog=command)
    importlib.import_module(COMMANDS[command][0]).add_arguments(parser, command)
    options = {o for a in parser._actions for o in a.option_strings}
    assert set(OPTIONS_0_3_2[command]) <= options
    assert [a.dest for a in parser._actions if not a.option_strings] == POSITIONAL_0_3_2[command]


def test_state_json_in_profile_vileon_has_0_3_2s_keys(fused_pack, tmp_path, capsys) -> None:
    pack = write_article_pack(fused_pack, tmp_path / "pack", events=WORLD_EVENTS,
                              changes=[("B802", "A801", "6", None, None, "repealed", "2022-01-01", "1")],
                              parses=[("B802", "A801", "parsed")])
    assert main(["state", f"Điều 6 {A}", "--pack", str(pack), "--profile", "vileon", "--on", ON, "--json"]) == 0
    assert sorted(json.loads(capsys.readouterr().out)) == ["resolution", "validity"]


# ------------------------------------------------------------------------------- the hot reload: one index a request
class CountingHolder(IndexHolder):
    """An IndexHolder that counts how often a request reads the index being served."""

    reads = 0

    @property
    def current(self):
        CountingHolder.reads += 1
        return self._index


def _reads(call) -> int:
    before = CountingHolder.reads
    call()
    return CountingHolder.reads - before


def test_every_rest_route_reads_the_served_index_once(fused_pack) -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from vn_legal_validity.adapters.server import create_app

    idx = world_index(fused_pack, events=WORLD_EVENTS[:2],
                      changes=[("C803", "A801", "6", None, None, "repealed", "2025-01-01", "52")],
                      parses=[("C803", "A801", "parsed")])
    client = TestClient(create_app(CountingHolder(idx)))
    requests = [lambda: client.get("/v1/pack"),
                lambda: client.get("/v1/resolve", params={"ref": A}),
                lambda: client.get("/v1/state", params={"ref": f"khoản 2 Điều 6 {A}", "on": ON}),
                lambda: client.get("/v1/state", params={"doc_id": "A801", "article": "6", "on": ON}),
                lambda: client.post("/v1/annotate", json={"hits": [f"Điều 6 {A}", A], "on": ON}),
                lambda: client.post("/v1/check", json={"answer": f"Theo Điều 6 {A}.", "on": ON}),
                lambda: client.get("/v1/changes", params={"since": "2020-01-01"})]
    for request in requests:
        assert _reads(lambda r=request: r().raise_for_status()) == 1


def test_every_mcp_tool_reads_the_served_index_once(fused_pack) -> None:
    pytest.importorskip("mcp")
    from vn_legal_validity.adapters.mcp import build_server

    idx = world_index(fused_pack, events=WORLD_EVENTS[:2],
                      changes=[("C803", "A801", "6", None, None, "repealed", "2025-01-01", "52")],
                      parses=[("C803", "A801", "parsed")])
    server = build_server(CountingHolder(idx))
    calls = [("check_validity", {"reference": f"Điều 6 {A}", "date": ON}),
             ("find_successors", {"reference": A, "date": ON}),
             ("amendment_history", {"reference": A, "date": ON}),
             ("resolve_reference", {"reference": A, "date": ON}),
             ("annotate_results", {"results": [f"Điều 6 {A}"], "date": ON}),
             ("check_citations", {"answer": f"Theo Điều 6 {A}.", "date": ON}),
             ("pack_info", {})]
    for tool, args in calls:
        assert _reads(lambda t=tool, a=args: asyncio.run(server.call_tool(t, a))) == 1, tool


# ------------------------------------------------------------------------------------- threads share an index
def test_threads_checking_answers_while_the_row_cache_clears_get_the_answers_one_by_one(fused_pack, monkeypatch) -> None:
    import vn_legal_validity.index as index_module

    changes = [("B802", "A801", "5", "2", None, "amended", "2022-01-01", "1"),
               ("C803", "A801", "6", None, None, "repealed", "2025-01-01", "2"),
               ("C803", "A801", "7", None, "a", "repealed", "2025-01-01", "2")]
    idx = world_index(fused_pack, events=WORLD_EVENTS[:2], changes=changes,
                      parses=[("B802", "A801", "parsed"), ("C803", "A801", "parsed")], twins=True)
    answers = [f"Theo {u} {A} và {u} Nghị định 801/2019/NĐ-CP." for u in
               ("khoản 2 Điều 5", "Điều 6", "điểm a Điều 7", "Điều 8", "khoản 1 Điều 6")]
    dates = ("2021-06-01", "2022-06-01", "2025-06-01")
    jobs = [(a, d) for a in answers for d in dates] * 6

    def flags(job):
        rep = idx.check_answer(*job)
        return [(c.article, c.clause, c.point, c.flag, c.suggestion) for c in rep.citations]

    monkeypatch.setattr(index_module, "ROWS_CACHE", 2)          # the cache clears on almost every group
    alone = [flags(j) for j in jobs]
    with ThreadPoolExecutor(max_workers=8) as pool:
        together = list(pool.map(flags, jobs))
    assert together == alone
