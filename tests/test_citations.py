"""citations.py: the JSON contract (SEM-8, SEM-21), the fused profiles' reading of free text (SEM-16..19, SEM-24,
CONS-1..3), references naming a provision (split_provision), and profile vileon's reading kept as the reference evaluation has it.

Invented documents only ("Nghị định 801/2019/NĐ-CP", "Luật Mẫu Tổ chức 811/2017/QH14", ...).
"""

from __future__ import annotations

import json
import random
import re
import time
import unicodedata

import pytest

from tests.timing import limit
from vn_legal_validity import citations as C
from vn_legal_validity.citations import (
    MAX_RANGE,
    MAX_SHARED,
    CitedRef,
    answer_citations,
    extract_text_citations,
    fused_citations,
    normalize_answer,
    parse_contract,
    quoted_spans,
    split_provision,
)

A = "Nghị định 801/2019/NĐ-CP"


# ------------------------------------------------------------------------------- the contract, as the reference evaluation read it
def _old_parse_contract(text: str | None) -> tuple[list[CitedRef], bool]:
    """parse_contract before SEM-8/SEM-21 (the reference evaluation's): every result of it must stay the same."""
    if not text:
        return [], False
    candidates: list = list(C._JSON_BLOCK.findall(text))
    if not candidates:
        dec = json.JSONDecoder()
        for m in C._CONTRACT_START.finditer(text):
            try:
                candidates.append(dec.raw_decode(text, m.start())[0])
            except (json.JSONDecodeError, ValueError):
                continue
    for raw in reversed(candidates):
        if isinstance(raw, dict):
            obj = raw
        else:
            try:
                obj = json.loads(raw)
            except (json.JSONDecodeError, ValueError):
                continue
        if not isinstance(obj, dict) or not isinstance(obj.get("citations"), list):
            continue
        refs = []
        for c in obj["citations"]:
            if not isinstance(c, dict):
                continue
            doc = str(c.get("document") or c.get("van_ban") or "").strip()
            if not doc:
                continue
            refs.append(CitedRef(document=C.V.nfc(doc), article=C._clean_article(c.get("article", c.get("dieu"))),
                                 clause=C._clean_clause(c.get("clause", c.get("khoan"))),
                                 point=C._clean_point(c.get("point", c.get("diem"))), source="contract"))
        return C._dedupe(refs), True
    return [], False


def _old_quoted_spans(text: str | None, min_chars: int = 40) -> list[str]:
    if not text:
        return []
    body = C._JSON_BLOCK.sub(" ", C.V.nfc(text))
    spans = [a or b for a, b in C._PAIRED_QUOTES.findall(body)]
    rest = C._PAIRED_QUOTES.sub(" ", body)
    for line in rest.split("\n"):
        parts = line.split('"')
        spans += parts[1:len(parts) - (len(parts) + 1) % 2:2]
    return [s.strip() for s in spans if len(s.strip()) >= min_chars]


_PIECES = ["```", "```json", "```json\n", "{", "}", "}```", "{}", " ", "\n", "`", "a", "json", "\"", "]", "[", ",",
           '{"citations": [{"document": "Nghị định 801/2019/NĐ-CP", "article": "Điều 6"}]}',
           '{"citations": []}', '{"citations": "x"}', '{"citations": [', '{ "citations" : [ ] }',
           '{"citations": [{"document": "1/2020/QH14", "dieu": 7, "khoan": 3, "diem": "b)"}]}',
           '{"citations": {"citations": []}}', '{"x": 1}', '{"citations": [{"document": "', '"}]}',
           '{"citations": [{"van_ban": "Luật Mẫu Tổ chức 811/2017/QH14", "article": 35.0}]}', "Theo quy định ",
           '“một trích dẫn đủ dài để được tính là một đoạn văn được trích nguyên văn”', '"một đoạn trích thẳng đủ dài '
           'để được tính là một đoạn trích dẫn"']


def _texts(seed: int, n: int, pieces: list[str] = _PIECES, size: int = 14) -> list[str]:
    rng = random.Random(seed)
    return ["".join(rng.choice(pieces) for _ in range(rng.randint(1, size))) for _ in range(n)]


