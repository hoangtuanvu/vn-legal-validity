"""The KG query demo (examples/kg_query_demo): its API, presets and static files. Synthetic data only."""

from __future__ import annotations

import json
import logging
import re
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")
pytest.importorskip("deepagents")
pytest.importorskip("duckdb")

from fastapi.testclient import TestClient  # noqa: E402
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402

from tests.synth_kg import write_kg  # noqa: E402
from vn_legal_validity.adapters.query import EDGE_NOTE, KGStore, QueryRefused  # noqa: E402

DEMO = Path(__file__).resolve().parents[1] / "examples" / "kg_query_demo"
_FLAT = ("app", "presets", "runs")             # the demo's own module names, which other code may use for its own
_saved = {name: sys.modules.pop(name) for name in _FLAT if name in sys.modules}
sys.path.insert(0, str(DEMO))
try:
    import app as demo_app  # noqa: E402
    import runs as demo_runs  # noqa: E402
    from presets import PRESETS, Preset, _succession  # noqa: E402
    from runs import scripted_run  # noqa: E402
finally:                                        # the folder leaves sys.path, and the flat names sys.modules
    sys.path.remove(str(DEMO))
    for name in _FLAT:
        sys.modules.pop(name, None)
    sys.modules.update(_saved)

ON = "2025-01-01"
CITED = "10/2012/QH13"
BASE = "http://127.0.0.1:8770"                  # the demo answers only to its own host names
SECRET, ENDPOINT = "SECRET123", "https://models.example.test/v1"


class Scripted(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):  # noqa: ARG002
        return self


class Boom(Scripted):
    def _generate(self, *args, **kwargs):
        raise RuntimeError(f"key {SECRET} refused by {ENDPOINT}/chat (sk-live-0123456789abcdef0123456789)")


def _client(app) -> TestClient:
    return TestClient(app, base_url=BASE)


def _call(name: str, args: dict, i: str) -> AIMessage:
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": i, "type": "tool_call"}])


def _model() -> Scripted:
    sql = f"SELECT doc_id, number FROM docs WHERE number = '{CITED}'"
    return Scripted(messages=iter([_call("describe_kg", {}, "c1"), _call("query_kg", {"sql": sql, "as_of": ON}, "c2"),
                                   AIMessage(content=f"Bộ luật Lao động {CITED} đã hết hiệu lực.")]))


@pytest.fixture(scope="module")
def store(idx_f, tmp_path_factory) -> Iterator[KGStore]:
    s = KGStore.open(idx_f, kg_dir=write_kg(tmp_path_factory.mktemp("kg")), cache_dir=tmp_path_factory.mktemp("views"))
    yield s
    s.close()


@pytest.fixture(scope="module")
def client(store, idx_f) -> TestClient:
    return _client(demo_app.create_app(store, idx_f))


def _ask(client: TestClient, body: dict) -> list[dict]:
    r = client.post("/api/ask", json=body)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/x-ndjson")
    return [json.loads(line) for line in r.text.splitlines()]


def test_info_lists_presets_and_pack(client, store) -> None:
    info = client.get("/api/info").json()
    assert (info["pack"], info["profile"]) == (store.name, store.profile)
    assert "docs" in info["views"] and "kg_legal_basis" in info["views"]
    assert info["kg"]["loaded"] and info["kg"]["documents"] > 0 and info["kg"]["edges_note"]
    assert info["live"] is False and info["model"] == {"configured": False, "name": None}
    assert [p["id"] for p in info["presets"]] == [p.id for p in PRESETS]
    assert {p["group"] for p in info["presets"]} == {"citizen", "civil_servant", "guard"}
    assert all(p["title"] and p["question"] and p["as_of"] and p["sql"] for p in info["presets"])


