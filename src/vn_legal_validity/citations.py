"""Citations in an answer: the JSON output contract, and a free-text extractor for answers without it.

Ported from the reference evaluation (the reference evaluation's ``citations.py``) with only the import path changed, so the guard reads an
answer the way the benchmark scored it. Parsing only; resolving a reference is ``ValidityIndex.resolve``.

The free-text extractor follows the reading rules of ViLeOn's gold resolver (``eval_retrieval.explicit_mention``):
a law reference right after "Điều N" (by number, or by type + name [+ year]), plus three cases common in answers:
a clause/point path before the article ("điểm a khoản 2 Điều 7"), a list of articles sharing one law reference
("Điều 7, Điều 8 và Điều 9 Nghị định ..."), and the anaphora "... của Luật này", which refers to the nearest
preceding law reference of that type.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass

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


def parse_contract(text: str | None) -> tuple[list[CitedRef], bool]:
    """Citations from the answer's fenced JSON block (the last one that has a "citations" list).

    Returns (refs, ok): ok is False when there is no valid block. Items without a usable document are dropped.
    """
    if not text:
        return [], False
    candidates: list[str | dict] = list(_JSON_BLOCK.findall(text))
    if not candidates:  # an unfenced object, possibly followed by more prose: decode just the object
        dec = json.JSONDecoder()
        for m in _CONTRACT_START.finditer(text):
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
            refs.append(CitedRef(document=V.nfc(doc), article=_clean_article(c.get("article", c.get("dieu"))),
                                 clause=_clean_clause(c.get("clause", c.get("khoan"))),
                                 point=_clean_point(c.get("point", c.get("diem"))), source="contract"))
        return _dedupe(refs), True
    return [], False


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


def answer_citations(text: str | None) -> tuple[list[CitedRef], bool]:
    """The citations an answer commits to: its JSON block when valid, else the provisions cited in its text.

    A bare mention of a law ("... đã bị thay thế bởi Luật X") is not a citation, so the fallback takes provision
    citations only. Returns (refs, contract_ok).
    """
    refs, ok = parse_contract(text)
    if ok:
        return refs, True
    return extract_text_citations(text, documents=False), False


_PAIRED_QUOTES = re.compile(r"“([^“”]*)”|«([^«»]*)»")


def quoted_spans(text: str | None, min_chars: int = 40) -> list[str]:
    """Quoted passages of at least ``min_chars`` characters. Curly quotes and guillemets pair by type; straight
    quotes pair in order (1st with 2nd, 3rd with 4th, ...), so the closing quote of a short quotation never opens a
    "quotation" of the prose that follows it."""
    if not text:
        return []
    body = _JSON_BLOCK.sub(" ", V.nfc(text))
    spans = [a or b for a, b in _PAIRED_QUOTES.findall(body)]
    rest = _PAIRED_QUOTES.sub(" ", body)
    for line in rest.split("\n"):
        parts = line.split('"')
        spans += parts[1:len(parts) - (len(parts) + 1) % 2:2]  # quoted segments; an unclosed last quote is dropped
    return [s.strip() for s in spans if len(s.strip()) >= min_chars]