def test_fenced_blocks_are_found_as_the_pattern_finds_them() -> None:
    """_json_blocks returns what the lazy fenced pattern finds (spans and objects), on 6,000 generated texts."""
    for text in _texts(1, 6_000):
        want = [(m.start(), m.end(), m.group(1)) for m in C._JSON_BLOCK.finditer(text)]
        assert C._json_blocks(text) == want, text


def test_parse_contract_reads_every_answer_that_decoded_before_exactly_as_before() -> None:
    """SEM-8 and SEM-21 change no result of an answer that decoded before (nested and sibling openers, fenced and
    unfenced blocks, invalid JSON, prose), on 6,000 generated answers."""
    checked = 0
    for text in _texts(2, 6_000):
        try:
            want = _old_parse_contract(text)
        except RecursionError:          # crashed before: any answer is right (SEM-8)
            continue
        assert parse_contract(text) == want, text
        checked += 1
    assert checked > 5_000


def test_quoted_spans_are_unchanged() -> None:
    for text in _texts(3, 3_000):
        assert quoted_spans(text, 20) == _old_quoted_spans(text, 20), text


@pytest.mark.parametrize("text", [
    '{"citations": ' + "[" * 100_000,
    '```json\n{"citations": ' + "[" * 100_000 + "\n```",
    '{"citations": [' * 5_000,
    '```json\n{"citations": [{"document": ' + "[" * 100_000 + "]" * 100_000 + "}]}\n```",
])
def test_a_nesting_too_deep_to_decode_is_no_block(text) -> None:
    assert parse_contract(text) == ([], False)


def test_a_block_too_deep_to_decode_leaves_the_last_block_that_decodes() -> None:
    good = '```json\n{"citations": [{"document": "Nghị định 801/2019/NĐ-CP", "article": "6"}]}\n```'
    deep = '```json\n{"citations": ' + "[" * 50_000 + "]" * 50_000 + "}\n```"
    refs, ok = parse_contract(f"{good}\n{deep}")
    assert ok and [(r.document, r.article) for r in refs] == [(A, "6")]
    refs, ok = parse_contract('{"citations": [{"document": "1/2020/QH14"}]} và ' + '{"citations": ' + "[" * 50_000)
    assert ok and [r.document for r in refs] == ["1/2020/QH14"]


def test_a_deeply_nested_value_in_an_item_hides_no_other_item() -> None:
    deep = "[" * 900 + "]" * 900
    text = '{"citations": [{"document": ' + deep + '}, {"document": "1/2020/QH14"}]}'
    refs, ok = parse_contract(text)
    assert ok and "1/2020/QH14" in [r.document for r in refs]
    deeper = "[" * 20_000 + "]" * 20_000                        # past the decoder's own limit: no block (SEM-8)
    assert parse_contract('{"citations": [{"document": ' + deeper + '}, {"document": "1/2020/QH14"}]}') == ([], False)


def test_a_valid_contract_wins_in_the_fused_reading_too() -> None:
    block = '```json\n{"citations": [{"document": "1/2020/QH14", "article": "Điều 4A"}]}\n```'
    refs, ok = answer_citations(f"Theo Điều 5, 6 và 7 {A}. {block}", fused=True)
    assert ok and [(r.document, r.article, r.source) for r in refs] == [("1/2020/QH14", "4a", "contract")]


@pytest.mark.parametrize(("name", "text"), [
    ("unclosed fences", "```{" * 50_000),
    ("unclosed json fences", "```json\n{" * 30_000),
    ("openers and one closer", "```{" * 50_000 + "}```"),
    ("deep", '{"citations": ' + "[" * 100_000),
    ("nested openers", '{"citations": [' * 5_000),
    ("failing openers in prose", ('{"citations": [ "a" ' + "lorem ipsum " * 3) * 5_000),
    ("nested objects that decode", '{"citations": 1, "x": ' * 900 + "1" + "}" * 900),
])
def test_the_contract_is_read_in_linear_time(name, text) -> None:
    t0 = time.perf_counter()
    parse_contract(text)
    quoted_spans(text)
    assert time.perf_counter() - t0 < limit(1.0), name


