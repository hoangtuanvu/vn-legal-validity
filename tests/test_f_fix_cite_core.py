"""A defect found while fixing the citation reader, outside its files (index.py's check_answer loop),
since fixed; the record (scenario, evidence, suggested fix) is FIX-CITE-1.
Synthetic data only (invented decree numbers and names).
"""

from __future__ import annotations

import random
import re
import time

import pytest

from vn_legal_validity.index import _Finder, _number_regex


def _growth(run, small: int, large: int) -> float:
    """How much longer the large input takes than the small one (a linear check grows ~large/small; quadratic
    ~(large/small)²). Each size's best of three runs, so a busy machine or a coverage tracer does not decide."""
    def timed(n: int) -> float:
        best = float("inf")
        for _ in range(3):
            t0 = time.perf_counter()
            run(n)
            best = min(best, time.perf_counter() - t0)
        return best
    timed(small)                                      # warm caches
    return timed(large) / max(timed(small), 1e-4)


def _lists(groups: int) -> str:
    """Twenty articles named with one law reference, ``groups`` times, each law another invented decree."""
    return " ".join("Theo " + ", ".join(f"Điều {i}" for i in range(1, 21)) + f" Nghị định {d}/2031/NĐ-CP."
                    for d in range(1, groups + 1))


# FIX-CITE-1 fixed: check_answer locates references with one index._Finder per answer.
def test_fix_cite_1_citations_sharing_one_law_reference_are_located_in_linear_time(idx_v) -> None:
    ratio = _growth(lambda n: idx_v.check_answer(_lists(n), "2026-12-09"), 40, 160)
    assert ratio < 8, ratio


def test_the_fused_reading_keeps_such_answers_linear(idx_f) -> None:
    """The fused profiles read at most MAX_SHARED units that share a law reference, so the same answers stay linear
    there whatever _span costs per citation."""
    ratio = _growth(lambda n: idx_f.check_answer(_lists(n), "2026-12-09"), 40, 160)
    assert ratio < 8, ratio


def _texts(seed: int) -> list[str]:
    """Answers where one number or name recurs, overlaps itself, hides behind a letter or "/", or has other digits."""
    rnd = random.Random(seed)
    pieces = ["Nghị định 1/2031/NĐ-CP", "1/2031/NĐ-CP", "11/2031/NĐ-CP", "a1/2031/NĐ-CP", "x/1/2031/NĐ-CP",
              "1 / 2031 / nđ-cp", "1/2031/NĐ-CPX", "Điều 1", "khoản 1", "1/2031", "10/2031/NĐ-CP", "Luật Mẫu 2031",
              "luật mẫu  2031", "Luật Mẫu Luật Mẫu 2031", "١/2031/NĐ-CP", "Thông tư 45a/2030/TT-BMA", "45a/2030/tt-bma",
              ", ", "; ", ". ", "\n", " và "]
    return ["".join(rnd.choice(pieces) for _ in range(rnd.randint(0, 60))) for _ in range(300)]


@pytest.mark.parametrize("seed", range(5))
def test_the_finder_finds_what_the_regex_finds(seed) -> None:
    """index._Finder.search == rx.search(body, pos) or rx.search(body), for any sequence of positions (forwards,
    backwards, repeated), numbers that start with digits or not, and names."""
    rnd = random.Random(seed)
    regexes = [(_number_regex(n), d) for n, d in (("1/2031/NĐ-CP", "1"), ("10/2031/NĐ-CP", "10"),
                                                  ("45a/2030/TT-BMA", "45"), ("1/2031", "1"))]
    regexes += [(re.compile(r"Luật\s+Mẫu\s+2031", re.I), None), (re.compile(r"Luật\s+Mẫu\s+Luật", re.I), None)]
    for body in _texts(seed):
        finder = _Finder(body)
        _Finder.PROBES, probes = 2, _Finder.PROBES          # a small budget: the regex's own search takes over
        try:
            for _ in range(40):
                rx, digits = rnd.choice(regexes)
                pos = rnd.randint(0, len(body))
                assert _same(finder.search(rx, pos, digits), rx.search(body, pos) or rx.search(body))
        finally:
            _Finder.PROBES = probes


def _same(a, b) -> bool:
    return (a is None and b is None) or (a is not None and b is not None and a.span() == b.span())
