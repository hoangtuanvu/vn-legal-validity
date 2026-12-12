"""Citations in an answer: the JSON output contract, and a free-text extractor for answers without it.

Ported from the reference evaluation (the reference evaluation's ``citations.py``) with only the import path changed, so the guard reads an
answer the way the benchmark scored it. Parsing only; resolving a reference is ``ValidityIndex.resolve``.

The free-text extractor follows the reading rules of ViLeOn's gold resolver (``eval_retrieval.explicit_mention``):
a law reference right after "Điều N" (by number, or by type + name [+ year]), plus three cases common in answers:
a clause/point path before the article ("điểm a khoản 2 Điều 7"), a list of articles sharing one law reference
("Điều 7, Điều 8 và Điều 9 Nghị định ..."), and the anaphora "... của Luật này", which refers to the nearest
preceding law reference of that type. That is profile ``vileon``'s reading, kept as the reference evaluation has it (conformance).

The fused profiles read more of what answers write (:func:`fused_citations`, beside it): the path in either order
("Điều 7 khoản 2"), "Điều 4A", "điểm a1", lists and ranges of any unit, a law's type in capitals, an article in
brackets after its law, and "Ð" (U+00D0) read as "Đ" (:func:`normalize_answer`).
"""

from __future__ import annotations

import bisect
import json
import re
import unicodedata
from collections.abc import Callable, Iterable, Iterator
from dataclasses import asdict, dataclass
from typing import Any

from vn_legal_validity.vendor import vnlegal_text as V

LAWTYPES = (r"(Bộ luật|Luật|Nghị định|Thông tư liên tịch|Thông tư|Nghị quyết liên tịch|Nghị quyết|Pháp lệnh|"
            r"Quyết định|Hiến pháp)")
NAME_TYPES = {"Bộ luật", "Luật", "Pháp lệnh", "Hiến pháp"}
NUMPAT = (r"\d{1,5}[a-z]?/\d{4}/[A-ZĐ][A-ZĐa-z0-9]*(?:[-/][A-ZĐa-z0-9]+)*"
          r"|\d{1,5}/[A-ZĐ][A-ZĐ0-9]*-[A-ZĐa-z0-9]+(?:-[A-ZĐa-z0-9]+)*")
ART = r"\d{1,3}[a-zđ]?"
_ARTICLE_RE = re.compile(r"(?:(?i:điểm)\s+([a-zđ])\s*,?\s*)?(?:(?i:khoản)\s+(\d{1,3}[a-zđ]?)\s*,?\s*)?"
                         r"(?i:điều)\s+(" + ART + r")(?![\w/])")
_LIST_SEP = re.compile(r"\s*(?:,|và|hoặc|;)\s*(?:(?i:điểm)\s+[a-zđ]\s*,?\s*)?(?:(?i:khoản)\s+\d{1,3}[a-zđ]?\s*,?\s*)?"
                       r"(?i:điều)\s+(" + ART + r")(?![\w/])")
_REF_NUM = re.compile(r"^\s*(?:,\s*)?(?:của\s+)?" + LAWTYPES + r"\s+(?:số\s+)?(" + NUMPAT + ")")
# A law's name between its type and its number: never across a conjunction or into another law's type, so that
# "Luật Đất đai và Nghị định số 43/2014/NĐ-CP" does not become "Luật 43/2014/NĐ-CP".
_NAME_SPAN = (r"(?:(?!\s(?:và|hoặc|cùng với|cũng như)\s|(?:Bộ luật|Luật|Nghị định|Thông tư|Nghị quyết|Pháp lệnh|"
              r"Quyết định|Hiến pháp)\b)[^\d\n,.;:()“”\"]){2,80}?")
# "Bộ luật Lao động số 45/2019/QH14", "Luật Đất đai 31/2024/QH15": a name, then the number
_REF_NAME_NUM = re.compile(r"^\s*(?:,\s*)?(?:của\s+)?" + LAWTYPES + r"\s+" + _NAME_SPAN + r"\s+(?:số\s+)?(" + NUMPAT + ")")
_REF_NAME_YEAR = re.compile(r"^\s*(?:,\s*)?(?:của\s+)?" + LAWTYPES +
                            r"\s+([^\d\n,.;:()“”\"]{2,80}?)\s+(?:năm\s+)?(\d{4})(?!\d|/)")
_REF_NAME = re.compile(r"^\s*(?:,\s*)?(?:của\s+)?" + LAWTYPES +
                       r"\s+([^\d\n,.;:()“”\"]{2,80}?)\s*(?:quy định|như sau|về|thì|có|được|nêu|hiện hành|và|hoặc|,|\.|;|:|\(|$)")
_REF_THIS = re.compile(r"^\s*(?:,\s*)?(?:của\s+)?" + LAWTYPES + r"\s+này\b")
_DOC_MENTION = re.compile(LAWTYPES + r"\s+(?:" + _NAME_SPAN + r"\s+)?(?:số\s+)?(" + NUMPAT + ")")
_CONTRACT_START = re.compile(r"\{\s*\"citations\"\s*:")
_NAME_MENTION = re.compile(r"(Bộ luật|Luật|Pháp lệnh|Hiến pháp)\s+([A-ZĐ][^\d\n,.;:()“”\"]{1,80}?)\s+(?:năm\s+)?(\d{4})"
                           r"(?!\d|/)")
# A fenced JSON block, as the reference evaluation reads it. Kept for reference and for callers; this module finds the blocks with
# :func:`_json_blocks`, which returns what ``_JSON_BLOCK.finditer`` returns in linear time (SEM-21).
_JSON_BLOCK = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S)
_STOP_NAME = re.compile(r"\s+(?:số|quy định|như sau|về|thì|có|được|nêu|hiện hành|này)$")


@dataclass(frozen=True)
class CitedRef:
    """One cited provision or document, as written. ``document`` is a number or a type + name [+ year]."""

    document: str
    article: str | None = None
    clause: str | None = None
    point: str | None = None
    source: str = "text"  # "contract" or "text"

    def to_dict(self) -> dict:
        return asdict(self)


