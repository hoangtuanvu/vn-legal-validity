"""Article-level validity end to end: invented amending texts (tests/synth_texts.py) go through `pack build --texts`
with the real rules parser (vn_legal_validity.amendments, no stand-in), and the pack's article events then decide what
check_answer, state, article_state and the CLI say. Synthetic data only.

The scenarios, by amending text (tests/synth_texts.py) and the units the parser reads in it:

- 5/2025/TT-BMA (500, in force 2025-06-01) amends Thông tư 4/2024/TT-BMA (400, whose only article is Điều 1):
  khoản 2 Điều 1 amended, Điều 1a added, điểm b khoản 3 Điều 1 repealed from the date its instruction gives itself
  (2026-01-01), Điều 1 reworded; every instruction read.
- 7/2018/TT-BYY repeals Điều 3 of 7/2016/TT-BYY and has an instruction in a form the reader does not know ("Xóa
  Điều 4"): partly read.
- 8/2018/TT-BYY repeals Điều 6 of 8/2016/TT-BYY (twice: one change); every instruction read.
- 10/2018/TT-BYY amends khoản 1 Điều 2 of 10/2016/TT-BYY; every instruction read.
- 1/2018/TT-BYY amends khoản 1 Điều 4 of 1/2016/TT-BYY and replaces an annex (not an article unit): partly read.
- 3/2018/TT-BYY has no text in the dataset.
- Luật Mẫu Nhóm 59/2031/QH16 is three pack documents (one act): 3/2032/QH16 repeals its Điều 12 (the event sits on a
  vbpl.vn row) and 7/2033/QH16, naming it by name only, adds Điều 8a from 2033-07-01.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.synth_texts import REVISION, write_group_inputs, write_texts
from vn_legal_validity import amendments
from vn_legal_validity import article_events as AE
from vn_legal_validity.cli import main
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import OPTIONAL_FILES, build_pack, read_manifest, read_optional_table, read_table

COUNT_ON = "2026-12-09"


@pytest.fixture(scope="module")
def inputs(tmp_path_factory) -> tuple[Path, Path]:
    return write_group_inputs(tmp_path_factory.mktemp("e2e-inputs"))


@pytest.fixture(scope="module")
def art_pack(inputs, tmp_path_factory) -> Path:
    """Built as `pack build --texts` builds it: no ``parse`` argument, so the rules parser reads the texts."""
    kg, vb = inputs
    return build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", count_on=COUNT_ON,
                      out_dir=tmp_path_factory.mktemp("e2e-packs"),
                      texts_dir=write_texts(tmp_path_factory.mktemp("e2e-texts")))


@pytest.fixture(scope="module")
def plain_pack(inputs, tmp_path_factory) -> Path:
    """The same inputs without --texts: Layer 1."""
    kg, vb = inputs
    return build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", count_on=COUNT_ON,
                      out_dir=tmp_path_factory.mktemp("e2e-plain"))


@pytest.fixture(scope="module")
def idx(art_pack) -> ValidityIndex:
    return ValidityIndex.load(art_pack, verify=True)


# ------------------------------------------------------------------------------------------------- the build
def test_the_build_reads_the_texts_with_the_rules_parser(art_pack) -> None:
    m = read_manifest(art_pack)
    assert m["name"].endswith(f"+art-{REVISION[:7]}") and all(f in m["files"] for f in OPTIONAL_FILES)
    st = m["stats"]["articles"]
    assert st["method"] == amendments.METHOD and st["parse_errors"] == 0
    assert {"acting_documents", "with_text", "statuses", "changes", "by_op", "unparsed_by_reason",
            "dropped_unanchored", "dropped_unresolved", "act_groups_multi", "method"} <= set(st)
    assert st["unparsed_by_reason"] == {"annex": 1, "unrecognized": 1}
    ev = read_optional_table(art_pack, "article_events")
    assert ev is not None and set(ev["method"].to_list()) == {amendments.METHOD}
    rows = ev.filter(ev["acting_doc_id"] == "500").select(
        "affected_doc_id", "article_no", "clause", "point", "op", "effective_date", "acting_article_no").rows()
    assert rows == [("400", "1", "2", None, "amended", "2025-06-01", "1"),
                    ("400", "1a", None, None, "added", "2025-06-01", "1"),
                    ("400", "1", "3", "b", "repealed", "2026-01-01", "1"),      # the instruction's own date
                    ("400", "1", None, None, "wording", "2025-06-01", "1")]
    parses = {(a, f): s for a, f, s in read_optional_table(art_pack, "amendment_parses").select(
        "acting_doc_id", "affected_doc_id", "status").iter_rows()}
    assert {k: parses[k] for k in [("500", "400"), ("T18-8", "T16-8"), ("T18-10", "T16-10"), ("T18-1", "T16-1"),
                                   ("T18-3", "T16-3"), ("T18-2", "T16-2"), ("T18-4", "T16-4"), ("A59", "vbpl:G1"),
                                   ("A60", "L59")]} == {
        ("500", "400"): "parsed", ("T18-8", "T16-8"): "parsed", ("T18-10", "T16-10"): "parsed",
        ("T18-1", "T16-1"): "partial", ("T18-3", "T16-3"): "no_text", ("T18-2", "T16-2"): "no_items",
        ("T18-4", "T16-4"): "unresolved", ("A59", "vbpl:G1"): "parsed", ("A60", "L59"): "parsed"}
    assert AE.publish_problems(art_pack, OPTIONAL_FILES) == []      # ids, numbers, codes and dates only


def test_the_index_and_the_build_share_the_act_groups(art_pack, idx) -> None:
    built = AE.act_groups(read_table(art_pack, "documents"))
    loaded = idx._act_groups()
    assert (built.of, built.members, built.split, built.by_type) == (loaded.of, loaded.members, loaded.split,
                                                                     loaded.by_type)
    assert set(idx.act_group("L59")) == {"L59", "vbpl:G1", "vbpl:G2"} and idx.act_group("L59")[0] == "L59"
    assert idx.act_group("vbpl:QX1") == ("vbpl:QX1",)          # one local number, two provinces: two acts


# -------------------------------------------------------------------------------------------- check_answer
CASES = [
    # (date, citation, flag, article state, verified, what the suggestion says)
    ("2019-01-01", "Điều 6 Thông tư 8/2016/TT-BYY", "article_repealed", "repealed", True,
     "Điều 6 Thông tư 8/2016/TT-BYY bị bãi bỏ từ 2018-03-01 (Điều 1 Thông tư 8/2018/TT-BYY)."),
    ("2025-07-01", "khoản 2 Điều 1 Thông tư 4/2024/TT-BMA", "article_amended", "amended", True,
     "Khoản 2 Điều 1 Thông tư 4/2024/TT-BMA đã được sửa đổi, bổ sung từ 2025-06-01 (Điều 1 Thông tư 5/2025/TT-BMA): "
     "dẫn chiếu nội dung đã sửa đổi."),
    ("2025-07-01", "Điều 1a Thông tư 4/2024/TT-BMA", "article_amended", "amended", True,
     "Điều 1a Thông tư 4/2024/TT-BMA được bổ sung từ 2025-06-01"),
    ("2019-01-01", "Điều 2 Thông tư 1/2016/TT-BYY", "article_unverified", "unverified", False,
     "Văn bản đã được sửa đổi một phần (Thông tư 1/2018/TT-BYY từ 2018-03-01); dữ liệu chưa cho biết Điều 2 có bị "
     "thay đổi không: kiểm tra trước khi dẫn chiếu."),
    ("2019-01-01", "Điều 2 Thông tư 3/2016/TT-BYY", "article_unverified", "unverified", False,
     "(Thông tư 3/2018/TT-BYY từ 2018-03-01)"),
    ("2019-01-01", "Điều 5 Thông tư 10/2016/TT-BYY", "ok", "in_force", True, None),
    ("2025-01-01", "Điều 1 Thông tư 4/2024/TT-BMA", "ok", "in_force", True, None),     # before the amendment
    ("2025-07-01", "Điều 5 Thông tư 4/2024/TT-BMA", "phantom_article", "absent", True,
     "Thông tư 4/2024/TT-BMA không có Điều 5."),
    ("2025-05-01", "Điều 1a Thông tư 4/2024/TT-BMA", "phantom_article", "not_yet", True,
     "chưa có tại ngày 2025-05-01: được bổ sung từ 2025-06-01 (Điều 1 Thông tư 5/2025/TT-BMA)."),
    # one act, three documents: the repeal recorded on a vbpl.vn row counts for the ViLeOn document the name cites
    ("2033-01-01", "Điều 12 Luật Mẫu Nhóm", "article_repealed", "repealed", True,
     "Điều 12 Luật Mẫu Nhóm 59/2031/QH16 bị bãi bỏ từ 2032-07-01 (Điều 1 Luật 3/2032/QH16)."),
    ("2033-01-01", "Điều 8a Luật Mẫu Nhóm", "phantom_article", "not_yet", True, "được bổ sung từ 2033-07-01"),
    ("2033-01-01", "Điều 8 Luật Mẫu Nhóm", "article_amended", "amended", True,
     "Điều 8 Luật Mẫu Nhóm 59/2031/QH16 có khoản 3 đã được sửa đổi, bổ sung hoặc bãi bỏ từ 2032-07-01"),
    # the act rewords the article from 2025-06-01 and repeals its point from the date the instruction gives itself:
    # before that date the point is reworded only (a caution, not stale); from it the point is repealed, and stays so
    ("2025-07-01", "điểm b khoản 3 Điều 1 Thông tư 4/2024/TT-BMA", "article_amended", "amended", True,
     "từ 2025-06-01 (Điều 1 Thông tư 5/2025/TT-BMA)"),
    ("2026-06-01", "điểm b khoản 3 Điều 1 Thông tư 4/2024/TT-BMA", "article_repealed", "repealed", True,
     "Điểm b khoản 3 Điều 1 Thông tư 4/2024/TT-BMA bị bãi bỏ từ 2026-01-01 (Điều 1 Thông tư 5/2025/TT-BMA)."),
]


@pytest.mark.parametrize(("on", "cited", "flag", "state", "verified", "says"), CASES,
                         ids=[f"{c[2]}-{c[1]}-{c[0]}" for c in CASES])
def test_check_answer_on_the_built_pack(idx, on, cited, flag, state, verified, says) -> None:
    rep = idx.check_answer(f"Theo {cited}, quy định như sau.", on)
    [c] = rep.citations
    assert c.flag == flag and c.article_validity is not None
    av = c.article_validity
    assert (av.state, av.complete) == (state, verified)
    if says is None:
        assert c.suggestion is None
    else:
        assert says in (c.suggestion or "")
    assert (rep.ok, bool(rep.stale), bool(rep.cautions)) == (
        flag in ("ok", "article_amended", "article_unverified"), flag == "article_repealed",
        flag in ("article_amended", "article_unverified"))


def test_article_state_and_the_changes_behind_it(idx) -> None:
    av = idx.article_state("T16-8", "6", on="2019-01-01")
    assert av.state == "repealed" and av.complete and av.unparsed == ()
    [ch] = av.changes
    assert (ch.acting_doc_id, ch.acting_label, ch.acting_article_no, ch.op, ch.effective_date) == (
        "T18-8", "Thông tư 8/2018/TT-BYY", "1", "repealed", "2018-03-01")
    assert idx.article_state("T16-8", "6", on="2018-01-01").state == "in_force"     # before the repeal
    assert idx.article_state("T16-1", "2", on="2019-01-01").unparsed == ("T18-1",)
    assert idx.article_state("400", "1", clause="3", point="b", on="2025-07-01").state == "amended"
    assert idx.article_state("400", "1", clause="3", point="b", on="2026-06-01").state == "repealed"
    assert idx.article_state("T16-8", "6", on="2014-01-01").state == "not_applicable"   # not yet issued
    assert [c.change_id for c in idx.article_changes("L59")] == ["A59:0001", "A59:0002", "A60:0001"]


def test_one_answer_with_every_flag_and_its_repair_prompt(idx) -> None:
    text = ("Theo Điều 6 Thông tư 8/2016/TT-BYY và khoản 2 Điều 2 Thông tư 1/2016/TT-BYY, cùng Điều 5 Thông tư "
            "10/2016/TT-BYY, việc này được thực hiện.")
    rep = idx.check_answer(text, "2019-01-01")
    assert [c.flag for c in rep.citations] == ["article_repealed", "article_unverified", "ok"]
    assert [c.flag for c in rep.stale] == ["article_repealed"] and [c.flag for c in rep.cautions] == [
        "article_unverified"]
    assert [c.clause for c in rep.citations] == [None, "2", None]
    prompt = idx.repair_prompt(rep)
    assert prompt is not None and "Điều 6 Thông tư 8/2016/TT-BYY" in prompt
    assert "Điều 1 Thông tư 8/2018/TT-BYY" in prompt and "2018-03-01" in prompt
    assert "Thông tư 1/2016/TT-BYY" not in prompt              # a caution never asks for a repair
    caution_only = idx.check_answer("Theo khoản 2 Điều 2 Thông tư 1/2016/TT-BYY.", "2019-01-01")
    assert caution_only.ok and idx.repair_prompt(caution_only) is None


def test_an_acknowledged_amendment_is_not_a_caution_but_a_repeal_stays_stale(idx) -> None:
    ack = idx.check_answer("Theo khoản 2 Điều 1 Thông tư 4/2024/TT-BMA (được sửa đổi, bổ sung bởi Thông tư số "
                           "5/2025/TT-BMA), việc này được thực hiện.", "2025-07-01")
    assert [c.flag for c in ack.citations if c.article] == ["ok"]
    rep = idx.check_answer("Theo Điều 6 Thông tư 8/2016/TT-BYY (được sửa đổi, bổ sung bởi Thông tư số "
                           "8/2018/TT-BYY).", "2019-01-01")
    assert [c.flag for c in rep.citations if c.article] == ["article_repealed"]


def test_layer_one_and_profile_vileon_on_the_same_inputs(plain_pack, art_pack) -> None:
    """Without the article files the pack cannot tell: a citation into a partly changed document is a caution (never
    ok, never stale), and profile vileon keeps the v0.3 verdicts on either pack."""
    plain = ValidityIndex.load(plain_pack)
    assert plain.article_level is False
    for on, cited in (("2019-01-01", "Điều 6 Thông tư 8/2016/TT-BYY"), ("2019-01-01", "Điều 5 Thông tư 10/2016/TT-BYY"),
                      ("2025-07-01", "Điều 5 Thông tư 4/2024/TT-BMA")):
        [c] = plain.check_answer(f"Theo {cited}.", on).citations
        assert c.flag == "article_unverified", cited
    for pack in (plain_pack, art_pack):
        v = ValidityIndex.load(pack, profile="vileon")
        [c] = v.check_answer("Theo Điều 6 Thông tư 8/2016/TT-BYY.", "2019-01-01").citations
        assert c.flag == "ok" and c.article_validity is None


# --------------------------------------------------------------------------------------------------- the CLI
def _answer(tmp_path: Path, text: str) -> str:
    f = tmp_path / "answer.txt"
    f.write_text(text, encoding="utf-8")
    return str(f)


def test_cli_check_exits_1_on_a_repealed_or_phantom_article_and_0_on_cautions(art_pack, tmp_path, capsys) -> None:
    assert main(["check", "--pack", str(art_pack), "--on", "2019-01-01",
                 _answer(tmp_path, "Theo Điều 6 Thông tư 8/2016/TT-BYY, quy định như sau.")]) == 1
    out = capsys.readouterr().out
    assert "article_repealed" in out and "bị bãi bỏ từ 2018-03-01 (Điều 1 Thông tư 8/2018/TT-BYY)" in out
    assert main(["check", "--pack", str(art_pack), "--on", "2025-07-01",
                 _answer(tmp_path, "Theo Điều 5 Thông tư 4/2024/TT-BMA.")]) == 1
    assert "phantom_article" in capsys.readouterr().out
    assert main(["check", "--pack", str(art_pack), "--on", "2025-07-01", "--json",
                 _answer(tmp_path, "Theo khoản 2 Điều 1 Thông tư 4/2024/TT-BMA và Điều 2 Thông tư 1/2016/TT-BYY.")]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["cautions"] == 2 and report["ok"] is True
    assert main(["check", "--pack", str(art_pack), "--on", "2019-01-01",
                 _answer(tmp_path, "Theo Điều 5 Thông tư 10/2016/TT-BYY.")]) == 0
    assert "caution" not in capsys.readouterr().out


def test_cli_state_names_the_article(art_pack, capsys) -> None:
    assert main(["state", "--pack", str(art_pack), "--on", "2019-01-01", "Điều 6 Thông tư 8/2016/TT-BYY"]) == 0
    out = capsys.readouterr().out
    assert "article repealed: Điều 6 Thông tư 8/2016/TT-BYY bị bãi bỏ từ 2018-03-01 (Điều 1 Thông tư 8/2018/TT-BYY)" \
        in out
    assert main(["state", "--pack", str(art_pack), "--on", "2019-01-01", "--json",
                 "khoản 1 Điều 2 Thông tư 10/2016/TT-BYY"]) == 0
    art = json.loads(capsys.readouterr().out)["article"]
    assert (art["state"], art["article"], art["clause"], art["complete"]) == ("amended", "2", "1", True)
    assert [c["change_id"] for c in art["changes"]] == ["T18-10:0001"]
    assert main(["state", "--pack", str(art_pack), "--on", "2019-01-01", "--json", "Thông tư 10/2016/TT-BYY"]) == 0
    assert "article" not in json.loads(capsys.readouterr().out)          # no article named: no article key


def test_cli_selftest_pack_info_and_doctor(art_pack, capsys) -> None:
    # the known article answer cites a document this synthetic pack does not hold: skipped, the rest passes
    assert main(["selftest", "--pack", str(art_pack)]) == 0
    assert capsys.readouterr().out.count("PASS") == 5
    assert main(["pack", "info", str(art_pack)]) == 0
    assert "article events: 18 changes" in capsys.readouterr().out
    assert main(["doctor", "--pack", str(art_pack)]) in (0, 1)
    assert "article events" in capsys.readouterr().out


def test_the_gate_refuses_a_pack_that_drops_the_article_level(art_pack, plain_pack) -> None:
    from vn_legal_validity.pack import gate_packs

    dropped = gate_packs(art_pack, plain_pack, on=COUNT_ON)
    check = next(c for c in dropped["checks"] if c["check"] == "article level")
    assert not dropped["passed"] and not check["passed"] and "build it with --texts" in check["detail"]
    kept = gate_packs(art_pack, art_pack, on=COUNT_ON)
    assert kept["passed"] and next(c for c in kept["checks"] if c["check"] == "article level")["passed"]
    added = gate_packs(plain_pack, art_pack, on=COUNT_ON)       # nothing to keep: no such check
    assert added["passed"] and all(c["check"] != "article level" for c in added["checks"])
    assert added["diff"]["article_events"]["added"] == 18