# --------------------------------------------------------------------------------------------- the fused reading
def _read(text: str, **kw) -> list[tuple[str, str | None, str | None, str | None]]:
    return [(r.document, r.article, r.clause, r.point) for r in fused_citations(text, documents=False, **kw)]


def _units(text: str) -> list[tuple[str | None, str | None, str | None]]:
    return [(a, c, p) for _, a, c, p in _read(text)]


@pytest.mark.parametrize(("written", "units"), [
    # the path in either order, and every form profile vileon reads
    ("Điều 7", [("7", None, None)]), ("khoản 2 Điều 7", [("7", "2", None)]), ("khoản 2, Điều 7", [("7", "2", None)]),
    ("điểm a khoản 2 Điều 7", [("7", "2", "a")]), ("điểm a Điều 7", [("7", None, "a")]),
    ("Điều 7 khoản 2", [("7", "2", None)]), ("Điều 7, khoản 2", [("7", "2", None)]),
    ("Điều 7 khoản 2 điểm a", [("7", "2", "a")]), ("Điều 7, khoản 2, điểm a", [("7", "2", "a")]),
    ("Điều 7 điểm a", [("7", None, "a")]), ("khoản 2 của Điều 7", [("7", "2", None)]),
    ("khoản 2 điểm a Điều 7", [("7", "2", "a")]), ("điểm a, khoản 2 Điều 7", [("7", "2", "a")]),
    ("khoản 2, điểm a Điều 7", [("7", "2", "a")]), ("Điều 7 khoản 2, điểm a", [("7", "2", "a")]),
    ("khoản 1, điểm a khoản 2 Điều 7", [("7", "1", None), ("7", "2", "a")]),
    ("Điều 6 khoản 2, điểm a khoản 3 Điều 7", [("6", "2", None), ("7", "3", "a")]),
    # suffixes, points with a digit, capitals
    ("Điều 4A", [("4a", None, None)]), ("Điều 4a", [("4a", None, None)]), ("khoản 2A Điều 4", [("4", "2a", None)]),
    ("điểm a1 khoản 3 Điều 7", [("7", "3", "a1")]), ("ĐIỀU 6", [("6", None, None)]),
    ("KHOẢN 2 ĐIỀU 7", [("7", "2", None)]), ("ĐIỂM A KHOẢN 2 ĐIỀU 7", [("7", "2", "a")]),
    # lists
    ("Điều 5, 6 và 7", [("5", None, None), ("6", None, None), ("7", None, None)]),
    ("các Điều 5, 6 và 7", [("5", None, None), ("6", None, None), ("7", None, None)]),
    ("các điều 5 và 6", [("5", None, None), ("6", None, None)]),
    ("Điều 5, Điều 6 và Điều 7", [("5", None, None), ("6", None, None), ("7", None, None)]),
    ("Điều 5 hoặc 6", [("5", None, None), ("6", None, None)]), ("Điều 5; Điều 6", [("5", None, None), ("6", None, None)]),
    ("Điều 6 và khoản 2 Điều 7", [("6", None, None), ("7", "2", None)]),
    ("Điều 6, khoản 2 Điều 7", [("6", None, None), ("7", "2", None)]),
    ("Điều 6 khoản 2, Điều 7", [("6", "2", None), ("7", None, None)]),
    ("Điều 5 và Điều 6 khoản 2", [("5", None, None), ("6", "2", None)]),
    ("Điều 7 khoản 2 và khoản 3", [("7", "2", None), ("7", "3", None)]),
    ("Điều 7 khoản 2, 3", [("7", "2", None), ("7", "3", None)]),
    ("khoản 1, 2 Điều 7", [("7", "1", None), ("7", "2", None)]),
    ("khoản 1 và khoản 2 Điều 7", [("7", "1", None), ("7", "2", None)]),
    ("điểm a, b khoản 2 Điều 7", [("7", "2", "a"), ("7", "2", "b")]),
    ("điểm a và điểm b khoản 2 Điều 7", [("7", "2", "a"), ("7", "2", "b")]),
    ("điểm a khoản 2 và khoản 3 Điều 7", [("7", "2", "a"), ("7", "3", None)]),
    ("điểm a khoản 1, điểm b khoản 2 Điều 7", [("7", "1", "a"), ("7", "2", "b")]),
    ("khoản 2 Điều 5 và khoản 3 Điều 6", [("5", "2", None), ("6", "3", None)]),
    ("Điều 7, khoản 2 và Điều 8", [("7", "2", None), ("8", None, None)]),
    ("khoản 1 khoản 2 Điều 7", [("7", "1", None), ("7", "2", None)]),
    ("khoản 2 điểm a và khoản 3 điểm b Điều 7", [("7", "2", "a"), ("7", "3", "b")]),
    ("khoản 2 điểm a, điểm b Điều 7", [("7", "2", "a"), ("7", "2", "b")]),
    # ranges
    ("từ Điều 5 đến Điều 7", [("5", None, None), ("6", None, None), ("7", None, None)]),
    ("Điều 5 đến Điều 7", [("5", None, None), ("6", None, None), ("7", None, None)]),
    ("Điều 5 đến 7", [("5", None, None), ("6", None, None), ("7", None, None)]),
    ("các Điều từ 5 đến 7", [("5", None, None), ("6", None, None), ("7", None, None)]),
    ("Điều 5 tới Điều 6", [("5", None, None), ("6", None, None)]),
    ("Điều 3, từ Điều 5 đến Điều 7", [("3", None, None), ("5", None, None), ("6", None, None), ("7", None, None)]),
    ("khoản 1 đến khoản 3 Điều 7", [("7", "1", None), ("7", "2", None), ("7", "3", None)]),
    ("điểm a đến điểm đ khoản 1 Điều 7", [("7", "1", p) for p in "abcdđ"]),
    ("từ Điều 7 đến Điều 5", [("7", None, None), ("5", None, None)]),          # backwards: the two ends as written
    ("từ Điều 5a đến Điều 7", [("5a", None, None), ("7", None, None)]),        # a suffix: the two ends
])
def test_the_forms_the_fused_reading_reads(written, units) -> None:
    for text in (f"Theo {written} {A}, quy định mẫu.", f"Theo {written} của {A}, quy định mẫu."):
        assert _units(text) == units, text


