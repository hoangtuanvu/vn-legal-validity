"""Validity fields for Milvus rows and the date filter: semantics checked in Python, then on milvus-lite."""

from __future__ import annotations

import pytest

from tests.fakes import FakeIndex
from vn_legal_validity.adapters.milvus import (
    add_validity_fields,
    changed_rows,
    enrich,
    filter_expr,
    validity_fields,
)

ROWS = [{"id": 1, "so_ky_hieu": "10/2012/QH13"}, {"id": 2, "so_ky_hieu": "45/2019/QH14"},
        {"id": 3, "so_ky_hieu": "99/2026/QH15"}, {"id": 4, "so_ky_hieu": "25/2024/QĐ-UBND"},
        {"id": 5, "so_ky_hieu": "25/2024/QĐ-UBND", "co_quan_ban_hanh": "UBND tỉnh A"},
        {"id": 6, "so_ky_hieu": "01/2021/TT-BXX"}, {"id": 7, "so_ky_hieu": "77/2015/NĐ-CP"},
        {"id": 8, "so_ky_hieu": "không rõ"}]


def _visible(expr: str, rows: list[dict]) -> list[int]:
    """Evaluate a generated Milvus expression in Python (it only uses and/or/not, comparisons and literals)."""
    py = expr.replace("true", "True").replace("false", "False")
    return [r["id"] for r in rows if eval(py, {"__builtins__": {}}, dict(r))]  # noqa: S307 - our own expression


def test_fields_and_enrichment() -> None:
    assert [f.name for f in validity_fields()] == ["vv_doc_id", "vv_valid_from", "vv_valid_to", "vv_unknown",
                                                   "vv_conflict", "vv_as_of"]
    rows = {r["id"]: r for r in enrich(ROWS, FakeIndex())}
    assert (rows[1]["vv_doc_id"], rows[1]["vv_valid_from"], rows[1]["vv_valid_to"]) == ("D1", 20120618, 20210101)
    assert (rows[2]["vv_valid_from"], rows[2]["vv_valid_to"], rows[2]["vv_unknown"]) == (20191120, 0, False)
    assert (rows[3]["vv_valid_from"], rows[3]["vv_valid_to"]) == (20261101, 0)
    assert rows[4]["vv_doc_id"] == "" and rows[4]["vv_unknown"] is True  # ambiguous without an issuer
    assert rows[5]["vv_doc_id"] == "D4A"
    assert rows[6]["vv_conflict"] is True and rows[6]["vv_valid_to"] == 0
    assert rows[7]["vv_unknown"] is True and rows[7]["vv_valid_from"] == 0
    assert rows[8]["vv_doc_id"] == "" and rows[8]["vv_unknown"] is True
    assert {r["vv_as_of"] for r in rows.values()} == {20261108}
    assert rows[1]["so_ky_hieu"] == "10/2012/QH13" and "vv_doc_id" not in ROWS[0]  # copies, the input is untouched


def test_filter_hides_only_documents_known_ended_or_not_yet_issued() -> None:
    rows = enrich(ROWS, FakeIndex())
    assert _visible(filter_expr("2026-12-09"), rows) == [2, 3, 4, 5, 6, 7, 8]
    assert _visible(filter_expr("1/1/2015"), rows) == [1, 4, 6, 7, 8]
    assert _visible(filter_expr("2026-12-09", keep_unknown=False, keep_conflicts=False), rows) == [2, 3, 5]
    with pytest.raises(ValueError, match="ngày không hợp lệ"):
        filter_expr("2026-02-30")


def test_changed_rows_recomputes_the_affected_documents() -> None:
    changed = changed_rows(FakeIndex(), "2020-01-01")
    assert set(changed) == {"D1"} and changed["D1"]["vv_valid_to"] == 20210101
    assert changed_rows(FakeIndex(), "2022-01-01") == {}


def test_milvus_lite_agrees_with_the_python_evaluation(tmp_path) -> None:
    pytest.importorskip("milvus_lite")
    from pymilvus import DataType, MilvusClient

    client = MilvusClient(str(tmp_path / "vv.db"))
    schema = MilvusClient.create_schema(auto_id=False)
    schema.add_field("id", DataType.INT64, is_primary=True)
    schema.add_field("vec", DataType.FLOAT_VECTOR, dim=2)
    schema.add_field("so_ky_hieu", DataType.VARCHAR, max_length=64)
    add_validity_fields(schema)
    params = client.prepare_index_params()
    params.add_index(field_name="vec", index_type="FLAT", metric_type="L2")
    client.create_collection("laws", schema=schema, index_params=params)
    rows = enrich(ROWS, FakeIndex())
    client.insert("laws", [{k: v for k, v in r.items() if k != "co_quan_ban_hanh"} | {"vec": [0.1, 0.2]} for r in rows])
    for on, kwargs in (("2026-12-09", {}), ("2015-01-01", {}),
                       ("2026-12-09", {"keep_unknown": False, "keep_conflicts": False})):
        expr = filter_expr(on, **kwargs)
        got = sorted(r["id"] for r in client.query("laws", filter=expr, output_fields=["id"]))
        assert got == _visible(expr, rows), (on, kwargs, expr)
    client.close()


def test_a_document_in_conflict_on_some_date_is_never_hidden_for_having_ended(idx_f) -> None:
    from vn_legal_validity.adapters.milvus import fields_for

    f = fields_for(idx_f, "F18")          # ViLeOn: ended 2020-01-01; vbpl: ended 2021-07-01
    assert f["vv_conflict"] is True and idx_f.state("F18", "9999-12-31").state == "ended"
    rows = [{"id": 1, **f}]
    for on in ("2020-01-01", "2020-09-01", "2021-06-30"):
        assert idx_f.state("F18", on).state == "conflict"
        assert _visible(filter_expr(on), rows) == [1], on
    assert _visible(filter_expr("2020-09-01", keep_conflicts=False), rows) == []
