"""Findings of the consumer review in the core: answer citations (citations.py, index.py), the commands and the adapters.

Each test is one finding, ``xfail(strict=True)`` until it is fixed; the records (scenario, evidence, suggested fix) are
in the consumer review's findings file. Synthetic data only: tests/synth_articles.py's world, where Nghị định
803/2024/NĐ-CP (C803) repeals Điều 6 of Nghị định 801/2019/NĐ-CP (A801, articles 1-12) from 2025-01-01, and C803 is
known article by article (its parse row is ``parsed``).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.fakes import FakeIndex
from tests.synth_articles import world_index, write_article_pack
from vn_legal_validity.cli import main
from vn_legal_validity.types import ValidityIndexProtocol

ON = "2025-06-01"
EVENTS = [("C803", "A801", "amended", "2025-01-01")]
CHANGES = [("C803", "A801", "6", None, None, "repealed", "2025-01-01", "52")]
PARSES = [("C803", "A801", "parsed", 1)]
ETH = "Ð"            # the Latin capital eth "Ð", drawn like "Đ" (U+0110) and common in converted Vietnamese text


@pytest.fixture(scope="module")
def world(fused_pack):
    return world_index(fused_pack, events=EVENTS, changes=CHANGES, parses=PARSES)


@pytest.fixture(scope="module")
def world_pack(fused_pack, tmp_path_factory) -> Path:
    return write_article_pack(fused_pack, tmp_path_factory.mktemp("cons-core") / "pack", events=EVENTS,
                              changes=CHANGES, parses=PARSES)


def _verdicts(idx, text: str) -> list[tuple[str, str | None]]:
    return [(c.flag, c.article) for c in idx.check_answer(text, ON).citations]


# --------------------------------------------------------------------------------- answers: how articles are cited
# CONS-1: fixed (citations.normalize_answer reads Ð as Đ in the fused profiles)
@pytest.mark.parametrize("text", [
    f"Theo {ETH}iều 6 Nghị định 801/2019/NĐ-CP, quy định như sau.",
    f"Theo Điều 6 Nghị định 801/2019/N{ETH}-CP, quy định như sau.",
])
def test_cons_1_a_latin_eth_reads_as_d_with_stroke(world, text) -> None:
    assert _verdicts(world, text) == [("article_repealed", "6")]


# CONS-2: fixed (the fused reading expands lists and ranges, bounded)
@pytest.mark.parametrize("text", [
    "Theo các Điều 5, 6 và 7 Nghị định 801/2019/NĐ-CP, quy định như sau.",
    "Theo Điều 5, 6 và 7 Nghị định 801/2019/NĐ-CP, quy định như sau.",
    "Theo các điều 5, 6 và 7 của Nghị định 801/2019/NĐ-CP, quy định như sau.",
    "Theo quy định từ Điều 5 đến Điều 7 Nghị định 801/2019/NĐ-CP, như sau.",
])
def test_cons_2_article_lists_and_ranges_are_checked_article_by_article(world, text) -> None:
    assert ("article_repealed", "6") in _verdicts(world, text)


# CONS-3: fixed (the fused reading reads capitals, the article first and an article in brackets after its law)
@pytest.mark.parametrize("text", [
    "THEO ĐIỀU 6 NGHỊ ĐỊNH 801/2019/NĐ-CP, QUY ĐỊNH NHƯ SAU.",
    "Theo Điều 6 khoản 2 Nghị định 801/2019/NĐ-CP, quy định như sau.",
    "Theo Nghị định 801/2019/NĐ-CP (Điều 6), quy định như sau.",
])
def test_cons_3_other_article_citation_forms(world, text) -> None:
    assert [flag for flag, _ in _verdicts(world, text)] == ["article_repealed"]


# ------------------------------------------------------------------------------------------------- profile vileon
# CONS-4: fixed (strict xfail removed)
def test_cons_4_profile_vileon_gives_no_article_verdict_where_check_gives_none(world_pack, tmp_path, capsys) -> None:
    cited = "Điều 6 Nghị định 801/2019/NĐ-CP"
    answer = tmp_path / "answer.txt"
    answer.write_text(f"Theo {cited}, quy định như sau.", encoding="utf-8")
    assert main(["check", str(answer), "--pack", str(world_pack), "--profile", "vileon", "--on", ON, "--json"]) == 0
    [c] = json.loads(capsys.readouterr().out)["report"]["citations"]
    assert c["flag"] == "ok" and c["article_validity"] is None          # profile vileon keeps v0.3's verdicts
    assert main(["state", cited, "--pack", str(world_pack), "--profile", "vileon", "--on", ON, "--json"]) == 0
    article = json.loads(capsys.readouterr().out).get("article")
    # today: {"state": "unverified", "unparsed": ["C803"], ...}: a caution check never gives, naming C803 (parsed)
    assert article is None


# ---------------------------------------------------------------------------------------------- the commands
# CONS-5: fixed (changes prints the date error and exits 2)
@pytest.mark.parametrize("dates", [["--since", "2025-99-01"], ["--since", "2025-01-01", "--until", "giữa tháng"]])
def test_cons_5_changes_refuses_an_unreadable_date_like_the_other_commands(fused_pack, dates, capsys) -> None:
    assert main(["changes", *dates, "--pack", str(fused_pack)]) == 2
    assert "không hợp lệ" in capsys.readouterr().err


# CONS-6: fixed (state and resolve exit 2 when no pack loads)
@pytest.mark.parametrize("command", ["state", "resolve"])
def test_cons_6_a_pack_that_cannot_be_loaded_is_exit_2(command, tmp_path, capsys) -> None:
    assert main([command, "45/2019/QH14", "--pack", str(tmp_path / "no-pack-here")]) == 2
    assert "no pack" in capsys.readouterr().err


# ------------------------------------------------------------------------------------------------ the REST service
# CONS-11: fixed (the REST routes list their error answers; docs/openapi.json regenerated)
def test_cons_11_the_openapi_document_lists_the_400_and_404_answers() -> None:
    pytest.importorskip("fastapi")
    from vn_legal_validity.adapters.server import create_app

    spec = create_app(FakeIndex()).openapi()
    responses = {(path, method): set(op.get("responses", {})) for path, ops in spec["paths"].items()
                 for method, op in ops.items()}
    assert {"400", "404"} <= responses[("/v1/state", "get")]
    for route in (("/v1/resolve", "get"), ("/v1/annotate", "post"), ("/v1/check", "post"), ("/v1/changes", "get")):
        assert "400" in responses[route], route


# CONS-12: fixed (/v1/state answers 400 to a clause or point without an article)
def test_cons_12_a_clause_without_its_article_is_a_400(world) -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from vn_legal_validity.adapters.server import create_app

    client = TestClient(create_app(world))
    for params in ({"doc_id": "A801", "on": ON, "clause": "2"}, {"doc_id": "A801", "on": ON, "point": "a"},
                   {"ref": "Nghị định 801/2019/NĐ-CP", "on": ON, "clause": "2"}):
        r = client.get("/v1/state", params=params)
        assert r.status_code == 400, (params, r.status_code, r.json().get("article"))


# ------------------------------------------------------------------------------------------------ the public API
class Index032:
    """A third-party index written against v0.3.2's ValidityIndexProtocol: every member it had, nothing newer."""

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


# CONS-13: fixed (strict xfail removed)
def test_cons_13_an_index_written_for_v032_still_satisfies_the_protocol() -> None:
    assert not hasattr(Index032(), "article_state")
    assert isinstance(Index032(), ValidityIndexProtocol)