@pytest.mark.parametrize(("written", "units"), [
    ("Điều 7 và khoản 2", [("7", None, None)]),            # a clause after "và" with no article of its own: not cited
    ("khoản 2 và Điều 7", [("7", None, None)]),
    ("khoản 2 Điều 5 và 6", [("5", "2", None), ("6", None, None)]),       # a clause before a list: its first article
    ("Điều 5, 6 tháng", []),                                               # no law reference after the units
    ("điểm 2 Điều 7", [("7", None, None)]), ("Điều a", []),
])
def test_what_the_fused_reading_never_guesses(written, units) -> None:
    assert _units(f"Theo {written} {A}, quy định mẫu.") == units


def test_the_types_of_laws_it_reads() -> None:
    assert _read("THEO ĐIỀU 6 NGHỊ ĐỊNH 801/2019/NĐ-CP, QUY ĐỊNH NHƯ SAU.") == [(A, "6", None, None)]
    assert _read("Theo Điều 6 Bộ Luật Mẫu 811/2017/QH14.") == [("Bộ luật 811/2017/QH14", "6", None, None)]
    assert _read("Theo Điều 6 LUẬT MẪU TỔ CHỨC NĂM 2017.") == [("Luật MẪU TỔ CHỨC 2017", "6", None, None)]
    assert _read("Theo Điều 6 Thông Tư Liên Tịch 9/2018/TTLT-BMA-BMB.") == [
        ("Thông tư liên tịch 9/2018/TTLT-BMA-BMB", "6", None, None)]
    assert _read("Theo Điều 6 luật sư phải có mặt.") == []           # a lower-case "luật" of prose is never a law
    assert _read("Theo Điều 35 Luật Mẫu 811/2017/QH14, Điều 5 của Luật này.") == [
        ("Luật 811/2017/QH14", "35", None, None), ("Luật 811/2017/QH14", "5", None, None)]