def test_query_returns_badged_table(client) -> None:
    r = client.post("/api/query", json={"sql": f"SELECT doc_id, number FROM docs WHERE number = '{CITED}'", "as_of": ON})
    assert r.status_code == 200
    table = r.json()
    assert table["columns"] == ["doc_id", "doc_id__state", "number"] and table["not_in_force"] == 1
    assert table["rows"][0][1] != "in_force" and table["rows"][0][2] == CITED


def test_query_refusal_is_400_with_rule(client) -> None:
    r = client.post("/api/query", json={"sql": "DROP TABLE docs", "as_of": ON})
    assert r.status_code == 400
    assert r.json()["refused"] == "statement" and r.json()["message"]


def test_notes_are_classified_by_kind(client) -> None:
    table = client.post("/api/query", json={"sql": "SELECT src_doc_id FROM kg_legal_basis", "as_of": "2030-01-01"}).json()
    kinds = {n["kind"]: n["text"] for n in table["notes"]}
    assert set(kinds) == {"stale", "coverage"}
    assert kinds["coverage"] == EDGE_NOTE.removeprefix("Note: ") and "days after the data" in kinds["stale"]


def test_ask_scripted_streams_step_result_answer_done(client) -> None:
    events = _ask(client, {"preset": "civil-ended-2025", "as_of": "2025-12-31"})
    assert [e["type"] for e in events] == ["step", "result", "answer", "done"]
    step, result, answer, done = events
    assert step["tool"] == "query_kg" and step["args"]["as_of"] == "2025-12-31"
    assert result["table"]["columns"] == ["doc_type", "n"] and result["refused"] is None
    assert "{" not in answer["text"] and isinstance(answer["citations"], list)
    assert (done["mode"], done["model"]) == ("scripted", None) and done["ms"] >= 0


def test_scripted_answer_carries_the_citation_check(store) -> None:
    preset = Preset("t", "citizen", "q", ON, f"SELECT doc_id, number FROM docs WHERE number = '{CITED}'",
                    "Có {n} dòng: Bộ luật Lao động {first}.")
    answer = list(scripted_run(store, preset))[2]
    assert answer["text"] == f"Có 1 dòng: Bộ luật Lao động {CITED}."
    cite = answer["citations"][0]
    assert cite["doc_id"] == "1012" and cite["state"] not in (None, "in_force")
    assert {"text", "doc_id", "state", "label", "suggestion"} <= set(cite)


def test_ask_scripted_refusal_shows_rule_and_still_answers(client) -> None:
    events = _ask(client, {"preset": "guard-delete", "as_of": ON})
    assert [e["type"] for e in events] == ["step", "result", "answer", "done"]
    assert events[1]["refused"]["rule"] == "statement" and events[1]["table"] is None
    assert "statement" in events[2]["text"]


def test_ask_scripted_rejects_free_questions(client) -> None:
    events = _ask(client, {"question": "Luật nào còn hiệu lực?", "as_of": ON})
    assert events == [{"type": "error", "message": "Scripted mode runs the presets; start the demo with --live to ask "
                                                    "your own questions."}]


def test_ask_rejects_unknown_preset_and_live_without_model(client) -> None:
    assert _ask(client, {"preset": "nope", "as_of": ON})[0]["type"] == "error"
    events = _ask(client, {"preset": "civil-ended-2025", "as_of": ON, "mode": "live"})
    assert [e["type"] for e in events] == ["error"] and "--live" in events[0]["message"]


def test_ask_live_with_fake_model(store, idx_f) -> None:
    live = _client(demo_app.create_app(store, idx_f, model=_model()))
    assert live.get("/api/info").json()["live"] is True
    events = _ask(live, {"question": "Bộ luật Lao động 10/2012 còn hiệu lực không?", "as_of": ON})
    assert [e["type"] for e in events] == ["step", "result", "step", "result", "answer", "done"]
    assert [e.get("tool") for e in events[:4]] == ["describe_kg", "describe_kg", "query_kg", "query_kg"]
    assert events[2]["args"]["as_of"] == ON and events[3]["table"]["not_in_force"] == 1
    answer = events[4]
    assert CITED in answer["text"] and answer["citations"][0]["state"] not in (None, "in_force")
    assert events[5]["mode"] == "live"


