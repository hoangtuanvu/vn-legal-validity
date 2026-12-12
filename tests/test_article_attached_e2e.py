"""D1 end to end: a regulation issued with a decision, whose articles share their numbers with the decision's own.

An invented provincial decision (Quyết định 15/2031/QĐ-UBND, three articles of its own) issues a regulation ("Quy định
… ban hành kèm theo Quyết định số 15/2031/QĐ-UBND"); a later invented decision (22/2033/QĐ-UBND, in force from
2033-05-15) repeals Điều 2 and Điều 7 of that regulation. The texts go through `pack build --texts` with the real rules
parser (no stand-in), and the pack's article events then decide what check_answer, article_state and the CLI say:

- the build writes both changes with ``attached`` true, and the pair is parsed (every instruction read);
- Điều 2 (at or below index.ATTACHED_OWN_MAX, where the decision's own articles share the numbers) is a caution that
  names the regulation and asks which Điều 2 the citation means (never that the decision's own is unaffected),
  never ``article_repealed``;
- Điều 7 (above it) is ``article_repealed`` from 2033-05-15, as any other change: `check` exits 1.

Synthetic data only: every number, name and sentence is invented.
"""

from __future__ import annotations

import json
from pathlib import Path

import polars as pl
import pytest

from tests.synth import vbpl_tables, vileon_tables
from vn_legal_validity.cli import main
from vn_legal_validity.index import ATTACHED_OWN_MAX, ValidityIndex
from vn_legal_validity.pack import build_pack, read_manifest, read_optional_table
from vn_legal_validity.vendor import vnlegal_text as V

REVISION = "fedcba9876543210fedcba9876543210fedcba98"       # a made-up texts revision (the snapshot folder's name)
ISSUER = "Ủy ban nhân dân tỉnh Mẫu"
DECISION, AMENDING = "D90", "A91"
REGULATION = "Quy định về quản lý mẫu ban hành kèm theo Quyết định số 15/2031/QĐ-UBND"
AMENDING_TEXT = "\n".join([
    "ỦY BAN NHÂN DÂN TỈNH MẪU", "Số: 22/2033/QĐ-UBND", "Mẫu, ngày 01 tháng 5 năm 2033",
    f"QUYẾT ĐỊNH Sửa đổi, bổ sung một số điều của {REGULATION}",
    f"Điều 1. Sửa đổi, bổ sung một số điều của {REGULATION} ngày 01 tháng 3 năm 2031 của {ISSUER}",
    "1. Bãi bỏ Điều 2.", "2. Bãi bỏ Điều 7.",
    "Điều 2. Hiệu lực thi hành", "Quyết định này có hiệu lực từ ngày 15 tháng 5 năm 2033.",
    "Điều 3. Trách nhiệm thi hành", "Chánh Văn phòng Ủy ban nhân dân tỉnh chịu trách nhiệm thi hành Quyết định này."])
ON = "2034-01-01"


def _inputs(root: Path) -> tuple[Path, Path, Path]:
    """tests/synth.py's world plus the two decisions, the decision's own three articles, ViLeOn's document-level event
    (the amending decision amends the decision) and a texts dataset holding the amending decision's text."""
    vt = vileon_tables()
    docs = vt["documents"]
    rows = [(DECISION, "15/2031/QĐ-UBND", f"Quyết định ban hành {REGULATION.split(' ban hành')[0]}", "2031-03-01",
             "2031-03-15", "in_force_amended"),
            (AMENDING, "22/2033/QĐ-UBND", f"Quyết định sửa đổi, bổ sung một số điều của {REGULATION}", "2033-05-01",
             "2033-05-15", "in_force")]
    extra = pl.DataFrame([{
        "doc_id": d, "doc_number": n, "doc_number_key": V.docnum_key(n), "doc_type_vi": "Quyết định", "title_vi": t,
        "title_core": t, "issue_date": iss, "effective_date": eff, "expiry_date": None, "validity": val,
        "in_force": True, "status_text_conflict": False, "legal_force_rank": 1, "url": f"https://example.invalid/{d}"}
        for d, n, t, iss, eff, val in rows], schema=docs.schema)
    arts = vt["articles"]
    own = pl.DataFrame([{"article_id": f"{DECISION}::dieu-{no}", "doc_id": DECISION, "article_no": no,
                         "segment": "main", "heading": f"Điều {no}", "position": i}
                        for i, no in enumerate(("1", "2", "3"))], schema=arts.schema)
    changes = vt["changes"]
    event = pl.DataFrame([{"change_id": f"{AMENDING}-amended-{DECISION}", "acting_doc_id": AMENDING,
                           "affected_doc_id": DECISION, "kind": "amended", "effective_date": "2033-05-15",
                           "evidence": "(synthetic evidence)"}], schema=changes.schema)
    vt = {**vt, "documents": pl.concat([docs, extra]), "articles": pl.concat([arts, own]),
          "changes": pl.concat([changes, event])}
    kg, vb, texts = root / "vileon-kg", root / "vbpl", root / "texts" / REVISION
    for d in (kg, vb, texts):
        d.mkdir(parents=True)
    for name, df in vt.items():
        df.write_parquet(kg / f"{name}.parquet")
    meta, rels = vbpl_tables()
    meta.write_parquet(vb / "metadata.parquet")
    rels.write_parquet(vb / "relationships.parquet")
    pl.DataFrame([{"id": AMENDING, "doc_number": "22/2033/QĐ-UBND", "vn_text": AMENDING_TEXT}]).write_parquet(
        texts / "documents-00000-of-00001.parquet")
    return kg, vb, texts