def test_a_provision_in_brackets_after_its_law() -> None:
    assert _read(f"Theo {A} (Điều 6), quy định mẫu.") == [(A, "6", None, None)]
    assert _read(f"Theo {A} ( khoản 2 Điều 6 ), quy định mẫu.") == [(A, "6", "2", None)]
    assert _read("Theo Luật Mẫu Tổ chức 2017 (Điều 5 và 6).") == [("Luật Mẫu Tổ chức 2017", "5", None, None),
                                                                ("Luật Mẫu Tổ chức 2017", "6", None, None)]
    assert _read("Theo 801/2019/NĐ-CP (Điều 6).") == []                   # a bare number: as after the units
    assert _read("Theo Chỉ thị 12/2019/CT-TTg (Điều 6).") == []          # a type profile vileon does not read
    assert _read(f"Theo {A} (xem Điều 6), quy định mẫu.") == []        # only the provision alone in the brackets
    assert _read(f"Theo {A} (Điều 6 quy định mẫu).") == []
    assert _read(f"Theo {A}. (Điều 6).") == []


@pytest.mark.parametrize("eth", ["Ð", "ð"])
def test_the_latin_eth_reads_as_d_with_stroke(eth) -> None:
    text = f"Theo {eth}iều 6 Nghị định 801/2019/N{eth.upper()}-CP và {eth}iều 7 {A}."
    assert _read(text) == [(A, "6", None, None), (A, "7", None, None)]
    raw = f"Theo Ðiều 6 {A}."
    assert len(normalize_answer(raw)) == len(unicodedata.normalize("NFC", raw))        # one character for one
    assert normalize_answer(raw) == f"Theo Điều 6 {A}." and normalize_answer("") == ""


def test_profile_vileon_reads_as_reference() -> None:
    """extract_text_citations (profile vileon) is the reference evaluation's reading: none of the fused forms (D4)."""
    for written in ("Điều 5, 6 và 7", "Điều 7 khoản 2", "Điều 4A", "Ðiều 6", "từ Điều 5 đến Điều 6"):
        refs = extract_text_citations(f"Theo {written} {A}.", documents=False)
        assert [(r.article, r.clause) for r in refs] in ([], [("6", None)], [("7", None)]), written
    assert answer_citations(f"Theo Điều 5, 6 và 7 {A}.") == ([], False)
    assert [r.article for r in answer_citations(f"Theo Điều 5, 6 và 7 {A}.", fused=True)[0]] == ["5", "6", "7"]


def _vileon_corpus() -> list[str]:
    paths = ["Điều 6", "khoản 2 Điều 6", "điểm a khoản 2 Điều 6", "điểm b Điều 6", "Điều 6a", "khoản 3a Điều 12",
             "khoản 2, Điều 6", "điểm a, khoản 2, Điều 6", "điểm a khoản 2, Điều 6", "KHOẢN 2 ĐIỀU 6", "điều 6",
             "Điều 5, Điều 6 và Điều 7", "Điều 5 và Điều 6", "khoản 1 Điều 5; Điều 6", "Điều 5 và khoản 2 Điều 6",
             "Điều 5, điểm a khoản 2 Điều 6", "điểm a1 khoản 3 Điều 7", "Điều 5 hoặc Điều 6", "các Điều 5, Điều 6"]
    laws = [A, f"của {A}", "Nghị định số 801/2019/NĐ-CP ngày 30/12/2019", "Luật Mẫu Tổ chức 2017",
            "Luật Mẫu Tổ chức năm 2017", "Bộ luật Mẫu 811/2017/QH14", "Luật Mẫu Tổ chức", "của Luật này",
            "Thông tư liên tịch 9/2018/TTLT-BMA-BMB", "Quyết định 901/2025/QĐ-UBND", "Luật Mẫu Tổ chức quy định"]
    rng = random.Random(7)
    out = []
    for _ in range(1_000):
        parts = [f"{rng.choice(['Theo', 'Căn cứ', 'theo quy định tại'])} {rng.choice(paths)} {rng.choice(laws)}"
                 for _ in range(rng.randint(1, 4))]
        out.append(rng.choice([", ", ". ", "; ", " và "]).join(parts) + rng.choice([".", ", quy định như sau.", ""]))
    return out