def test_ask_live_error_never_echoes_the_exception(store, idx_f, caplog) -> None:
    """The page gets a short message; the log gets the error's type and its message without the key, the endpoint or
    anything key-like."""
    live = _client(demo_app.create_app(store, idx_f, model=Boom(messages=iter([])), secrets=(SECRET, ENDPOINT)))
    with caplog.at_level(logging.ERROR, logger="kg_query_demo"):
        events = _ask(live, {"question": "q", "as_of": ON})
    assert events[-1]["type"] == "error" and SECRET not in json.dumps(events) and "sk-live" not in json.dumps(events)
    assert "run failed" in caplog.text and "RuntimeError" in caplog.text
    assert SECRET not in caplog.text and "models.example.test" not in caplog.text and "sk-live" not in caplog.text


def test_a_foreign_host_or_origin_is_refused_and_framing_denied(client, store, idx_f) -> None:
    """DNS rebinding: a page on another name that resolves to this machine sends its own Host; a page of another site
    posts with its own Origin; and no page may frame this one."""
    body = {"sql": "SELECT doc_id FROM docs", "as_of": ON}
    assert client.get("/api/info", headers={"host": "rebind.example:8770"}).status_code == 400
    assert client.post("/api/query", json=body, headers={"host": "rebind.example"}).status_code == 400
    for origin in ("http://evil.example", "null", "http://127.0.0.1:9999"):
        assert client.post("/api/query", json=body, headers={"origin": origin}).status_code == 403, origin
    ask = client.post("/api/ask", json={"preset": "civil-ended-2025", "as_of": ON}, headers={"origin": "http://e.example"})
    assert ask.status_code == 403
    assert client.post("/api/query", json=body, headers={"origin": BASE}).status_code == 200
    for host in ("localhost:8770", "127.0.0.1"):
        assert client.get("/api/info", headers={"host": host}).status_code == 200
    assert client.get("/").headers["x-frame-options"] == "DENY"
    assert client.get("/api/info").headers["x-frame-options"] == "DENY"
    v6 = TestClient(demo_app.create_app(store, idx_f, hosts=("::1",)), base_url="http://[::1]:8770")
    assert v6.post("/api/query", json=body, headers={"origin": "http://[::1]:8770"}).status_code == 200
    named = TestClient(demo_app.create_app(store, idx_f, hosts=("demo.lan",)), base_url="http://demo.lan:8770")
    assert named.get("/api/info").status_code == 200


def test_live_runs_stop_at_the_model_call_budget(store, idx_f) -> None:
    """The run's model calls are counted across the run, a subagent's included: a model that loops inside a subagent is
    stopped at the budget, with an error event."""
    made: list[int] = []

    def calls() -> Iterator[AIMessage]:
        yield _call("task", {"description": "Đọc describe_kg rồi trả lời.", "subagent_type": "general-purpose"}, "t0")
        for i in range(1, 200):                 # an end, so a missing budget fails the test instead of hanging it
            made.append(i)
            yield _call("describe_kg", {}, f"d{i}")

    live = _client(demo_app.create_app(store, idx_f, model=Scripted(messages=calls())))
    events = _ask(live, {"question": "q", "as_of": ON})
    assert events[-1] == {"type": "error", "message": demo_runs.BUDGET_MESSAGE}
    assert len(made) + 1 == demo_runs.MAX_MODEL_CALLS == 30


