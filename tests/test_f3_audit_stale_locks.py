"""The audit of stale verdicts on real data: verdict patterns checked right on real data, locked (the verdicts that make check exit
1, and the ones next to them that must not). Invented documents only: every number, name, date and sentence is made
up; the real cases they stand for are named only by class in the audit's report.

Class A (article_repealed): a plain clause repeal and its boundary, a repeal in a closing sentence, a list of
provisions that expire, a unit followed by a description of its content ("khoản 3, Điều 1 quy định về …", "Khoản 7
(hỗ trợ …)").
Class B (phantom_article, absent): an article above the highest listed one, in a never-amended document and in one
whose amending act is read in full and adds no such article; a number below the highest is never absent (D2).
Class C (phantom_article, not_yet): an article, a clause and a point that a later act adds, the day before and the
day of the addition.
Class D (Layer 1, no article files): above the highest listed with no amending act by the date is phantom_article, with
one it is article_unverified (SEM-4's rule).

`build_world` is the helper the other test files of this audit import: tests/synth.py's world plus invented ViLeOn
documents, their article lists, document-level events and (optionally) a texts dataset, through `build_pack`.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path

import polars as pl
import pytest

from tests.synth import vbpl_tables, vileon_tables
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import build_pack, read_optional_table
from vn_legal_validity.vendor import vnlegal_text as V

REVISION = "a3c3dc1a0000000000000000000000000000beef"     # a made-up texts revision (the snapshot folder's name)
UBND = "Ủy ban nhân dân tỉnh Mẫu"
HDND = "Hội đồng nhân dân tỉnh Mẫu"

# doc_id, number, type, title, issue date, effective date, ViLeOn validity
Doc = tuple[str, str, str, str, str, str | None, str]
# acting, affected, kind, effective date
Event = tuple[str, str, str, str | None]


def build_world(root: Path, *, docs: Sequence[Doc], articles: dict[str, Sequence[str]], events: Iterable[Event],
                texts: dict[str, tuple[str, str]] | None) -> Path:
    """Build a pack from tests/synth.py's inputs plus ``docs`` (ViLeOn documents), their ``articles`` (main
    segment), document-level ``events`` and, when ``texts`` is given ({doc_id: (number, text)}), a texts dataset
    (Layer 2: article level); without it the pack has no article files (Layer 1). Returns the pack directory."""
    vt = vileon_tables()
    extra = pl.DataFrame([{
        "doc_id": d, "doc_number": n, "doc_number_key": V.docnum_key(n), "doc_type_vi": t, "title_vi": title,
        "title_core": title, "issue_date": iss, "effective_date": eff, "expiry_date": None, "validity": val,
        "in_force": val in ("in_force", "in_force_amended"), "status_text_conflict": False, "legal_force_rank": 1,
        "url": f"https://example.invalid/{d}"} for d, n, t, title, iss, eff, val in docs],
        schema=vt["documents"].schema)
    arts = pl.DataFrame([{"article_id": f"{d}::dieu-{no}", "doc_id": d, "article_no": no, "segment": "main",
                          "heading": f"Điều {no}", "position": i}
                         for d, nos in articles.items() for i, no in enumerate(nos)], schema=vt["articles"].schema)
    changes = pl.DataFrame([{"change_id": f"{a}-{k}-{b}", "acting_doc_id": a, "affected_doc_id": b, "kind": k,
                             "effective_date": e, "evidence": "(synthetic evidence)"} for a, b, k, e in events],
                           schema=vt["changes"].schema)
    vt = {**vt, "documents": pl.concat([vt["documents"], extra]), "articles": pl.concat([vt["articles"], arts]),
          "changes": pl.concat([vt["changes"], changes])}
    kg, vb = root / "vileon-kg", root / "vbpl"
    for d in (kg, vb):
        d.mkdir(parents=True)
    for name, df in vt.items():
        df.write_parquet(kg / f"{name}.parquet")
    meta, rels = vbpl_tables()
    meta.write_parquet(vb / "metadata.parquet")
    rels.write_parquet(vb / "relationships.parquet")
    texts_dir = None
    if texts is not None:
        texts_dir = root / "texts" / REVISION
        texts_dir.mkdir(parents=True)
        pl.DataFrame([{"id": d, "doc_number": n, "vn_text": t} for d, (n, t) in texts.items()]).write_parquet(
            texts_dir / "documents-00000-of-00001.parquet")
    out = root / ("pack-l2" if texts is not None else "pack-l1")
    return build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", count_on="2026-12-09", out_dir=out,
                      texts_dir=texts_dir)


def amending_text(number: str, place_date: str, heading: str, *lines: str, issuer: str = UBND) -> str:
    """An invented amending text: the issuer, the number line, the place and date, the heading, then its lines."""
    return "\n".join([issuer.upper(), f"Số: {number}", place_date, heading, *lines])


def flags(idx: ValidityIndex, answer: str, on: str) -> dict[str, tuple[str, str]]:
    """{cited unit as written: (flag, suggestion)} of one answer on one date."""
    out = {}
    for c in idx.check_answer(answer, on).citations:
        unit = " ".join(x for x in (f"điểm {c.point}" if c.point else "", f"khoản {c.clause}" if c.clause else "",
                                    f"Điều {c.article}" if c.article else "") if x)
        out[unit] = (c.flag, c.suggestion or "")
    return out


# --- the locks world ---------------------------------------------------------------------------------------------------
DOCS: list[Doc] = [
    ("S41", "41/2030/QĐ-UBND", "Quyết định", "Quyết định ban hành quy định mẫu về hỗ trợ", "2030-02-01", "2030-02-15",
     "in_force_amended"),
    ("S51", "51/2033/QĐ-UBND", "Quyết định", "Quyết định sửa đổi, bổ sung Quyết định số 41/2030/QĐ-UBND",
     "2033-03-01", "2033-03-15", "in_force"),
    ("S42", "42/2030/QĐ-UBND", "Quyết định", "Quyết định thành lập trung tâm mẫu", "2030-02-01", "2030-02-15",
     "in_force_amended"),
    ("S52", "52/2034/QĐ-UBND", "Quyết định", "Quyết định đổi tên trung tâm mẫu", "2034-05-01", "2034-05-10",
     "in_force"),
    ("S43", "43/2030/NQ-HĐND", "Nghị quyết", "Nghị quyết quy định mức phí mẫu", "2030-02-01", "2030-02-15",
     "in_force_amended"),
    ("S53", "53/2034/NQ-HĐND", "Nghị quyết", "Nghị quyết quy định mức thu phí mẫu", "2034-12-10", "2035-01-01",
     "in_force"),
    ("S44", "44/2030/QĐ-UBND", "Quyết định", "Quyết định giao nhiệm vụ mẫu", "2030-02-01", "2030-02-15", "in_force"),
]
ARTICLES = {"S41": [str(i) for i in range(1, 9)], "S42": ["1", "2", "3", "4"], "S43": ["1", "2", "3", "4", "5"],
            "S44": ["1", "2", "3"], "S51": ["1", "2"], "S52": ["1", "2", "3"], "S53": ["1", "2", "3"]}
EVENTS: list[Event] = [("S51", "S41", "amended", "2033-03-15"), ("S52", "S42", "partially_repealed", "2034-05-10"),
                       ("S53", "S43", "partially_repealed", "2035-01-01")]
TEXTS = {
    "S51": ("51/2033/QĐ-UBND", amending_text(
        "51/2033/QĐ-UBND", "Mẫu, ngày 01 tháng 3 năm 2033",
        "QUYẾT ĐỊNH Sửa đổi, bổ sung một số điều của Quyết định số 41/2030/QĐ-UBND",
        f"Điều 1. Sửa đổi, bổ sung một số điều của Quyết định số 41/2030/QĐ-UBND ngày 01 tháng 02 năm 2030 của {UBND} "
        "như sau:",
        "1. Bãi bỏ khoản 2 Điều 5.",
        "2. Bãi bỏ khoản 3, Điều 1 quy định về tiền bán nhà mẫu thuộc sở hữu nhà nước.",
        "3. Bãi bỏ Khoản 6 (hỗ trợ thuê đất mẫu) và Khoản 7 (hỗ trợ giải phóng mặt bằng mẫu) Điều 2.",
        "4. Bổ sung Điều 5a vào sau Điều 5 như sau:", "“Điều 5a. Hỗ trợ mẫu bổ sung", "Nội dung mẫu bổ sung.”",
        "5. Bổ sung khoản 3 vào Điều 6 như sau:", "“3. Nội dung mẫu của khoản bổ sung.”",
        "6. Bổ sung điểm e vào sau điểm đ khoản 1 Điều 7 như sau:", "“e) Nội dung mẫu của điểm bổ sung.”",
        "Điều 2. Quyết định này có hiệu lực từ ngày 15 tháng 3 năm 2033.")),
    "S52": ("52/2034/QĐ-UBND", amending_text(
        "52/2034/QĐ-UBND", "Mẫu, ngày 01 tháng 5 năm 2034", "QUYẾT ĐỊNH Đổi tên trung tâm mẫu",
        "Điều 1. Đổi tên Trung tâm Mẫu thành Trung tâm Mẫu Mới.",
        "Điều 2. Chánh Văn phòng Ủy ban nhân dân tỉnh chịu trách nhiệm thi hành Quyết định này.",
        "Điều 3. Hiệu lực thi hành",
        f"Quyết định này có hiệu lực từ ngày 10 tháng 5 năm 2034 và bãi bỏ Điều 2, 3 Quyết định số 42/2030/QĐ-UBND ngày "
        f"01 tháng 02 năm 2030 của {UBND} về việc thành lập trung tâm mẫu.")),
    "S53": ("53/2034/NQ-HĐND", amending_text(
        "53/2034/NQ-HĐND", "Mẫu, ngày 10 tháng 12 năm 2034", "NGHỊ QUYẾT Quy định mức thu phí mẫu",
        "Điều 1. Phạm vi điều chỉnh", "Nghị quyết này quy định mức thu phí mẫu.",
        "Điều 2. Mức thu", "Mức thu phí mẫu là 100.000 đồng/hồ sơ.",
        "Điều 3. Điều khoản thi hành", "1. Nghị quyết này có hiệu lực thi hành từ ngày 01 tháng 01 năm 2035.",
        "2. Các văn bản, quy định sau đây hết hiệu lực thi hành kể từ ngày Nghị quyết này có hiệu lực thi hành:",
        f"a) Khoản 1, khoản 2 Điều 4 Nghị quyết số 43/2030/NQ-HĐND ngày 01 tháng 02 năm 2030 của {HDND} quy định mức "
        "phí mẫu.", issuer=HDND)),
}


@pytest.fixture(scope="module")
def world(tmp_path_factory) -> tuple[ValidityIndex, ValidityIndex, Path]:
    root = tmp_path_factory.mktemp("as-locks")
    l2 = build_world(root / "l2", docs=DOCS, articles=ARTICLES, events=EVENTS, texts=TEXTS)
    l1 = build_world(root / "l1", docs=DOCS, articles=ARTICLES, events=EVENTS, texts=None)
    return ValidityIndex.load(l2, verify=True), ValidityIndex.load(l1, verify=True), l2


def test_the_world_is_read_in_full(world) -> None:
    """Every pair of the locks world is parsed (each instruction read): the verdicts below are complete ones."""
    *_, l2 = world
    parses = read_optional_table(l2, "amendment_parses").filter(pl.col("acting_doc_id").is_in(["S51", "S52", "S53"]))
    assert sorted(parses.select("acting_doc_id", "affected_doc_id", "status").rows()) == [
        ("S51", "S41", "parsed"), ("S52", "S42", "parsed"), ("S53", "S43", "parsed")]


# --- class A ---------------------------------------------------------------------------------------------------------
def test_a_plain_clause_repeal_is_stale_from_its_day_and_not_the_day_before(world) -> None:
    idx, *_ = world
    answer = "Theo khoản 2 Điều 5 Quyết định 41/2030/QĐ-UBND, mức hỗ trợ như sau."
    assert flags(idx, answer, "2033-03-14")["khoản 2 Điều 5"][0] == "ok"
    flag, line = flags(idx, answer, "2033-03-15")["khoản 2 Điều 5"]
    assert flag == "article_repealed"
    assert line == ("Khoản 2 Điều 5 Quyết định 41/2030/QĐ-UBND bị bãi bỏ từ 2033-03-15 "     # a capital: DOC-12
                    "(Điều 1 Quyết định 51/2033/QĐ-UBND).")


@pytest.mark.parametrize("unit", ["khoản 3 Điều 1", "khoản 6 Điều 2", "khoản 7 Điều 2"])
def test_a_unit_followed_by_a_description_of_its_content_is_repealed_whole(world, unit) -> None:
    """"Bãi bỏ khoản 3, Điều 1 quy định về <its content>" and "Khoản 7 (<its content>) Điều 2": the words describe
    the unit (checked on real texts: the clause was wholly that content)."""
    idx, *_ = world
    assert flags(idx, f"Theo {unit} Quyết định 41/2030/QĐ-UBND.", "2034-01-01")[unit][0] == "article_repealed"


def test_a_repeal_in_the_closing_sentence_is_stale_from_the_act_s_day(world) -> None:
    idx, *_ = world
    answer = "Theo Điều 3 Quyết định 42/2030/QĐ-UBND, trung tâm có nhiệm vụ như sau."
    assert flags(idx, answer, "2034-05-09")["Điều 3"][0] == "ok"
    assert flags(idx, answer, "2034-05-10")["Điều 3"][0] == "article_repealed"
    assert flags(idx, "Theo Điều 4 Quyết định 42/2030/QĐ-UBND.", "2034-05-10")["Điều 4"][0] == "ok"


def test_provisions_a_list_says_expire_are_stale(world) -> None:
    idx, *_ = world
    got = flags(idx, "Theo khoản 1 Điều 4 và khoản 3 Điều 4 Nghị quyết 43/2030/NQ-HĐND.", "2035-06-01")
    assert got["khoản 1 Điều 4"][0] == "article_repealed" and got["khoản 3 Điều 4"][0] == "ok"


# --- class B ---------------------------------------------------------------------------------------------------------
def test_an_article_above_the_highest_of_a_never_amended_document_is_absent(world) -> None:
    idx, *_ = world
    got = flags(idx, "Theo Điều 5 và Điều 2 Quyết định 44/2030/QĐ-UBND.", "2031-01-01")
    flag, line = got["Điều 5"]
    assert flag == "phantom_article" and line.endswith("(44/2030/QĐ-UBND) không có Điều 5.")
    assert got["Điều 2"][0] == "ok"


def test_an_article_no_amending_act_adds_is_absent_after_a_fully_read_act(world) -> None:
    """The act amending the document is read in full and adds Điều 5a only: Điều 9 (above the highest, 8) is absent."""
    idx, *_ = world
    flag, line = flags(idx, "Theo Điều 9 Quyết định 41/2030/QĐ-UBND.", "2034-01-01")["Điều 9"]
    assert flag == "phantom_article" and "không có Điều 9" in line


def test_a_number_below_the_highest_listed_is_never_absent(world) -> None:
    """D2: a gap (here none) or not, a number below the highest listed is never a phantom."""
    idx, *_ = world
    assert flags(idx, "Theo Điều 7 Quyết định 41/2030/QĐ-UBND.", "2034-01-01")["Điều 7"][0] != "phantom_article"


# --- class C ---------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(("unit", "word"), [("Điều 5a", "Điều 5a"), ("khoản 3 Điều 6", "khoản 3 Điều 6"),
                                            ("điểm e khoản 1 Điều 7", "điểm e khoản 1 Điều 7")])
def test_a_unit_a_later_act_adds_is_a_phantom_until_the_day_it_is_added(world, unit, word) -> None:
    idx, *_ = world
    answer = f"Theo {unit} Quyết định 41/2030/QĐ-UBND."
    flag, line = flags(idx, answer, "2033-03-14")[unit]
    assert flag == "phantom_article"
    assert line.startswith(f"{word[:1].upper()}{word[1:]} Quyết định 41/2030/QĐ-UBND chưa có tại ngày 2033-03-14: "
                           "được bổ sung từ 2033-03-15 (Điều 1 Quyết định 51/2033/QĐ-UBND)")      # a capital: DOC-12
    assert flags(idx, answer, "2033-03-15")[unit][0] not in ("phantom_article", "article_repealed")


# --- class D (Layer 1) --------------------------------------------------------------------------------------------------
def test_layer_1_an_unlisted_article_is_a_phantom_only_while_no_amending_act_is_in_force(world) -> None:
    _, l1, _ = world
    assert not l1.article_level
    assert flags(l1, "Theo Điều 5 Quyết định 44/2030/QĐ-UBND.", "2031-01-01")["Điều 5"][0] == "phantom_article"
    assert flags(l1, "Theo Điều 9 Quyết định 41/2030/QĐ-UBND.", "2032-01-01")["Điều 9"][0] == "phantom_article"
    assert flags(l1, "Theo Điều 9 Quyết định 41/2030/QĐ-UBND.", "2034-01-01")["Điều 9"][0] == "article_unverified"
    assert flags(l1, "Theo Điều 2 Quyết định 44/2030/QĐ-UBND.", "2031-01-01")["Điều 2"][0] == "ok"