def test_the_fused_reading_reads_every_citation_profile_vileon_reads() -> None:
    """On 1,000 generated answers in the forms profile vileon reads, the fused reading finds each of its citations,
    or the same article with the clause or point the answer wrote ("Điều 5 và khoản 2 Điều 6": khoản 2 Điều 6, where
    profile vileon reads Điều 6; "điểm a1 khoản 3": the point)."""
    for text in _vileon_corpus():
        for documents in (True, False):
            fused = fused_citations(text, documents=documents)
            for r in extract_text_citations(text, documents=documents):
                assert r in fused or any(
                    (f.document, f.article) == (r.document, r.article) and f.clause is not None and (
                        r.clause is None or (f.clause == r.clause and r.point is None and f.point is not None))
                    for f in fused), (text, r)


# ------------------------------------------------------------------------------------------ lists and ranges: bounds
def _changed(known: dict[str, list[int]]):
    calls = []

    def changed(document: str, lo: int, hi: int) -> list[str]:
        calls.append((document, lo, hi))
        return [str(n) for n in sorted(known.get(document, [])) if lo < n < hi]
    return changed, calls


def test_a_long_range_is_read_as_its_ends_and_the_articles_the_pack_knows_changed() -> None:
    changed, calls = _changed({A: [3, 120, 250, 400]})
    assert _units(f"Theo từ Điều 1 đến Điều 300 {A}.") == [("1", None, None), ("300", None, None)]
    assert _read(f"Theo từ Điều 1 đến Điều 300 {A}.", changed=changed) == [
        (A, "1", None, None), (A, "3", None, None), (A, "120", None, None), (A, "250", None, None),
        (A, "300", None, None)]
    assert calls == [(A, 1, 300)]        # 400 lies outside the range: never cited


def test_a_long_list_is_read_as_its_ends_and_the_listed_articles_the_pack_knows_changed() -> None:
    listed = list(range(1, 200, 2))                                       # 100 odd articles
    changed, _ = _changed({A: [2, 7, 51, 199]})
    got = _units("Theo Điều " + ", ".join(map(str, listed)) + f" {A}.")
    assert got == [("1", None, None), ("199", None, None)]
    got = [a for _, a, _, _ in _read("Theo Điều " + ", ".join(map(str, listed)) + f" {A}.", changed=changed)]
    assert got == ["1", "7", "51", "199"]                                   # 2 is not listed: never cited


def test_a_group_of_at_most_max_range_units_is_read_unit_by_unit() -> None:
    assert len(_units(f"Theo từ Điều 1 đến Điều {MAX_RANGE} {A}.")) == MAX_RANGE
    assert _units(f"Theo từ Điều 1 đến Điều {MAX_RANGE + 1} {A}.") == [("1", None, None),
                                                                       (str(MAX_RANGE + 1), None, None)]
    assert len(_units("Theo Điều 5, " * 30_000 + A)) == 1                   # one unit written many times


def test_an_answer_shares_law_references_among_max_shared_units_at_most() -> None:
    groups = MAX_SHARED // 9 + 20             # 9 shared units each, then the ends alone, then the first unit alone
    text = " ".join(f"Theo từ Điều 1 đến Điều 10 Nghị định {d}/2019/NĐ-CP." for d in range(1, groups + 1))
    refs = fused_citations(text, documents=False)
    by_doc: dict[str, int] = {}
    for r in refs:
        by_doc[r.document] = by_doc.get(r.document, 0) + 1
    assert sum(n - 1 for n in by_doc.values()) == MAX_SHARED
    assert len(by_doc) == groups and min(by_doc.values()) == 1               # past the budget: the first unit alone