def test_as_of_is_checked_before_any_model_call(client, store, idx_f) -> None:
    made: list[int] = []

    class Counting(Scripted):
        def _generate(self, *args, **kwargs):
            made.append(1)
            return super()._generate(*args, **kwargs)

    live = _client(demo_app.create_app(store, idx_f, model=Counting(messages=iter([]))))
    for as_of in ("not a date", "2025-13-45", "x" * 200_000, ""):
        assert _ask(live, {"question": "q", "as_of": as_of}) == [{"type": "error", "message": demo_app.AS_OF_MESSAGE}]
    assert made == []
    assert _ask(client, {"preset": "civil-ended-2025", "as_of": "nope"})[0]["message"] == demo_app.AS_OF_MESSAGE
    assert _ask(client, {"preset": "civil-ended-2025", "as_of": "31/12/2025"})[0]["args"]["as_of"] == "2025-12-31"


def test_the_demo_leaves_no_trace_on_the_import_path() -> None:
    assert str(DEMO) not in sys.path
    assert all(sys.modules.get(name) is not module for name, module in (("app", demo_app), ("runs", demo_runs)))


@pytest.mark.parametrize("preset", PRESETS, ids=lambda p: p.id)
def test_preset_sql_passes_the_guard_or_is_refused_as_labelled(store, preset) -> None:
    if preset.group != "guard":
        assert store.query(preset.query_sql, preset.as_of).columns     # may return no rows on the synthetic pack
        return
    with pytest.raises(QueryRefused) as e:
        store.query(preset.query_sql, preset.as_of)
    assert e.value.rule == {"guard-delete": "statement", "guard-read-file": "table",
                            "guard-no-doc-id": "identity"}[preset.id]


def test_citizen_presets_list_only_successors_in_effect_on_the_date(store) -> None:
    """A successor not yet in effect on the question's date (not issued, or issued and not yet in force) is not listed;
    one in force is."""
    def successors(number: str, on: str) -> list:
        res = store.query(Preset("t", "citizen", "q", on, _succession(number), "{n}").query_sql, on)
        return [row[res.columns.index("successor_doc_id")] for row in res.rows]

    assert successors("8/2014/QH13", ON) == [None]              # its successor is not issued yet
    assert successors(CITED, ON) == ["4519"]
    assert successors(CITED, "2020-06-01") == [None]            # issued, not yet in force


def test_the_basis_preset_leaves_out_documents_not_issued(store) -> None:
    preset = next(p for p in PRESETS if p.id == "civil-land-2024-details")
    sql = preset.query_sql.replace("31/2024/QH15", "45/2019/QH14")     # the synthetic KG's laws with a legal basis
    assert store.query(sql, "2020-03-01").rows == []                   # its five decrees are not issued yet
    res = store.query(sql, "2021-01-01")
    assert [row[res.columns.index("state")] for row in res.rows] == ["in_force"] * 5


def test_preset_answers_fill(store) -> None:
    for p in PRESETS:
        assert p.answer.format(n=1, first="x", rule="y") and p.title and p.group in ("citizen", "civil_servant", "guard")


def test_static_files_are_offline() -> None:
    static = DEMO / "static"
    for f in static.iterdir():
        text = f.read_text(encoding="utf-8")
        assert not re.search(r"https?://", text), f.name
        assert "NVIDIA" not in text, f.name
    html = (static / "index.html").read_text(encoding="utf-8")
    assert 'href="styles.css"' in html and 'src="app.js"' in html


def test_the_page_is_served(client) -> None:
    r = client.get("/")
    assert r.status_code == 200 and "app.js" in r.text
    assert client.get("/app.js").status_code == 200 and client.get("/styles.css").status_code == 200


def test_live_needs_model_settings(tmp_path, capsys) -> None:
    env = tmp_path / ".env"
    env.write_text("", encoding="utf-8")
    assert demo_app.main(["--live", "--env-file", str(env), "--pack", "unused"]) == 2
    err = capsys.readouterr().err
    assert all(k in err for k in demo_app.ENV_KEYS)
    env.write_text("# c\nDEMO_MODEL=m\nDEMO_BASE_URL='u'\n", encoding="utf-8")
    assert demo_app.read_env(env) == {"DEMO_MODEL": "m", "DEMO_BASE_URL": "u"}
