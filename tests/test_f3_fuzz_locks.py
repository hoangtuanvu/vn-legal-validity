"""Locks of the fuzzing runs: properties the mutation, differential and hostile-input runs found to hold,
as fast seeded generators over invented texts and the synthetic article world (tests/synth_articles.py).

- the parser: whitespace-only and NFC/NFD mutations give the same parse; a repeal always comes from an instruction
  that carries a repeal verb; swapping "Sửa đổi"/"Bãi bỏ" on one line changes only that line's changes; every
  reason code is one of REASONS; no exception on any mutation;
- the check: meaning-preserving rewrites of an answer (NFD, the Latin eth, upper case, no-break spaces, line breaks
  inside a reference, lower-case unit words, a comma or "của" between unit and law, bold around the whole
  reference, unrelated sentences between citations) give the same verdicts; profile vileon never gives article
  output; hostile answers stay linear and bounded.
"""

from __future__ import annotations

import random
import re
import time
import unicodedata

import pytest

from tests.synth_articles import ON, world_index
from tests.timing import limit
from vn_legal_validity import amendments
from vn_legal_validity.amendments import REASONS, parse_document

DECREE = "CHÍNH PHỦ\nSố: 99/2033/NĐ-CP\nHà Nội, ngày 01 tháng 02 năm 2033\nNGHỊ ĐỊNH\nSỬA ĐỔI MẪU\n"
# invented amending texts in the drafting forms the parser reads
TEXTS = [
    DECREE + "Điều 1. Sửa đổi, bổ sung một số điều của Nghị định số 15/2031/NĐ-CP ngày 10 tháng 3 năm 2031 của "
             "Chính phủ\n1. Sửa đổi, bổ sung khoản 2 Điều 5 như sau:\n“2. Nội dung mẫu mới của khoản 2.”\n"
             "2. Bãi bỏ điểm c khoản 1 Điều 7.\n3. Bổ sung Điều 9a vào sau Điều 9 như sau:\n“Điều 9a. Mẫu mới\n"
             "Nội dung mẫu.”\n4. Thay thế cụm từ “cơ quan mẫu” bằng cụm từ “cơ quan mới” tại khoản 3 Điều 11.\n"
             "Điều 2. Hiệu lực thi hành\nNghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2033.\n",
    DECREE + "Điều 1. Bãi bỏ một số điều của Thông tư số 22/2030/TT-BMA\n1. Bãi bỏ Điều 3, Điều 4 và khoản 2 Điều 6.\n"
             "2. Khoản 1 Điều 8 được sửa đổi như sau:\n“1. Nội dung mẫu.”\nĐiều 2. Hiệu lực thi hành\n"
             "1. Nghị định này có hiệu lực thi hành từ ngày 15 tháng 8 năm 2033.\n2. Bãi bỏ khoản 4 Điều 12 Thông tư "
             "số 22/2030/TT-BMA kể từ ngày 01 tháng 01 năm 2034.\n",
    DECREE + "Điều 1. Sửa đổi, bổ sung một số điều của Quy chế mẫu ban hành kèm theo Quyết định số 41/2032/QĐ-UBND\n"
             "1. Điều 7 được sửa đổi, bổ sung như sau:\n“Điều 7. Trách nhiệm mẫu\nNội dung mẫu.”\n"
             "2. Bãi bỏ khoản 3 Điều 9 và Điều 10.\nĐiều 2. Hiệu lực thi hành\n"
             "Nghị định này có hiệu lực thi hành từ ngày 01 tháng 9 năm 2033.\n",
]
REPEAL_VERB = re.compile(r"(?<!\w)(?:bãi\s+bỏ|h[uủ]y\s+bỏ|huỷ\s+bỏ|bỏ|h[uủ]y|hết\s+hiệu\s+lực|không\s+còn\s+hiệu\s+lực|"
                         r"thay\s+thế)(?!\w)", re.I)


def spaces(text: str, rng: random.Random, ch: str, p: float = 0.3) -> str:
    return "".join(ch if c == " " and rng.random() < p else c for c in text)


def invisibles(text: str, rng: random.Random, p: float = 0.02) -> str:
    return "".join((rng.choice("​‌‍⁠﻿­") if rng.random() < p else "") + c for c in text)