def _as_text(v) -> str:
    """JSON numbers as written by a model (35, 35.0) -> '35'."""
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float)) and float(v).is_integer():
        return str(int(v))
    return str(v).strip()


def _clean_article(a) -> str | None:
    if a is None:
        return None
    m = re.match(r"(?i)^(?:điều\s+)?(\d{1,3}[a-zđ]?)\.?$", _as_text(a))
    return m.group(1).lower() if m else None


def _clean_clause(c) -> str | None:
    if c is None or _as_text(c) == "":
        return None
    m = re.match(r"(?i)^(?:khoản\s+)?(\d{1,3}[a-zđ]?)\.?$", _as_text(c))
    return m.group(1).lower() if m else None


def _clean_point(p) -> str | None:
    if p is None or str(p).strip() == "":
        return None
    m = re.match(r"(?i)^(?:điểm\s+)?([a-zđ])\)?\.?$", str(p).strip())
    return m.group(1).lower() if m else None


# --- unit numbers in the fused profiles (D14) ----------------------------------------------------------------------
# Profile vileon reads numbers as the reference evaluation does (the three readers above). The fused profiles read them canonical
# before any matching: any Unicode decimal digit as its ASCII digit ("６", "٦"), leading zeros dropped ("06", "006"),
# a letter suffix in lower case ("4A"), the Latin eth as "đ"; a point may carry a digit ("a1").
_OTHER_DIGIT = re.compile(r"[^\D0-9]")             # a decimal digit (Unicode Nd) that is not ASCII (one class: fast)
_F_ARTICLE_NO = re.compile(r"(?i)^(?:điều\s+)?0*(\d{1,3})([a-zđ]?)\.?$")
_F_CLAUSE_NO = re.compile(r"(?i)^(?:khoản\s+)?0*(\d{1,3})([a-zđ]?)\.?$")
_F_POINT_NO = re.compile(r"(?i)^(?:điểm\s+)?([a-zđ]\d?)\)?\.?$")


def ascii_digits(text: str) -> str:
    """Every Unicode decimal digit as its ASCII digit, one character for one (offsets keep their meaning)."""
    if not text or not _OTHER_DIGIT.search(text):
        return text
    return _OTHER_DIGIT.sub(lambda m: str(unicodedata.decimal(m.group())), text)


def _f_text(v) -> str:
    return normalize_answer(_as_text(v))


def _f_article(a) -> str | None:
    """An article number as the fused profiles hold it: "06", "Điều 006", "６", "4A" -> "6", "6", "6", "4a"."""
    if a is None:
        return None
    m = _F_ARTICLE_NO.match(_f_text(a))
    return f"{int(m.group(1))}{m.group(2).lower()}" if m else None


def _f_clause(c) -> str | None:
    if c is None or _as_text(c) == "":
        return None
    m = _F_CLAUSE_NO.match(_f_text(c))
    return f"{int(m.group(1))}{m.group(2).lower()}" if m else None


def _f_point(p) -> str | None:
    if p is None or str(p).strip() == "":
        return None
    m = _F_POINT_NO.match(_f_text(str(p).strip()))
    return m.group(1).lower() if m else None


# --- the JSON contract ------------------------------------------------------------------------------------------
_FENCE_OPEN = re.compile(r"```(?:json)?\s*\{")
_FENCE_CLOSE = re.compile(r"\}(?=\s*```)")
_FENCE_END = re.compile(r"\s*```")
_JSON_ERRORS = (json.JSONDecodeError, ValueError, RecursionError)


def _json_blocks(text: str) -> list[tuple[int, int, str]]:
    """The fenced JSON blocks of ``text`` as (start, end, the object's text): what ``_JSON_BLOCK.finditer`` finds, in
    linear time. The lazy pattern ends an opener's block at the first "}" after its "{" that a fence follows, so those
    "}" positions are found once and each opener takes the next one; an opener with none ends the search, since every
    later opener's "{" lies further on (the pattern rescanned the rest of the text from every opener: SEM-21)."""
    closers = [m.start() for m in _FENCE_CLOSE.finditer(text)]
    out: list[tuple[int, int, str]] = []
    pos = 0
    while closers:
        m = _FENCE_OPEN.search(text, pos)
        if m is None:
            break
        brace = m.end() - 1
        k = bisect.bisect_right(closers, brace)
        if k == len(closers):
            break
        close = closers[k]
        end = _FENCE_END.match(text, close + 1)
        assert end is not None              # the closer's lookahead saw the fence
        out.append((m.start(), end.end(), text[brace:close + 1]))
        pos = end.end()
    return out


def _loads(raw: str) -> Any:
    """A fenced block's object, or None when it does not decode (a nesting too deep for the decoder included: SEM-8)."""
    try:
        return json.loads(raw)
    except _JSON_ERRORS:
        return None


def _unfenced_objects(text: str) -> Iterator[dict]:
    """The objects that open with "citations" in a text without fenced blocks, decoded from each opener (the last one
    first), as ``JSONDecoder.raw_decode`` decodes them from that opener.

    Each decode stops at the nearest later opener that failed to decode: a decode that reaches a failing opener fails
    there too (JSON is context-free: the opener's value fails the same way nested, or the opener's text cannot stand
    where the decode reached it), so the result is the same and a run of unclosed openers costs linear time. A nesting
    too deep for the decoder is a failure (SEM-8)."""
    dec = json.JSONDecoder()
    starts = [m.start() for m in _CONTRACT_START.finditer(text)]
    limit = len(text)
    for s in reversed(starts):
        try:
            obj = dec.raw_decode(text, s)[0] if limit == len(text) else dec.raw_decode(text[s:limit])[0]
        except _JSON_ERRORS:
            limit = s
            continue
        yield obj


