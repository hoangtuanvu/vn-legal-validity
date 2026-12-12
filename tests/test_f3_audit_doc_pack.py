"""Findings of the document-level audit in the pack area: what the builder keeps of vbpl.vn's relationships, seen through the
document-level state of an act stored as several documents (records: the audit's findings file, ids AD-n).

The pack is built (pack.build_pack) from the synthetic inputs of tests/synth.py plus one invented act and one invented
repealing act; every document, number, title and date added here is invented. A passing test checks the world the
strict xfail rests on.
"""

from __future__ import annotations

from pathlib import Path

import polars as pl
import pytest

from tests.synth import vbpl_tables, vileon_tables
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import build_pack, read_manifest
from vn_legal_validity.vendor import vnlegal_text as V

ON = "2026-12-09"
NUMBER = "955/1999/TTLT-BMQ-BMR"
TITLE = "hướng dẫn điều chỉnh mức trợ cấp mẫu chín trăm năm mươi lăm"
REF = f"Thông tư liên tịch {NUMBER}"


def _inputs(root: Path) -> tuple[Path, Path]:
    """tests/synth.py's two inputs plus: a joint circular ViLeOn holds without a validity (the crosswalk pairs neither
    of the two vbpl.vn records of it, both "Còn hiệu lực"), and a circular whose title says it repeals documents, which
    vbpl.vn links to one of the records by a "Bãi bỏ" relationship, in force on 2020-02-01."""
    kg, vb = root / "vileon-kg", root / "vbpl"
    kg.mkdir(parents=True)
    vb.mkdir(parents=True)
    tables = vileon_tables()
    tables["documents"] = pl.concat([tables["documents"], pl.DataFrame([{
        "doc_id": "AD1V", "doc_number": NUMBER, "doc_number_key": V.docnum_key(NUMBER),
        "doc_type_vi": "Thông tư liên tịch", "title_vi": f"Thông tư liên tịch {NUMBER} {TITLE}", "title_core": None,
        "issue_date": "1999-12-29", "effective_date": "2000-01-01", "expiry_date": None, "validity": "unknown",
        "in_force": False, "status_text_conflict": False, "legal_force_rank": 1,
        "url": "https://example.invalid/AD1V"}])], how="diagonal_relaxed")
    for name, df in tables.items():
        df.write_parquet(kg / f"{name}.parquet")
    meta, rels = vbpl_tables()

    def row(vid: str, number: str, typ: str, title: str, issued: str, eff: str, issuer: str) -> dict:
        return {"id": vid, "title": title, "so_ky_hieu": number, "ngay_ban_hanh": issued, "loai_van_ban": typ,
                "ngay_co_hieu_luc": eff, "ngay_het_hieu_luc": None, "co_quan_ban_hanh": issuer,
                "pham_vi": "Trung ương", "tinh_trang_hieu_luc": "Còn hiệu lực"}

    meta = pl.concat([meta, pl.DataFrame([
        row("AD1a", NUMBER, "Thông tư liên tịch", f"Thông tư liên tịch số {NUMBER} {TITLE}", "29/12/1999",
            "01/01/2000", "Bộ Mẫu Q, Bộ Mẫu R"),
        row("AD1b", NUMBER, "Thông tư liên tịch", f"Thông tư liên tịch số {NUMBER} {TITLE}", "29/12/1999",
            "01/01/2000", "Bộ Mẫu R, Bộ Mẫu Q"),
        row("AD1R", "956/2019/TT-BMQ", "Thông tư", "Thông tư số 956/2019/TT-BMQ Bãi bỏ một số văn bản quy phạm pháp "
            "luật do Bộ trưởng Bộ Mẫu Q liên tịch ban hành", "27/11/2019", "01/02/2020", "Bộ Mẫu Q")])],
        how="diagonal_relaxed")
    rels = pl.concat([rels, pl.DataFrame([{"doc_id": "AD1R", "other_doc_id": "AD1a", "relationship": "Bãi bỏ"}])])
    meta.write_parquet(vb / "metadata.parquet")
    rels.write_parquet(vb / "relationships.parquet")
    return kg, vb


@pytest.fixture(scope="module")
def ad1(tmp_path_factory) -> ValidityIndex:
    kg, vb = _inputs(tmp_path_factory.mktemp("ad1-inputs"))
    pack = build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0",
                      out_dir=tmp_path_factory.mktemp("ad1-pack"), count_on=ON)
    return ValidityIndex.load(pack, profile="vileon+vbpl")


def test_ad1_world_one_act_whose_repeal_only_a_bai_bo_link_records(ad1) -> None:
    """The facts AD-1 rests on (all pass today): the three documents are one act that resolves by its number; the
    repealing circular is in force; the builder accepted no "Bãi bỏ" relationship as an event, so nothing in the pack
    ends the act; vbpl.vn's records alone say in force."""
    act = ad1._act("AD1V")
    assert act is not None and set(act.members) == {"AD1V", "vbpl:AD1a", "vbpl:AD1b"}
    assert ad1.resolve(REF).method.endswith("act_group")
    assert ad1.doc_state("vbpl:AD1R", ON) == "in_force"
    kinds = {r["relationship"]: r["accepted"] for r in read_manifest(ad1.pack_dir)["relationship_kinds"]}
    assert kinds["Bãi bỏ"] is False
    assert not [e for e in ad1.changes_out.get("vbpl:AD1R", ())]
    assert ad1.doc_state("vbpl:AD1a", "2019-01-01") == "in_force"


def test_ad1_an_act_a_dedicated_repealing_act_repeals_does_not_read_in_force_after_it(ad1) -> None:
    assert ad1.doc_state("AD1V", ON) != "in_force"
    (c,) = ad1.check_answer(f"Theo {REF}, mức trợ cấp được điều chỉnh.", ON).citations
    assert c.flag != "ok"