def test_the_pack_lookup_for_a_long_range_is_made_once_per_document() -> None:
    class Index:
        calls = 0

        def resolve(self, ref, *, on=None, issuer=None):
            Index.calls += 1
            return type("R", (), {"doc_id": "A801"})()

        def article_changes(self, doc_id):
            return [type("Ch", (), {"article_no": n})() for n in ("6", "6a", "70", "Điều 9")]

    changed = C.changed_articles(Index(), "2025-06-01")
    text = " ".join([f"Theo từ Điều 1 đến Điều 100 {A}."] * 3 + [f"Theo từ Điều 50 đến Điều 200 {A}."])
    assert [a for _, a, _, _ in _read(text, changed=changed)] == ["1", "6", "70", "100", "50", "200"]
    assert Index.calls == 1
    assert C.changed_articles(object())(A, 1, 100) == []                    # no article level: no lookup

    class Unknown(Index):
        def article_changes(self, doc_id):
            raise KeyError(doc_id)

    assert C.changed_articles(Unknown())(A, 1, 100) == []                   # a document the pack lacks: none


# ---------------------------------------------------------------------------------- a reference naming a provision
@pytest.mark.parametrize(("ref", "want"), [
    (f"Điều 6 {A}", (A, "6", None, None)), (f"khoản 2 Điều 5 của {A}", (A, "5", "2", None)),
    (f"điểm a khoản 2 Điều 5 {A}", (A, "5", "2", "a")), (f"điểm a) khoản 2 Điều 5 {A}", (A, "5", "2", "a")),
    (f"Điều 6, {A}", (A, "6", None, None)), (f"Điều 6a {A}", (A, "6a", None, None)),
    (A, (A, None, None, None)), ("Điều 6", ("Điều 6", None, None, None)), ("", ("", None, None, None)),
    # the forms read since SEM-16, SEM-17, SEM-24
    (f"Điều 7 khoản 2 {A}", (A, "7", "2", None)), (f"Điều 7, khoản 2, điểm a {A}", (A, "7", "2", "a")),
    (f"Điều 7 điểm a {A}", (A, "7", None, "a")), (f"Điều 4A {A}", (A, "4a", None, None)),
    (f"ĐIỀU 4 KHOẢN 2 {A}", (A, "4", "2", None)), (f"Ðiều 6 {A}", (A, "6", None, None)),
    ("Điều 6 Nghị định 801/2019/NÐ-CP", (A, "6", None, None)), (f"khoản 2 Điều 5 điểm a {A}", (f"điểm a {A}", "5", "2", None)),
])
def test_split_provision(ref, want) -> None:
    assert split_provision(ref) == want


def test_the_cleaners_read_upper_case_and_eth() -> None:
    assert (C._clean_article("4A"), C._clean_clause("2A"), C._clean_point("Đ")) == ("4a", "2a", "đ")
    # profile vileon's point reader is the reference evaluation's (one letter, no eth, no digit: RC-1); the fused one reads them
    assert (C._clean_point("Ð"), C._clean_point("a1"), C._f_point("Ð"), C._f_point("a1")) == (None, None, "đ", "a1")


def test_answers_in_nfd_read_like_nfc() -> None:
    text = f"Theo Điều 7 khoản 2 và điểm a1 khoản 3 Điều 8 {A}, từ Điều 9 đến Điều 11 {A}."
    assert fused_citations(unicodedata.normalize("NFD", text)) == fused_citations(text)


def test_the_fused_reading_is_fast_on_long_answers() -> None:
    cases = {
        "5,000 clause citations": "Theo " + "; ".join(f"khoản {k} Điều {a} {A}" for a in range(1, 51)
                                                     for k in range(1, 101)) + ".",
        "a list of 999 articles": "Theo Điều " + ", ".join(str(i) for i in range(1, 1000)) + f" {A}.",
        "5,000 long ranges": " ".join(f"Từ Điều 1 đến Điều 999 {A}." for _ in range(5_000)),
        "5,000 brackets": " ".join(f"{A} (Điều {i % 999 + 1})." for i in range(5_000)),
        "200 kB of unit words": "Điều khoản điểm " * 12_000,
        "200 kB of a list": "Điều 5, " * 25_000 + A,
        "200 kB of eth": "Ðiều 5 " * 30_000 + A,
    }
    for name, text in cases.items():
        t0 = time.perf_counter()
        fused_citations(text)
        assert time.perf_counter() - t0 < limit(1.0), name
    assert re.match(r"^\d", str(MAX_SHARED))