def _contract_refs(items: list, fused: bool = False) -> list[CitedRef]:
    article, clause, point = (_f_article, _f_clause, _f_point) if fused else (_clean_article, _clean_clause,
                                                                              _clean_point)
    refs = []
    for c in items:
        if not isinstance(c, dict):
            continue
        try:
            doc = str(c.get("document") or c.get("van_ban") or "").strip()
            if not doc:
                continue
            refs.append(CitedRef(document=normalize_answer(doc) if fused else V.nfc(doc),
                                 article=article(c.get("article", c.get("dieu"))),
                                 clause=clause(c.get("clause", c.get("khoan"))),
                                 point=point(c.get("point", c.get("diem"))), source="contract"))
        except RecursionError:  # pragma: no cover - a value too deep to print yet decoded: not on CPython 3.12
            continue
    return refs


def parse_contract(text: str | None, *, fused: bool = False) -> tuple[list[CitedRef], bool]:
    """Citations from the answer's fenced JSON block (the last one that has a "citations" list).

    Returns (refs, ok): ok is False when there is no valid block. Items without a usable document are dropped.
    ``fused``: the fused profiles' reading of the numbers (canonical article and clause numbers, "a1", "Ð" and any
    Unicode digit read: D14); without it, profile vileon's (the reference evaluation's: one point letter, the numbers as written).
    """
    if not text:
        return [], False
    blocks = _json_blocks(text)
    objs: Iterable[Any] = (_loads(raw) for _, _, raw in reversed(blocks)) if blocks else _unfenced_objects(text)
    for obj in objs:
        if not isinstance(obj, dict) or not isinstance(obj.get("citations"), list):
            continue
        return _dedupe(_contract_refs(obj["citations"], fused)), True
    return [], False


def unit_name(article: str, clause: str | None = None, point: str | None = None) -> str:
    """'Điều 6', 'khoản 2 Điều 5', 'điểm a khoản 2 Điều 5', 'điểm a Điều 5'."""
    return " ".join([*([f"điểm {point}"] if point else []), *([f"khoản {clause}"] if clause else []),
                     f"Điều {article}"])


# --- a reference that names a provision first --------------------------------------------------------------------
_UNIT_NO = r"\d{1,3}[a-zđA-ZĐ]?"          # an article or clause number: "6", "6a", "6A"
_POINT_NO = r"[a-zđA-ZĐ]\d?"              # a point: "a", "đ", "a1"
# Between a provision and its law (fused profiles, D14): blanks, a separator, Markdown emphasis or code marks, quotes
# and brackets, then "của", "tại", "thuộc" or "trong"
_MARKS = "*_`\"'“”‘’«»[]()"
_GAP = r"(?:[\s,.:;–—\-" + re.escape(_MARKS) + r"])*(?:(?i:của|tại|thuộc|trong)(?:[\s" + re.escape(_MARKS) + r"])+)?"
_LEAD_MARKS = r"^[\s" + re.escape(_MARKS) + r"]*"
_PROVISION_REF = re.compile(_LEAD_MARKS + r"(?:(?i:điểm)\s+(" + _POINT_NO + r")\)?\s*,?\s*)?(?:(?i:khoản)\s+(" + _UNIT_NO
                            + r")\s*,?\s*)?(?i:điều)\s+(" + _UNIT_NO + r")(?![\w/])" + _GAP + r"(\S.*?)\s*$", re.S)
# ... and in the other order: "Điều 7 khoản 2 Nghị định …", "Điều 7, khoản 2, điểm a …", "Điều 7 điểm a …"
_PROVISION_REF_ARTICLE_FIRST = re.compile(
    _LEAD_MARKS + r"(?i:điều)\s+(" + _UNIT_NO + r")(?![\w/])(?:\s*,?\s*(?i:khoản)\s+(" + _UNIT_NO + r")(?![\w/]))?"
    r"(?:\s*,?\s*(?i:điểm)\s+(" + _POINT_NO + r")\)?(?![\w/]))?" + _GAP + r"(\S.*?)\s*$", re.S)


def _bare_document(doc: str) -> str:
    """The document part of a provision without the marks around it: "Nghị định X**" -> "Nghị định X"; a closing
    bracket goes only when the part does not open it ("Luật X (sửa đổi)" keeps its own)."""
    while doc:
        last = doc[-1]
        if last in "*_`\"'“”‘’«»" or (last == ")" and doc.count("(") < doc.count(")")) \
                or (last == "]" and doc.count("[") < doc.count("]")):
            doc = doc[:-1].rstrip()
            continue
        break
    return doc


def split_provision(ref: str | None) -> tuple[str, str | None, str | None, str | None]:
    """A reference that names a provision first ("Điều 6 Nghị định 100/2019/NĐ-CP", "khoản 2 Điều 5 của Luật ...",
    "điểm a khoản 2 Điều 5 ...", "Điều 7 khoản 2 ...", "Điều 4A ...", "Điều 6 tại **Nghị định …**") -> (the document
    part, article, clause, point); any other reference is returned whole with three Nones. The fused profiles' reading
    (profile vileon resolves a reference whole, as the reference evaluation does): numbers come back canonical, as ``CitedRef``
    holds them in those profiles ("06" -> "6", "4A" -> "4a"; D14); "Ð" (U+00D0) reads as "Đ" and any Unicode digit as
    its ASCII digit (:func:`normalize_answer`), in the document part too."""
    text = " ".join(normalize_answer(str(ref or "")).split())
    m = _PROVISION_REF.match(text)
    if not m or not m.group(4) or not _bare_document(m.group(4)):
        return text, None, None, None
    if not (m.group(1) or m.group(2)):
        f = _PROVISION_REF_ARTICLE_FIRST.match(text)
        if f and (f.group(2) or f.group(3)) and f.group(4) and _bare_document(f.group(4)):
            return _bare_document(f.group(4)), _f_article(f.group(1)), _f_clause(f.group(2)), _f_point(f.group(3))
    return _bare_document(m.group(4)), _f_article(m.group(3)), _f_clause(m.group(2)), _f_point(m.group(1))


