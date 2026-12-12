"""The parser's own dates and its recall guard through `pack build --texts` and the index: the synthetic inputs and
texts of tests/synth_texts.py (invented documents only), built as the CLI builds them (the real rules parser)."""

from __future__ import annotations

from pathlib import Path

import polars as pl
import pytest

from tests.synth_texts import write_group_inputs, write_texts
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import build_pack, read_manifest, read_optional_table

COUNT_ON = "2026-12-09"


@pytest.fixture(scope="module")
def inputs(tmp_path_factory) -> tuple[Path, Path]:
    return write_group_inputs(tmp_path_factory.mktemp("o5-inputs"))


def _build(inputs: tuple[Path, Path], texts: Path, out: Path) -> Path:
    kg, vb = inputs
    return build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", count_on=COUNT_ON, out_dir=out,
                      texts_dir=texts)


@pytest.fixture(scope="module")
def art_pack(inputs, tmp_path_factory) -> Path:
    return _build(inputs, write_texts(tmp_path_factory.mktemp("o5-texts")), tmp_path_factory.mktemp("o5-pack"))


def test_an_instruction_s_own_date_reaches_the_pack_and_the_verdicts(art_pack) -> None:
    # 5/2025/TT-BMA (in force 2025-06-01) says "Bãi bỏ điểm b khoản 3 Điều 1 kể từ ngày 01 tháng 01 năm 2026": the
    # repeal counts from that date, not from the acting document's (O5); before it the point is only reworded.
    ev = read_optional_table(art_pack, "article_events")
    assert ev is not None
    rows = ev.filter((pl.col("acting_doc_id") == "500") & (pl.col("op") == "repealed")).select(
        "affected_doc_id", "article_no", "clause", "point", "effective_date").rows()
    assert rows == [("400", "1", "3", "b", "2026-01-01")]
    idx = ValidityIndex.load(art_pack, verify=True)
    assert idx.article_state("400", "1", clause="3", point="b", on="2025-07-01").state == "amended"
    assert idx.article_state("400", "1", clause="3", point="b", on="2026-06-01").state == "repealed"
    rep = idx.check_answer("Theo điểm b khoản 3 Điều 1 Thông tư 4/2024/TT-BMA, quy định như sau.", "2025-07-01")
    assert [c.flag for c in rep.citations] == ["article_amended"] and not rep.stale


def test_an_unrecognized_instruction_leaves_its_pair_partial(art_pack) -> None:
    # 7/2018/TT-BYY: "1. Bãi bỏ Điều 3. 2. Xóa Điều 4. 3. Khoản 2 Điều 5 được sửa đổi …"; the reader knows no "Xóa"
    # instruction: the pair was "parsed" on the two lines it read, so a verified "ok" for Điều 4 rested on a line
    # nobody read (O1). Now the line is reported and the pair is partial.
    status = {(a, f): s for a, f, s in read_optional_table(art_pack, "amendment_parses").select(
        "acting_doc_id", "affected_doc_id", "status").iter_rows()}
    assert status[("T18-7", "T16-7")] == "partial"
    assert read_manifest(art_pack)["stats"]["articles"]["unparsed_by_reason"] == {"annex": 1, "unrecognized": 1}
    idx = ValidityIndex.load(art_pack, verify=True)
    av = idx.article_state("T16-7", "4", on="2019-01-01")
    assert av.state == "unverified" and not av.complete and av.unparsed == ("T18-7",)