IDENTITY = {
    "nfd": lambda t, r: unicodedata.normalize("NFD", t),
    "nbsp": lambda t, r: spaces(t, r, " "),
    "narrow-nbsp": lambda t, r: spaces(t, r, " "),
    "thin-space": lambda t, r: spaces(t, r, " "),
    "tab": lambda t, r: spaces(t, r, "\t"),
    "invisibles": lambda t, r: invisibles(t, r),
    "crlf": lambda t, r: t.replace("\n", "\r\n"),
    "nfd-nbsp": lambda t, r: spaces(unicodedata.normalize("NFD", t), r, " "),
}


@pytest.mark.parametrize("name", list(IDENTITY))
@pytest.mark.parametrize("seed", range(3))
def test_whitespace_only_and_nfd_mutations_give_the_same_parse(name: str, seed: int) -> None:
    for k, text in enumerate(TEXTS):
        mutated = IDENTITY[name](text, random.Random(seed * 100 + k))
        assert parse_document(mutated) == parse_document(text), (name, seed, k)


def _line_mutations(text: str, rng: random.Random) -> list[str]:
    lines = text.split("\n")
    out = []
    for _ in range(4):
        i = rng.randrange(len(lines))
        out.append("\n".join(lines[:i] + lines[i + 1:]))                            # a line deleted
        if i + 1 < len(lines):
            out.append("\n".join(lines[:i] + [lines[i] + " " + lines[i + 1]] + lines[i + 2:]))     # two merged
        ln = lines[i]
        cut = [j for j, c in enumerate(ln) if c == " "]
        if cut:
            j = rng.choice(cut)
            out.append("\n".join(lines[:i] + [ln[:j], ln[j + 1:]] + lines[i + 1:]))   # wrapped mid-sentence
            out.append("\n".join(lines[:i] + [ln[:j] + " “" + ln[j:]] + lines[i + 1:]))  # an unclosed quote
    return out


@pytest.mark.parametrize("seed", range(5))
def test_every_repeal_comes_from_an_instruction_with_a_repeal_verb_and_reasons_stay_known(seed: int) -> None:
    rng = random.Random(seed)
    for text in TEXTS:
        for mutated in [text, *_line_mutations(text, rng)]:
            result, sources = amendments._parse(mutated)
            for tp, (srcs, _) in zip(result.targets, sources, strict=True):
                assert set(tp.unparsed) <= set(REASONS)
                for change, src in zip(tp.changes, srcs, strict=True):
                    if change.op == "repealed":
                        chain = src.split("] ", 1)[-1].split(" ⟫ ")
                        assert any(REPEAL_VERB.search(amendments._mask_quotes(part)) for part in chain), src


def test_swapping_sua_doi_and_bai_bo_on_one_line_changes_only_that_line() -> None:
    text = TEXTS[0]
    swapped = text.replace("2. Bãi bỏ điểm c khoản 1 Điều 7.", "2. Sửa đổi điểm c khoản 1 Điều 7.")
    before = {(c.article_no, c.clause, c.point): c.op for tp in parse_document(text).targets for c in tp.changes}
    after = {(c.article_no, c.clause, c.point): c.op for tp in parse_document(swapped).targets for c in tp.changes}
    assert before.pop(("7", "1", "c")) == "repealed" and after.pop(("7", "1", "c")) == "amended"
    assert before == after


# ----------------------------------------------------------------------------------------------- the check
A = "Nghị định 801/2019/NĐ-CP"
L = "Luật Mẫu Tổ chức 811/2017/QH14"
FILLER = "Người dân cần chuẩn bị đầy đủ giấy tờ trước khi nộp hồ sơ."


@pytest.fixture(scope="module")
def world(fused_pack):
    """Điều 6 of A801 repealed and khoản 2 Điều 5 amended by B802 (known article by article); the law L811 never
    amended."""
    return world_index(fused_pack, events=[("B802", "A801", "amended", "2022-01-01")],
                       parses=[("B802", "A801", "parsed")],
                       changes=[("B802", "A801", "6", None, None, "repealed", "2022-01-01", "3"),
                                ("B802", "A801", "5", "2", None, "amended", "2022-01-01", "4")])


BASE = [f"Theo Điều 6 {A}, người vi phạm bị xử phạt.", f"Căn cứ khoản 2 Điều 5 {A} thì hồ sơ phải đầy đủ.",
        f"Khoản 1 Điều 3 {L} quy định rõ vấn đề này.", f"Theo khoản 3 Điều 9 {A}, thời hạn là 15 ngày."]