def _law_ref_after(window: str) -> tuple[str, str | None] | None:
    """('number'|'name'|'this:<type>', document text) for the law reference at the start of ``window``."""
    m = _REF_NUM.match(window)
    if m:
        return "number", f"{m.group(1)} {m.group(2)}"
    m = _REF_THIS.match(window)  # "... của Luật này" before a name-then-number reading
    if m:
        return f"this:{m.group(1)}", None
    m = _REF_NAME_NUM.match(window)
    if m:
        return "number", f"{m.group(1)} {m.group(2)}"
    m = _REF_NAME_YEAR.match(window)
    if m and m.group(1) in NAME_TYPES:
        name = _STOP_NAME.sub("", m.group(2).strip())
        return "name", f"{m.group(1)} {name} {m.group(3)}"
    m = _REF_NAME.match(window)
    if m and m.group(1) in NAME_TYPES:
        name = _STOP_NAME.sub("", m.group(2).strip())
        if len(name) >= 2:
            return "name", f"{m.group(1)} {name}"
    return None


def _mentions(text: str) -> list[tuple[int, str, str]]:
    """(offset, type, document text) of every law named by number, or by name and year, in reading order."""
    out = [(m.start(), m.group(1), f"{m.group(1)} {m.group(2)}") for m in _DOC_MENTION.finditer(text)]
    out += [(m.start(), m.group(1), f"{m.group(1)} {_STOP_NAME.sub('', m.group(2).strip())} {m.group(3)}")
            for m in _NAME_MENTION.finditer(text)]
    return sorted(out)


def extract_text_citations(text: str | None, *, documents: bool = True) -> list[CitedRef]:
    """Provisions (and, with ``documents``, documents named by number or name + year) cited in free text."""
    if not text:
        return []
    text = " ".join(V.nfc(text).split())
    mentions = _mentions(text)
    refs: list[CitedRef] = []
    pos = 0
    while True:
        m = _ARTICLE_RE.search(text, pos)
        if not m:
            break
        group = [(m.group(3), m.group(2), m.group(1))]
        end = m.end()
        while True:  # "Điều 7, Điều 8 và Điều 9 <law>"
            lm = _LIST_SEP.match(text, end)
            if not lm:
                break
            group.append((lm.group(1), None, None))
            end = lm.end()
        window = re.split(r"(?<=[a-zđàáảãạ\)])\.\s", text[end:end + 240])[0]
        ref = _law_ref_after(window)
        doc = None
        if ref is not None:
            kind, doc = ref
            if kind.startswith("this:"):
                typ = kind.split(":", 1)[1]
                prior = [d for off, t, d in mentions if off < m.start() and t == typ]
                doc = prior[-1] if prior else None
        if doc:
            for art, clause, point in group:
                refs.append(CitedRef(document=doc, article=_clean_article(art), clause=_clean_clause(clause),
                                     point=_clean_point(point), source="text"))
        pos = end
    if documents:
        cited_docs = {r.document for r in refs}
        for _, _, d in mentions:
            if d not in cited_docs:
                refs.append(CitedRef(document=d, source="text"))
                cited_docs.add(d)
    return _dedupe(refs)


def _dedupe(refs: list[CitedRef]) -> list[CitedRef]:
    seen, out = set(), []
    for r in refs:
        key = (r.document, r.article, r.clause, r.point)
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


# --- the fused profiles' reading ---------------------------------------------------------------------------------
# Profile vileon reads answers exactly as the reference evaluation's benchmark scores them (extract_text_citations, unchanged).
# The fused profiles (vileon+vbpl, +metadata) read every citation that reading finds, and also:
# - "Ð"/"ð" (U+00D0/U+00F0, the Latin eth, drawn like "Đ"/"đ" and common in converted text) as "Đ"/"đ";
# - a path in either order: "điểm a khoản 2 Điều 7", "Điều 7 khoản 2 điểm a", "Điều 7, khoản 2", "khoản 2 của Điều 7";
# - "Điều 4A" (an upper-case suffix) and "điểm a1" (a point with a digit);
# - lists and ranges of any unit: "Điều 5, 6 và 7", "các điều 5 và 6", "Điều 6 và khoản 2 Điều 7", "điểm a, b khoản 2",
#   "từ Điều 5 đến Điều 7", "khoản 1 đến khoản 3";
# - a law's type in capitals or with capitalized words ("NGHỊ ĐỊNH", "Bộ Luật"; never a lower-case "luật" of prose);
# - a provision in brackets right after its law: "Nghị định 100/2019/NĐ-CP (Điều 6)".
# Lists and ranges are bounded, never thousands of citations: the units written with one law reference are read one
# by one up to MAX_RANGE; more (a long range or list) are read as the first and last units and the whole articles in
# them the pack knows changed (``changed``), so the ends carry the document's state and, when the pack does not know
# the document article by article, the caution. In all, the units an answer's law references share beyond their first
# are at most MAX_SHARED; past that, a law reference is read with its first unit alone.
MAX_RANGE = 50                 # units read one by one with one law reference
MAX_SHARED = 150               # units, in all, that share a law reference with an earlier unit
POINTS = tuple("abcdđeghiklmnopqrstuvxy")      # the letters of points, in order


def normalize_answer(text: str) -> str:
    """NFC, with the Latin eth "Ð"/"ð" (U+00D0/U+00F0, drawn like "Đ"/"đ") read as "Đ"/"đ" and every Unicode decimal
    digit as its ASCII digit (full-width "８０１", Arabic-Indic "٦": D14, FZ-11): one character for one, so an offset
    into the result is the same offset into the NFC text."""
    if not text:
        return text
    text = V.nfc(text)
    if "Ð" in text:
        text = text.replace("Ð", "Đ")
    if "ð" in text:
        text = text.replace("ð", "đ")
    return ascii_digits(text)


_TYPES = ("Bộ luật", "Luật", "Nghị định", "Thông tư liên tịch", "Thông tư", "Nghị quyết liên tịch", "Nghị quyết",
          "Pháp lệnh", "Quyết định", "Hiến pháp")        # LAWTYPES' types, as titles write them


