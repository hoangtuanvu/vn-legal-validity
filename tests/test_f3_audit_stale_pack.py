"""The audit of stale verdicts on real data: a wrong `article_repealed` verdict found on real data whose root cause is the build
(article_events.py): AS-6. Invented documents only (every number, name, date and sentence is made up).

An article change is dated by its acting document's metadata effective date (ViLeOn's, else vbpl.vn's:
``article_events._walk``, ``day = day or acting_day``) unless the instruction gives its own date. When the record
holds the day the act was passed (vbpl.vn does this for provincial resolutions) and the act's own text says it takes
effect later ("… thông qua ngày 14 tháng 6 … và có hiệu lực từ ngày 01 tháng 7 …"), the repeal is placed early: on
the days between, check says `article_repealed` (exit 1) for a unit that is still in force. Precision first: in the
window the unit is not repealed (a caution at most).
"""

from __future__ import annotations

import pytest

from tests.test_f3_audit_stale_locks import HDND, amending_text, build_world, flags
from vn_legal_validity.index import ValidityIndex

TEXT = amending_text(
    "07/2034/NQ-HĐND", "Mẫu, ngày 14 tháng 6 năm 2034", "NGHỊ QUYẾT Quy định tiêu chí thành lập tổ mẫu",
    "Điều 1. Phạm vi điều chỉnh", "Nghị quyết này quy định tiêu chí thành lập tổ mẫu.",
    "Điều 2. Điều khoản thi hành",
    f"1. Bãi bỏ khoản 1 Điều 2 Nghị quyết số 32/2032/NQ-HĐND ngày 09 tháng 12 năm 2032 của {HDND} quy định mức hỗ "
    "trợ đội mẫu.",
    "2. Nghị quyết này đã được Hội đồng nhân dân tỉnh Mẫu khóa X, kỳ họp thứ 20 thông qua ngày 14 tháng 6 năm 2034 và "
    "có hiệu lực từ ngày 01 tháng 7 năm 2034.", issuer=HDND)
DOCS = [("R32", "32/2032/NQ-HĐND", "Nghị quyết", "Nghị quyết quy định mức hỗ trợ đội mẫu", "2032-12-09", "2032-12-18",
         "in_force_amended"),
        # the record's effective date is the passing date; the text says 2034-07-01
        ("R70", "07/2034/NQ-HĐND", "Nghị quyết", "Nghị quyết quy định tiêu chí thành lập tổ mẫu", "2034-06-14",
         "2034-06-14", "in_force")]
ANSWER = "Theo khoản 1 Điều 2 Nghị quyết 32/2032/NQ-HĐND, mức hỗ trợ như sau."


@pytest.fixture(scope="module")
def idx(tmp_path_factory) -> ValidityIndex:
    pack = build_world(tmp_path_factory.mktemp("as-pack"), docs=DOCS, articles={"R32": ["1", "2", "3"]},
                       events=[("R70", "R32", "partially_repealed", "2034-06-14")],
                       texts={"R70": ("07/2034/NQ-HĐND", TEXT)})
    return ValidityIndex.load(pack, verify=True)


def test_as6_control_the_repeal_is_read_and_stands_from_the_text_s_day(idx) -> None:
    assert flags(idx, ANSWER, "2034-06-13")["khoản 1 Điều 2"][0] == "ok"
    assert flags(idx, ANSWER, "2034-07-01")["khoản 1 Điều 2"][0] == "article_repealed"


def test_as6_before_the_day_the_act_s_text_gives_the_unit_is_not_repealed(idx) -> None:
    flag, line = flags(idx, ANSWER, "2034-06-20")["khoản 1 Điều 2"]
    assert flag != "article_repealed", line