REWRITES = {
    "nfd": lambda s: unicodedata.normalize("NFD", s),
    "eth": lambda s: s.replace("Đ", "Ð").replace("đ", "ð"),
    "upper": lambda s: s.upper(),
    "nbsp": lambda s: s.replace(" ", " "),
    "newline-in-ref": lambda s: s.replace("Điều ", "Điều\n").replace("Nghị định", "Nghị\nđịnh"),
    "lower-unit": lambda s: s.replace("Điều", "điều").replace("Khoản", "khoản"),
    "comma": lambda s: s.replace(f"6 {A}", f"6, {A}").replace(f"5 {A}", f"5, {A}"),
    "cua": lambda s: s.replace(f"6 {A}", f"6 của {A}").replace(f"5 {A}", f"5 của {A}"),
    "double-space": lambda s: s.replace(" ", "  "),
    "bold-whole": lambda s: re.sub(r"((?:[Kk]hoản \d+ )?Điều \d+ (?:Nghị định|Luật)[^,]*?\d{4}/[A-ZĐ\d-]+)", r"**\1**", s),
}


def verdicts(idx, sentences: list[str], joiner: str = " ") -> list[tuple]:
    rep = idx.check_answer(joiner.join(sentences), ON)
    return [(c.resolution.doc_id, c.article, c.clause, c.point, c.flag) for c in rep.citations]


def test_the_base_answer_s_verdicts(world) -> None:
    assert verdicts(world, BASE) == [("A801", "6", None, None, "article_repealed"),
                                     ("A801", "5", "2", None, "article_amended"),
                                     ("L811", "3", "1", None, "ok"), ("A801", "9", "3", None, "ok")]


@pytest.mark.parametrize("name", list(REWRITES))
def test_meaning_preserving_rewrites_keep_every_verdict(world, name: str) -> None:
    assert verdicts(world, [REWRITES[name](s) for s in BASE]) == verdicts(world, BASE)


@pytest.mark.parametrize("seed", range(5))
def test_unrelated_sentences_between_citations_change_no_verdict(world, seed: int) -> None:
    rng = random.Random(seed)
    order = list(BASE)
    rng.shuffle(order)
    padded = []
    for s in order:
        padded.append(s)
        padded += [FILLER] * rng.randint(0, 3)
    assert sorted(verdicts(world, padded)) == sorted(verdicts(world, order))
    assert sorted(verdicts(world, order, "\n\n")) == sorted(verdicts(world, order))


def test_profile_vileon_never_gives_article_output(fused_pack) -> None:
    idx = world_index(fused_pack, events=[("B802", "A801", "amended", "2022-01-01")],
                      parses=[("B802", "A801", "parsed")], profile="vileon",
                      changes=[("B802", "A801", "6", None, None, "repealed", "2022-01-01", "3")])
    for name, f in {"base": lambda s: s, **REWRITES}.items():
        for c in idx.check_answer(" ".join(f(s) for s in BASE), ON).citations:
            assert c.article_validity is None and not c.flag.startswith("article_"), (name, c)


HOSTILE = {
    "digit-run": lambda n: "Theo Điều " + "1" * n + f" {A}.",
    "clause-list": lambda n: "Theo khoản " + ", ".join(str(i % 9 + 1) for i in range(n // 3)) + f" Điều 6 {A}.",
    "nested-quotes": lambda n: "“" * (n // 2) + f"Điều 6 {A}" + "”" * (n // 2),
    "unclosed-fences": lambda n: "```json {\"citations\": [" * (n // 24),
    "deep-json": lambda n: "```json\n" + "{\"citations\": [" * (n // 16) + "```",
    "repeated-reference": lambda n: (f"Theo Điều 6 {A}. " * (n // 30 + 1))[:n],
}


@pytest.mark.parametrize("name", list(HOSTILE))
def test_hostile_answers_are_checked_in_linear_time_with_bounded_citations(world, name: str) -> None:
    small, big = HOSTILE[name](20_000), HOSTILE[name](160_000)
    best = []
    for text in (small, big):
        times = []
        for _ in range(3):
            t0 = time.perf_counter()
            rep = world.check_answer(text, ON)
            times.append(time.perf_counter() - t0)
            assert len(rep.citations) <= 200
        best.append(min(times))
    assert best[1] < limit(2.0)
    assert best[1] <= 8 * 1.5 * best[0] + 0.05      # 8 times the input: linear, with room for noise