def _forms(t: str) -> set[str]:
    """A type as titles write it, in capitals and with capitalized words: "Bộ luật", "BỘ LUẬT", "Bộ Luật"."""
    return {t, t.upper(), " ".join(w[:1].upper() + w[1:] for w in t.split())}


def _alternation(types: Iterable[str]) -> str:
    return "|".join(sorted({f for t in types for f in _forms(t)}, key=len, reverse=True))


_CANON = {f.lower(): t for t in _TYPES for f in _forms(t)}
_F_TYPES = "(" + _alternation(_TYPES) + ")"
# Between the units and their law (D14, FZ-10): blanks, commas, dashes, Markdown emphasis or code marks, quotes and
# brackets ("Điều 6 **Nghị định …**", "“Điều 6” Nghị định …", "Điều 6 (Nghị định …)", "Điều 6 – Nghị định …"), then
# "của", "tại", "thuộc" or "trong". Never a period, colon or semicolon: "Điều 5. …" is a heading, not a citation.
_F_LEAD = (r"^(?:[\s,–—\-" + re.escape(_MARKS) + r"])*(?:(?i:của|tại|thuộc|trong)(?:[\s" + re.escape(_MARKS)
           + r"])+)?")
_F_NAME_SPAN = (r"(?:(?!\s(?i:và|hoặc|cùng với|cũng như)\s|(?:" + _alternation(_TYPES) + r")\b)"
                r"[^\d\n,.;:()“”\"]){2,80}?")
_F_REF_NUM = re.compile(_F_LEAD + _F_TYPES + r"\s+(?:(?i:số)\s+)?(" + NUMPAT + ")")
_F_REF_THIS = re.compile(_F_LEAD + _F_TYPES + r"\s+(?i:này)\b")
_F_REF_NAME_NUM = re.compile(_F_LEAD + _F_TYPES + r"\s+" + _F_NAME_SPAN + r"\s+(?:(?i:số)\s+)?(" + NUMPAT + ")")
_F_REF_NAME_YEAR = re.compile(_F_LEAD + _F_TYPES + r"\s+([^\d\n,.;:()“”\"]{2,80}?)\s+(?:(?i:năm)\s+)?(\d{4})(?!\d|/)")
_F_REF_NAME = re.compile(_F_LEAD + _F_TYPES + r"\s+([^\d\n,.;:()“”\"]{2,80}?)\s*(?:(?i:quy định|như sau|về|thì|có|"
                         r"được|nêu|hiện hành|và|hoặc)|,|\.|;|:|\(|$)")
_F_STOP_NAME = re.compile(r"\s+(?i:số|quy định|như sau|về|thì|có|được|nêu|hiện hành|này)$")
_F_DOC_MENTION = re.compile(_F_TYPES + r"\s+(?:" + _F_NAME_SPAN + r"\s+)?(?:(?i:số)\s+)?(" + NUMPAT + ")")
_F_NAME_MENTION = re.compile("(" + _alternation(NAME_TYPES) + r")\s+([A-ZĐ][^\d\n,.;:()“”\"]{1,80}?)\s+(?:(?i:năm)\s+)?"
                             r"(\d{4})(?!\d|/)")
_F_CLOSE = re.compile(r"\s*[)\]]")
# A unit word and its number. "Điều từ 5 đến 7" starts a range; the number's kind is checked by _number.
_F_UNIT = re.compile(r"(?P<kw>(?i:điều|khoản|điểm))\s+(?:(?i:từ)\s+)?(?P<n>" + _UNIT_NO + "|" + _POINT_NO + r")(?![\w/])")
_F_TO = re.compile(r"\s+(?i:đến|tới)\s+(?:(?i:hết)\s+)?(?:(?P<kw>(?i:điều|khoản|điểm))\s+)?(?P<n>" + _UNIT_NO + "|"
                   + _POINT_NO + r")(?![\w/])")
# The next unit of a list: ", 6", " và 6", ", và Điều 6", "; Điều 6" (after ";" only with its word)
_F_MORE = re.compile(r"(?:\s*,\s*(?:(?i:và|hoặc)\s+)?|\s+(?i:và|hoặc)\s+|\s*;\s*(?=(?i:điều|khoản|điểm)\s))"
                     r"(?:(?P<kw>(?i:điều|khoản|điểm))\s+)?(?P<n>" + _UNIT_NO + "|" + _POINT_NO + r")(?![\w/])")
# Between two units of one path or list: a comma, a semicolon, "và"/"hoặc", or nothing ("khoản 2 Điều 7", "khoản 2
# của Điều 7"); "từ" and "các" may open the next unit
_F_JOIN = re.compile(r"(?P<sep>\s*,\s*(?:(?i:và|hoặc)\s+)?|\s*;\s*|\s+(?i:và|hoặc)\s+|\s+(?:(?i:của)\s+)?)"
                     r"(?:(?i:từ|các)\s+)?(?=(?i:điều|khoản|điểm)\s)")
_F_CONJ = re.compile(r"(?i)và|hoặc")
_F_KIND = {"điều": "A", "khoản": "C", "điểm": "P"}
_SENTENCE = re.compile(r"(?<=[a-zđàáảãạ\)])\.\s")


def _canon(typ: str) -> str:
    return _CANON.get(typ.lower(), typ)


@dataclass(frozen=True)
class _Range:
    """The inside of a range "từ <lo> đến <hi>" (the ends are read as written): the units strictly between them."""

    kind: str               # "A", "C" or "P"
    lo: str
    hi: str

    def size(self) -> int:
        if self.kind == "P":
            return POINTS.index(self.hi) - POINTS.index(self.lo) - 1
        return int(self.hi) - int(self.lo) - 1

    def units(self) -> list[str]:
        if self.kind == "P":
            return list(POINTS[POINTS.index(self.lo) + 1:POINTS.index(self.hi)])
        return [str(n) for n in range(int(self.lo) + 1, int(self.hi))]


_Value = str | _Range
_Unit = tuple[_Value, _Value | None, _Value | None]          # (article, clause, point), as written
_Token = tuple[str, list[_Value], str | None]                # (kind, values, separator before it)