@pytest.fixture(scope="module")
def pack(tmp_path_factory) -> Path:
    kg, vb, texts = _inputs(tmp_path_factory.mktemp("d1-inputs"))
    return build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", count_on="2026-12-09",
                      out_dir=tmp_path_factory.mktemp("d1-pack"), texts_dir=texts)


@pytest.fixture(scope="module")
def idx(pack) -> ValidityIndex:
    return ValidityIndex.load(pack, verify=True)


def test_the_build_writes_the_regulation_s_units_with_their_flag(pack) -> None:
    ev = read_optional_table(pack, "article_events").filter(pl.col("acting_doc_id") == AMENDING)
    assert ev.select("affected_doc_id", "article_no", "clause", "op", "effective_date", "attached").rows() == [
        (DECISION, "2", None, "repealed", "2033-05-15", True), (DECISION, "7", None, "repealed", "2033-05-15", True)]
    parses = read_optional_table(pack, "amendment_parses").filter(pl.col("acting_doc_id") == AMENDING)
    assert parses.select("affected_doc_id", "status", "n_changes").rows() == [(DECISION, "parsed", 2)]
    stats = read_manifest(pack)["stats"]["articles"]
    assert stats["attached"] == 2 and "attached_regulation" not in stats["unparsed_by_reason"]


def test_a_low_article_of_the_regulation_is_a_caution_that_spares_the_decision_s_own(idx) -> None:
    assert ATTACHED_OWN_MAX == 5
    [c] = idx.check_answer("Theo Điều 2 Quyết định 15/2031/QĐ-UBND, trình tự như sau.", ON).citations
    assert c.flag == "article_unverified" and c.article_validity is not None
    assert "ban hành kèm theo" in c.suggestion and "cần xác định Điều 2 được dẫn chiếu" in c.suggestion
    assert "không bị ảnh hưởng" not in c.suggestion     # the decision's own Điều 2 may be the one changed
    assert c.article_validity.state == "unverified" and c.article_validity.complete
    assert [(ch.article_no, ch.op, ch.attached) for ch in c.article_validity.changes] == [("2", "repealed", True)]


def test_an_article_above_the_decision_s_own_numbers_is_repealed(idx) -> None:
    report = idx.check_answer("Theo Điều 7 Quyết định 15/2031/QĐ-UBND, trình tự như sau.", ON)
    [c] = report.citations
    assert c.flag == "article_repealed" and not report.ok
    assert c.suggestion == ("Điều 7 Quyết định 15/2031/QĐ-UBND bị bãi bỏ từ 2033-05-15 "
                            "(Điều 1 Quyết định 22/2033/QĐ-UBND).")
    assert idx.article_state(DECISION, "7", on=ON).state == "repealed"


def test_before_the_repeal_neither_is_stale_nor_phantom(idx) -> None:
    """Before 2033-05-15 the decision's own Điều 2 is verified; its list has no Điều 7, but the regulation issued with
    it has one (a later act changes it), so Điều 7 is a caution that says whose article it is, never a phantom."""
    cites = {c.article: c for c in idx.check_answer(
        "Theo Điều 2 và Điều 7 Quyết định 15/2031/QĐ-UBND.", "2032-06-01").citations}
    assert cites["2"].flag == "ok"
    assert cites["7"].flag == "article_unverified" and cites["7"].suggestion.startswith(
        "Điều 7 là điều của văn bản ban hành kèm theo Quyết định 15/2031/QĐ-UBND, không phải của chính Quyết định "
        "15/2031/QĐ-UBND; dữ liệu chưa cho biết Điều 7 có bị thay đổi tại ngày 2032-06-01 không")
    assert "không có Điều 7 trong văn bản gốc" not in cites["7"].suggestion


def test_the_cli_exits_1_on_the_repealed_article_and_0_on_the_caution(pack, tmp_path, capsys) -> None:
    answer = tmp_path / "answer.txt"
    answer.write_text("Theo Điều 7 Quyết định 15/2031/QĐ-UBND, trình tự như sau.", encoding="utf-8")
    assert main(["check", "--pack", str(pack), "--on", ON, str(answer)]) == 1
    assert "article_repealed" in capsys.readouterr().out
    answer.write_text("Theo Điều 2 Quyết định 15/2031/QĐ-UBND, trình tự như sau.", encoding="utf-8")
    assert main(["check", "--pack", str(pack), "--on", ON, "--json", str(answer)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] is True and report["cautions"] == 1


def test_rest_carries_the_flag_and_annotate_gives_the_article_verdict(idx) -> None:
    pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    from vn_legal_validity.adapters.server import create_app

    client = TestClient(create_app(idx))
    art = client.get("/v1/state", params={"ref": "Điều 2 Quyết định 15/2031/QĐ-UBND", "on": ON}).json()["article"]
    assert art["state"] == "unverified" and [(c["article_no"], c["attached"]) for c in art["changes"]] == [("2", True)]
    [hit] = client.post("/v1/annotate", json={"hits": ["Điều 7 Quyết định 15/2031/QĐ-UBND"], "on": ON}).json()
    assert hit["article_validity"]["state"] == "repealed" and "bị bãi bỏ từ 2033-05-15" in hit["badge"]
