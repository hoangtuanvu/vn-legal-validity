"""vbpl.vn numbers written with their label (FIX4-BUILD-1) and the crosswalk.

pack._key reads "Số: 23/2016/QĐ-UBND" as 23/2016/QĐ-UBND, so a text's or an answer's number finds the record. A source
that keeps one act twice, once with the label and once without, then has two records of one key and date: the
crosswalk pairs the ViLeOn document with the record without the label (as before the keys changed) and the other
record joins the act. Invented numbers and dates only.
"""

from __future__ import annotations

import polars as pl

from vn_legal_validity.pack import _key, crosswalk


def _vdocs(rows: list[tuple[str, str, str]]) -> pl.DataFrame:
    return pl.DataFrame([{"doc_id": d, "number_key": _key(n), "vileon_issue_date": iss, "doc_type": "Nghị quyết",
                          "title": f"Nghị quyết {n} về mẫu"} for d, n, iss in rows])


def _meta(rows: list[tuple[str, str, str]]) -> pl.DataFrame:
    return pl.DataFrame([{"id": i, "so_ky_hieu": n, "vbpl_key": _key(n), "vbpl_issue_date": iss,
                          "loai_van_ban": "Nghị quyết", "title": f"Nghị quyết số {n} về mẫu"} for i, n, iss in rows])


def test_a_number_written_with_its_label_keys_as_the_number() -> None:
    for written in ("Số: 23/2031/QĐ-UBND", "Số 23/2031/QĐ-UBND", "số hiệu: 23/2031/QĐ-UBND", "SỐ:23/2031/QĐ-UBND"):
        assert _key(written) == _key("23/2031/QĐ-UBND") == "23/2031/QD-UBND"
    assert _key(None) is None and _key("") is None


def test_the_crosswalk_pairs_the_record_without_the_label_and_a_lone_labelled_record_too() -> None:
    vdocs = _vdocs([("V1", "07/2033/NQ-HĐTP", "2033-12-20"), ("V2", "09/2033/NQ-HĐTP", "2033-12-21")])
    meta = _meta([("b1", "Số: 07/2033/NQ-HĐTP", "2033-12-20"), ("b2", "07/2033/NQ-HĐTP", "2033-12-20"),
                  ("b3", "Số: 09/2033/NQ-HĐTP", "2033-12-21")])
    pairs, _stats = crosswalk(vdocs, meta)
    assert sorted(pairs.select("doc_id", "id").rows()) == [("V1", "b2"), ("V2", "b3")]


def test_two_records_without_the_label_still_leave_the_document_unpaired() -> None:
    # the rule only prefers the record without the label: two such records are two candidates, as before
    vdocs = _vdocs([("V1", "07/2033/NQ-HĐTP", "2033-12-20")])
    meta = _meta([("b1", "07/2033/NQ-HĐTP", "2033-12-20"), ("b2", "07/2033/NQ-HĐTP", "2033-12-20")])
    pairs, _stats = crosswalk(vdocs, meta)
    assert pairs.height == 0


def test_doctors_floor_holds_for_the_measured_final_pack_and_grows_beyond_it() -> None:
    # the final 2026-12 Layer-2 build (169,634 documents; 90,767 changes and 3,551 evidence rows) was served at the
    # documented floors in 9 of 9 runs on three images: doctor must not call that machine not ready
    from vn_legal_validity import footprint

    final = footprint.PackSize(mib=15.6, documents=169_634, article_events=94_318)
    assert footprint.floor_mib(final) == footprint.MIN_LIMIT_MIB == 416
    assert footprint.floor_mib(final, cpus=1) == footprint.MIN_LIMIT_ONE_CPU_MIB == 384
    bigger = footprint.PackSize(mib=15.6, documents=169_634, article_events=194_318)
    assert footprint.floor_mib(bigger) > 416