def _number(kind: str, n: str) -> str | None:
    """A unit's number as citations hold it in the fused profiles (lower case; an article or clause number without its
    leading zeros: D14), or None when it is not one of that kind's."""
    if kind == "P":
        return n.lower() if not n[0].isdigit() else None
    if not n[0].isdigit():
        return None
    digits = n.rstrip("abcdefghijklmnopqrstuvwxyzđABCDEFGHIJKLMNOPQRSTUVWXYZĐ")
    return f"{int(digits)}{n[len(digits):].lower()}"


def _expandable(kind: str, a: str, b: str) -> bool:
    if kind == "P":
        return a in POINTS and b in POINTS and POINTS.index(a) < POINTS.index(b)
    return a.isdigit() and b.isdigit() and int(a) < int(b)


def _token(text: str, m: re.Match[str]) -> tuple[str, list[_Value], int] | None:
    """(kind, values, end) of the unit at ``m`` with its list and range continuations ("Điều 5, 6 và 7", "Điều 5 đến
    Điều 9": 5, the inside 6-8, 9); None when the number is not one of the unit's kind ("điểm 2", "Điều a")."""
    kind = _F_KIND[m.group("kw").lower()]
    first = _number(kind, m.group("n"))
    if first is None:
        return None
    values: list[_Value] = [first]
    last = first
    end = m.end()
    while True:
        r = _F_TO.match(text, end)
        if r and (r.group("kw") is None or _F_KIND[r.group("kw").lower()] == kind):
            to = _number(kind, r.group("n"))
            if to is not None:
                if _expandable(kind, last, to) and _Range(kind, last, to).size() > 0:
                    values.append(_Range(kind, last, to))
                values.append(to)
                last, end = to, r.end()
                continue
        nm = _F_MORE.match(text, end)
        if nm and (nm.group("kw") is None or _F_KIND[nm.group("kw").lower()] == kind):
            more = _number(kind, nm.group("n"))
            if more is not None:
                values.append(more)
                last, end = more, nm.end()
                continue
        return kind, values, end


def _group(text: str, m: re.Match[str]) -> tuple[list[_Token], int] | None:
    """The units written together from ``m`` on (a path, a list, ranges), as tokens, and where they end."""
    first = _token(text, m)
    if first is None:
        return None
    kind, values, end = first
    tokens: list[_Token] = [(kind, values, None)]
    while True:
        j = _F_JOIN.match(text, end)
        um = _F_UNIT.match(text, j.end()) if j else None
        tok = _token(text, um) if um else None
        if j is None or tok is None:
            return tokens, end
        sep = j.group("sep")
        tokens.append((tok[0], tok[1], "và" if _F_CONJ.search(sep) else "," if "," in sep else ";" if ";" in sep
                       else None))
        end = tok[2]


def _assemble(tokens: list[_Token]) -> list[_Unit]:
    """The (article, clause, point) units of one group of tokens, in reading order.

    Clauses and points read before an article are its own when the article follows them directly or after a comma
    ("điểm a, b khoản 2 Điều 7", "khoản 2, Điều 7", "Điều 6 và khoản 2 Điều 7"). A point and a clause next to each
    other, or after a comma, are one path ("điểm a khoản 2", "khoản 2 điểm a", "điểm a, khoản 2", "khoản 2, điểm a")
    unless the point starts the next item ("khoản 1, điểm a khoản 2"). Clauses and points right after an article are
    that article's ("Điều 7 khoản 2 điểm a"), and so are those after a comma when no article follows ("Điều 7, khoản
    2"); a clause after "và" with no article of its own is no citation ("Điều 7 và khoản 2 <law>": Điều 7 only). A
    list of articles takes clauses written before it on its first article only ("khoản 2 Điều 5 và 6": khoản 2 Điều
    5, Điều 6), never guessing a unit the answer did not name."""
    out: list[_Unit] = []
    run: list[tuple[_Value | None, _Value | None]] = []      # clauses and points waiting for their article
    run_sep: str | None = None                               # the separator before the run's first unit
    open_art: _Value | None = None                           # an article whose own clauses and points may follow
    tail: list[tuple[_Value | None, _Value | None]] = []     # ... and those read so far
    dest: list[tuple[_Value | None, _Value | None]] | None = None   # where the previous clause or point went
    loose = 0                                                # dest[loose:] are the points read just before
    prev: str | None = None

    def close_article() -> None:
        nonlocal open_art, tail
        if open_art is not None:
            out.extend([(open_art, c, p) for c, p in tail] or [(open_art, None, None)])
        open_art, tail = None, []

    for i, (kind, values, sep) in enumerate(tokens):
        if kind == "A":
            binds = bool(run) and sep in (None, ",")
            if run and not binds and open_art is not None and (tail or run_sep == ","):
                tail.extend(run)
            close_article()
            if binds:
                out.extend((values[0], c, p) for c, p in run)
                out.extend((a, None, None) for a in values[1:])
            else:
                out.extend((a, None, None) for a in values[:-1])
                open_art = values[-1]
            run, run_sep, dest = [], None, None
            prev = kind
            continue
        nxt = tokens[i + 1] if i + 1 < len(tokens) else None
        starts_item = nxt is not None and nxt[0] == "C" and nxt[2] is None      # "điểm a khoản 2" follows
        if kind == "P" and prev == "C" and dest and dest[-1][1] is None and (
                sep is None or (sep == "," and not starts_item)):
            clause = dest.pop()[0]                                  # "khoản 2 điểm a", "khoản 2, điểm a"
            dest.extend((clause, p) for p in values)
            prev = kind
            continue
        if kind == "C" and prev == "P" and dest is not None and (sep is None or (sep == "," and dest is run)):
            here = dest                                             # "điểm a, b khoản 2", "điểm a, khoản 2"
            clauses = list(values)
            for j in range(loose, len(here)):
                if here[j][0] is None:
                    here[j] = (clauses[0], here[j][1])
            here.extend((c, None) for c in clauses[1:])
            prev = kind
            continue
        if sep is None and prev == "A" and open_art is not None:
            here = tail
        elif sep is None and prev in ("C", "P") and dest is not None:
            here = dest
        else:
            here = run
            if not run:
                run_sep = sep
        if kind == "C":
            here.extend((c, None) for c in values)
        else:
            loose = len(here)
            here.extend((None, p) for p in values)
        dest = here
        prev = kind
    if run and open_art is not None and (tail or run_sep == ","):
        tail.extend(run)
    close_article()
    return out


def _size(unit: _Unit) -> int:
    n = 1
    for v in unit:
        if isinstance(v, _Range):
            n *= v.size()
    return n


def _units_of(unit: _Unit) -> Iterator[tuple[str, str | None, str | None]]:
    a, c, p = unit
    for a1 in (a.units() if isinstance(a, _Range) else [a]):
        for c1 in (c.units() if isinstance(c, _Range) else [c]):
            for p1 in (p.units() if isinstance(p, _Range) else [p]):
                yield a1, c1, p1


def _f_law_ref_after(window: str) -> tuple[str, str | None] | None:
    """``_law_ref_after`` with the law's type in any of its written forms; the document text names the type as
    titles write it ("NGHỊ ĐỊNH 100/2019/NĐ-CP" -> "Nghị định 100/2019/NĐ-CP")."""
    m = _F_REF_NUM.match(window)
    if m:
        return "number", f"{_canon(m.group(1))} {m.group(2)}"
    m = _F_REF_THIS.match(window)
    if m:
        return f"this:{_canon(m.group(1))}", None
    m = _F_REF_NAME_NUM.match(window)
    if m:
        return "number", f"{_canon(m.group(1))} {m.group(2)}"
    m = _F_REF_NAME_YEAR.match(window)
    if m and _canon(m.group(1)) in NAME_TYPES:
        name = _F_STOP_NAME.sub("", m.group(2).strip(_NAME_MARKS))
        return "name", f"{_canon(m.group(1))} {name} {m.group(3)}"
    m = _F_REF_NAME.match(window)
    if m and _canon(m.group(1)) in NAME_TYPES:
        name = _F_STOP_NAME.sub("", m.group(2).strip(_NAME_MARKS))
        if len(name) >= 2:
            return "name", f"{_canon(m.group(1))} {name}"
    return None


_NAME_MARKS = " *_`'‘’«»[]"           # marks around a law's name (D14): "Bộ luật **Lao động**"


def _f_mentions(text: str) -> list[tuple[int, int, str, str]]:
    """(start, end, type, document text) of every law named by number, or by name and year, in reading order."""
    out = [(m.start(), m.end(), _canon(m.group(1)), f"{_canon(m.group(1))} {m.group(2)}")
           for m in _F_DOC_MENTION.finditer(text)]
    out += [(m.start(), m.end(), _canon(m.group(1)),
             f"{_canon(m.group(1))} {_F_STOP_NAME.sub('', m.group(2).strip())} {m.group(3)}")
            for m in _F_NAME_MENTION.finditer(text)]
    return sorted(out)


class _Shared:
    """MAX_SHARED: the units, in all, read with a law reference an earlier unit was read with."""

    def __init__(self) -> None:
        self.left = MAX_SHARED

    def take(self, n: int) -> int:
        """Up to ``n`` more units (all of them, or as many as are left)."""
        n = max(0, min(n, self.left))
        self.left -= n
        return n


def _plain(unit: _Unit) -> bool:
    return not any(isinstance(v, _Range) for v in unit)


def _read_group(units: list[_Unit], doc: str, shared: _Shared,
                changed: Callable[[str, int, int], Iterable[str]] | None) -> list[tuple[str, str | None, str | None]]:
    """The citations of the units written with one law reference: every unit when they are at most MAX_RANGE and the
    answer's MAX_SHARED allows; else the first and last units and, between them, the whole articles among them that
    the pack knows changed (as far as MAX_SHARED allows)."""
    if len(units) == 1 and _plain(units[0]):          # one unit, the usual case
        return list(_units_of(units[0]))
    plain = [x for u in units if _plain(u) for x in _units_of(u)]
    if not plain:
        return []
    total = len(set(plain)) + sum(_size(u) for u in units if not _plain(u))
    if total <= MAX_RANGE and total - 1 <= shared.left:
        shared.take(total - 1)
        return [x for u in units for x in _units_of(u)]
    first, last = plain[0], plain[-1]
    out = [first]
    listed: set[int] = set()                                      # the whole articles the units name
    for a, c, p in units:
        if c is None and p is None:
            if isinstance(a, _Range):
                listed.update(range(int(a.lo) + 1, int(a.hi)))
            elif a.isdigit():
                listed.add(int(a))
    listed -= {int(u[0]) for u in (first, last) if u[1] is None and u[2] is None and u[0].isdigit()}
    if changed is not None and listed and shared.left:
        inside = [a for a in changed(doc, min(listed) - 1, max(listed) + 1) if int(a) in listed]
        out += [(a, None, None) for a in inside[:shared.take(len(inside))]]
    if last != first and shared.take(1):
        out.append(last)
    return out


def fused_citations(text: str | None, *, documents: bool = True,
                    changed: Callable[[str, int, int], Iterable[str]] | None = None) -> list[CitedRef]:
    """The fused profiles' reading of free text: every citation :func:`extract_text_citations` reads, and the forms
    listed above this function (the path in either order, "Điều 4A", "điểm a1", lists and ranges, capitals, a
    provision in brackets after its law, "Ð"). ``changed(document, lo, hi)`` gives the whole articles strictly between
    ``lo`` and ``hi`` that the pack knows changed (:func:`changed_articles`), for a list or range longer than
    MAX_RANGE; without it such a list or range is read as its first and last units."""
    if not text:
        return []
    text = " ".join(normalize_answer(text).split())
    mentions = _f_mentions(text)
    by_type: dict[str, list[tuple[int, str]]] = {}
    for begin, _, typ, named in mentions:
        by_type.setdefault(typ, []).append((begin, named))
    ends = {stop: named for _, stop, _, named in mentions}       # where each law's reference ends -> the law
    shared = _Shared()
    refs: list[CitedRef] = []
    seen: set[tuple[str, str | None, str | None, str | None]] = set()
    pos = 0
    while True:
        m = _F_UNIT.search(text, pos)
        if not m:
            break
        read = _group(text, m)
        if read is None:
            pos = m.start() + 1
            continue
        tokens, end = read
        doc = _f_document(text, m.start(), end, by_type, ends)
        if doc:
            for art, clause, point in _read_group(_assemble(tokens), doc, shared, changed):
                ref = CitedRef(document=doc, article=_f_article(art), clause=_f_clause(clause),
                               point=_f_point(point), source="text")
                key = (ref.document, ref.article, ref.clause, ref.point)
                if key not in seen:
                    seen.add(key)
                    refs.append(ref)
        pos = end
    if documents:
        cited_docs = {r.document for r in refs}
        for _, _, _, d in mentions:
            if d not in cited_docs:
                refs.append(CitedRef(document=d, source="text"))
                cited_docs.add(d)
    return refs


def _f_document(text: str, start: int, end: int, by_type: dict[str, list[tuple[int, str]]],
                ends: dict[int, str]) -> str | None:
    """The law the units written from ``start`` to ``end`` cite: the reference right after them (as profile vileon
    reads it, any written form of the type), or the law right before "(" when they stand alone in brackets after it
    ("Nghị định 100/2019/NĐ-CP (Điều 6)"), named the way a law reference after the units would be (a type and a
    number, or a name and a year: never a bare number, nor a type profile vileon does not read)."""
    inside = _bracketed_after_law(text, start, end, ends)     # "Nghị định X (Điều 6) …": X, whatever follows
    if inside is not None:
        return inside
    window = text[end:end + 240]
    stop = _SENTENCE.search(window)                # the sentence ends at "x. " (as profile vileon cuts it)
    ref = _f_law_ref_after(window[:stop.start()] if stop else window)
    if ref is None:
        return None
    kind, doc = ref
    if not kind.startswith("this:"):
        return doc
    prior = by_type.get(kind.split(":", 1)[1], [])
    k = bisect.bisect_left(prior, (start, ""))
    return prior[k - 1][1] if k else None


def _bracketed_after_law(text: str, start: int, end: int, ends: dict[int, str]) -> str | None:
    """The law right before "(" or "[" when the units written from ``start`` to ``end`` stand alone in those brackets
    after it ("Nghị định 100/2019/NĐ-CP (Điều 6)"), else None."""
    close = _F_CLOSE.match(text, end)
    if not close:
        return None
    opener = "(" if close.group().strip() == ")" else "["
    k = start                                  # back over the opener and the blanks around it, never copying the text
    while k > 0 and text[k - 1].isspace():
        k -= 1
    if k == 0 or text[k - 1] != opener:
        return None
    k -= 1
    while k > 0 and text[k - 1].isspace():
        k -= 1
    return ends.get(k)


def changed_articles(index: Any, on: str | None = None) -> Callable[[str, int, int], list[str]]:
    """``changed`` for :func:`fused_citations` over ``index`` (a ValidityIndex): the articles numbered strictly between
    ``lo`` and ``hi`` of the document a long range names that the pack knows changed (any operation, any date: each is
    then judged on the date). A document the index cannot resolve, or an index without the article level, gives
    none. One lookup per document and answer."""
    cache: dict[str, list[int]] = {}
    article_changes = getattr(index, "article_changes", None)

    def changed(document: str, lo: int, hi: int) -> list[str]:
        nums = cache.get(document)
        if nums is None:
            nums = []
            if article_changes is not None:
                try:
                    r = index.resolve(document, on=on)
                    if r.doc_id:
                        nums = sorted({int(c.article_no) for c in article_changes(r.doc_id)
                                       if str(c.article_no).isdigit()})
                except (LookupError, ValueError):
                    nums = []
            cache[document] = nums
        return [str(n) for n in nums if lo < n < hi]

    return changed


def answer_citations(text: str | None, *, fused: bool = False,
                     changed: Callable[[str, int, int], Iterable[str]] | None = None) -> tuple[list[CitedRef], bool]:
    """The citations an answer commits to: its JSON block when valid, else the provisions cited in its text.

    A bare mention of a law ("... đã bị thay thế bởi Luật X") is not a citation, so the fallback takes provision
    citations only. Returns (refs, contract_ok). ``fused``: the fused profiles' reading of the text
    (:func:`fused_citations`), else profile vileon's.
    """
    refs, ok = parse_contract(text, fused=fused)
    if ok:
        return refs, True
    if fused:
        return fused_citations(text, documents=False, changed=changed), False
    return extract_text_citations(text, documents=False), False


_PAIRED_QUOTES = re.compile(r"“([^“”]*)”|«([^«»]*)»")


def quoted_spans(text: str | None, min_chars: int = 40) -> list[str]:
    """Quoted passages of at least ``min_chars`` characters. Curly quotes and guillemets pair by type; straight
    quotes pair in order (1st with 2nd, 3rd with 4th, ...), so the closing quote of a short quotation never opens a
    "quotation" of the prose that follows it."""
    if not text:
        return []
    body = V.nfc(text)
    blocks = _json_blocks(body)
    if blocks:   # each fenced JSON block (fence included) becomes one space, as _JSON_BLOCK.sub(" ", body) did
        cuts = [0, *(x for s, e, _ in blocks for x in (s, e)), len(body)]
        body = " ".join(body[cuts[i]:cuts[i + 1]] for i in range(0, len(cuts), 2))
    spans = [a or b for a, b in _PAIRED_QUOTES.findall(body)]
    rest = _PAIRED_QUOTES.sub(" ", body)
    for line in rest.split("\n"):
        parts = line.split('"')
        spans += parts[1:len(parts) - (len(parts) + 1) % 2:2]  # quoted segments; an unclosed last quote is dropped
    return [s.strip() for s in spans if len(s.strip()) >= min_chars]
