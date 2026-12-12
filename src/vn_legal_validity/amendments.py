"""Article-level changes in an amending text: which units of which documents it amends, adds, repeals or rewords.

A rules-only reader (no LLM, no I/O, deterministic) of the drafting formulas of Vietnamese amending texts, for
``pack build --texts``. It reads:

- amending articles ("Điều 52. Sửa đổi, bổ sung một số điều của Nghị định số …"): the heading names the target,
  else the chapter heading does ("Chương I. Sửa đổi, bổ sung một số điều của Nghị định số …"), else the
  document's title ("Nghị định sửa đổi, bổ sung một số điều của Nghị định số …");
- their numbered instructions ("1. Sửa đổi, bổ sung khoản 2 Điều 5 như sau:"), lettered sub-instructions, passive
  forms ("Điểm a khoản 2 Điều 5 được sửa đổi như sau:") and unit lists under a repeal ("Bãi bỏ các điều sau: a)
  Điều 5; …"); an instruction that names its own document ("… Điều 5 của Nghị định số …", "Bãi bỏ một số điều
  của Thông tư số …:") overrides the heading's target, for its sub-instructions too;
- repeals in the other articles that name their document ("Bãi bỏ Điều 7 của Nghị định số …", "Điều 7 Nghị định
  số … hết hiệu lực");
- per-instruction effective dates in the effect articles ("Quy định tại khoản 3 Điều 52 của Nghị định này có hiệu
  lực từ ngày …").

The new text after "như sau:" is skipped, quoted or not, with or without its closing quote. The result holds
numbers, operation codes, dates and reason codes, never text.

Labelling conventions (shared with the gold set): one change per affected unit (article, clause?, point?); a
parent that only introduces sub-instructions yields nothing itself; lists and ranges are expanded and distributed
over a trailing article ("khoản 1; điểm c khoản 2 Điều 12"); an added unit carries its own number ("Bổ sung khoản
2a vào sau khoản 2 Điều 1" -> (1, 2a, added)); adding a sentence or paragraph to a unit amends it; "Bãi bỏ"/"hết
hiệu lực" repeal; replacing, adding or dropping words ("cụm từ", "từ") and renaming a unit are ``wording``;
chapters, sections, annexes, forms and wording "trong toàn bộ" a document yield reason codes; "của Luật này" is the
acting text itself and never a change; an instruction's own date is kept only when the text gives one.

Precision first, in the same spirit: a unit of a regulation issued with a document is that document's change flagged
``attached``; a part of a unit (a section, a numbered point, "một phần Điều 5", "… đối với các quy định về …", an
exception "trừ …") is ``amended``, never repealed whole, and the units an exception spares are no change; renumbering
("Chuyển khoản 11 thành khoản 10") is reported (``renumbered``) and no repeal stands where numbers move; the units a
cited document's title describes ("… về việc hướng dẫn chi tiết Điều 4 Nghị định số …") are no change; and an
amending line read as nothing is reported (``unrecognized``), so its pair is never "parsed" on silence.
"""

from __future__ import annotations

import bisect
import functools
import re
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from vn_legal_validity.types import ARTICLE_OPS
from vn_legal_validity.vendor import vnlegal_text as V

METHOD = "amend-parse-v3"   # v3: a change covers only what was read (D12, ``narrowed``), the text's own effect
#                             date (``effective_from``, D11), cited titles and exceptions; v2: own dates, the
#                             recall guard, regulations issued with a document as ``attached``
OPS = ARTICLE_OPS           # ("amended", "added", "repealed", "wording"): one list for the parser, pack and index
# One code per instruction that yields no change (contract §4; ``self_reference`` added here). ``unrecognized``: a line
# of an amending article with an amending verb and a unit that the reader turned into nothing (an instruction in a form
# it does not know, or one hidden in the new text of the instruction before it); ``renumbered``: units moved to another
# number or merged ("Chuyển khoản 2 Điều 5 thành khoản 1", "Điều 9 nay là Điều 10"), which the change model does not
# express.
REASONS = ("no_target_doc", "no_unit", "annex", "chapter", "section", "whole_document", "unknown_verb",
           "ambiguous", "self_reference", "unrecognized", "renumbered")


@dataclass(frozen=True)
class TargetRef:
    """A document the text changes, as written: its number (``norm_docnum`` form), issue date, type and name."""

    number: str | None
    issue_date: str | None
    doc_type: str | None
    title: str | None


@dataclass(frozen=True)
class ParsedChange:
    """One changed unit: article ("6", "4a"), clause ("2", "2a"), point ("a", "đ", "a1"), operation (``OPS``).

    ``attached``: the unit belongs to a regulation issued with the target ("Điều 2 Quy chế … ban hành kèm theo Quyết
    định số …"), numbered as that regulation; the target's own articles may share its low numbers (an issuing decision
    has Điều 1-3, rarely up to 5), so a reader decides per number what the change may say about them.

    ``narrowed``: an ``amended`` change that is a repeal of part of the unit only (D12): the repeal's object held more
    than units read in full (words or quoted text placed at the unit, a scope "đối với …", an exception "trừ …", a
    lower unit in a notation the reader does not read), so the repeal is recorded on the smallest unit read in full as
    ``amended``. It carries no new text of the unit: a whole repeal of the unit by the same act is not undone by it."""

    article_no: str
    clause: str | None
    point: str | None
    op: str
    acting_article_no: str | None
    effective_date: str | None
    attached: bool = False
    narrowed: bool = False


@dataclass(frozen=True)
class TargetParse:
    """The changes to one target, in text order; ``items_seen`` instructions, ``unparsed`` reasons for the rest."""

    target: TargetRef
    changes: tuple[ParsedChange, ...]
    items_seen: int
    unparsed: tuple[str, ...]


@dataclass(frozen=True)
class ParseResult:
    """The changes by target; ``effective_from``: the acting text's own whole-document effect date ("Nghị định này có
    hiệu lực thi hành từ ngày …", ISO ``YYYY-MM-DD``), the main date and not an exception's, None when the text gives
    no single such date (a relative date, "từ ngày ký", or two different dates)."""

    targets: tuple[TargetParse, ...]
    method: str = METHOD
    effective_from: str | None = None


# --- text: normalization and hard wraps -----------------------------------------------------------------------
_LOWER = "a-zđàáảãạăằắẳẵặâầấẩẫậèéẻẽẹêềếểễệìíỉĩịòóỏõọôồốổỗộơờớởỡợùúủũụưừứửữựỳýỷỹỵ"
_UPPER = "A-ZĐÀÁẢÃẠĂẰẮẲẴẶÂẦẤẨẪẬÈÉẺẼẸÊỀẾỂỄỆÌÍỈĨỊÒÓỎÕỌÔỒỐỔỖỘƠỜỚỞỠỢÙÚỦŨỤƯỪỨỬỮỰỲÝỶỸỴ"
# Invisible format characters (Unicode category Cf: soft hyphen, zero-width and bidirectional marks, word joiners, the
# byte-order mark …, and the combining grapheme joiner): removed before NFC, since one inside a decomposed letter
# ("khoa" + U+200B + U+0309 + "n") would keep the letter from composing and its word from being read (FZ-6).
_INVISIBLE = re.compile("[\u00ad\u034f\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u206f\ufeff"
                        "\ufff9-\ufffb]")
# Every Unicode space (category Zs: the no-break, figure, thin, hair … spaces) and tabs: one space, so the hard-wrap and
# split-syllable repairs read "Kho ả n 2" the same whatever space the text used (FZ-6).
_SPACES = re.compile(r"[ \t\v\f\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000]+")
_ITEM_START = re.compile(r"^\d{1,3}[a-zđ]?\s*[.)/](?:\s|$)|^\d{1,2}-\s+(?=[" + _UPPER + r"])")
_POINT_START = re.compile(r"^[a-zđ]\d?\s*[)/](?:\s|$)")
_HEADING = re.compile(r"^(?:Điều|ĐIỀU)\s+(\d{1,3}[a-zđ]?)\s*(?:[.:\-–]+\s*|$)(.*)$")
_CHAPTER = re.compile(r"^(?:Chương|CHƯƠNG|Mục|MỤC|Phần|PHẦN)\s+(?:[IVXLC]+|\d+|thứ|THỨ)(?!\w)")
_CHAPTER_TITLE = re.compile(r"^(?:Chương|CHƯƠNG|Mục|MỤC|Phần|PHẦN)\s+(?:[IVXLC]+|\d+|(?i:thứ)\s+\w+)[a-z]?\s*[.:\-–]?\s*(.*)$")
_STRUCT_START = re.compile(r"^(?:Chương|CHƯƠNG|Mục|MỤC|Phần|PHẦN|Phụ lục|PHỤ LỤC|Nơi nhận|NƠI NHẬN|Căn cứ|"
                           r"Theo đề nghị|Xét)\b|^[-–+•*]\s")
_LONE_MARKER = re.compile(r"^[“\"]?\s*(?:\d{1,3}[a-zđ]?\s*[.)/]|[a-zđ]\d?\s*[)/]|(?:Điều|ĐIỀU)\s+\d{1,3}[a-zđ]?\s*"
                          r"[.:\-–]*|[-–+•])$")
_BARE_ARTICLE = re.compile(r"^(?:Điều|ĐIỀU)\s+\d{1,3}[a-zđ]?$")
# A line ending with a unit word goes on with the unit's number ("Điều\\n4. Tên", "khoản\\n2;", "Chương\\nII", "điểm\\na
# khoản 2"); one ending with a connector goes on unless a numbered item or point follows ("cụm từ\\na) Bãi bỏ …", "Luật
# Đê điều\\n1. Sửa đổi …" are two lines).
_PUNCT_END = re.compile(r"[,(/–-]$")
_UNIT_WORD_END = re.compile(r"(?<!\w)(?:Điều|ĐIỀU|[Kk]hoản|KHOẢN|[Cc]hương|CHƯƠNG|[Mm]ục|MỤC|[Pp]hụ\s+lục|PHỤ\s+LỤC)$")
_UNIT_NUMBER_START = re.compile(r"^(?:\d|[IVXLC]+(?![^\W\d_]))")
_POINT_WORD_END = re.compile(r"(?<!\w)[Đđ]iểm$")
_POINT_LETTER_START = re.compile(r"^[a-zđ]\d?(?:[\s,;.]|$)")
_CONNECTOR_END = re.compile(r"(?<!\w)(?:[Ss]ố|ngày|tháng|năm|các|và|của|tại|theo|hoặc|cụm\s+từ|bằng|thành|điều|khoản|điểm)$")
# A phrase being quoted when the line ends ("bằng cụm từ “Mục I") goes on, whatever starts the next line ("Phần VII …”").
_OPEN_PHRASE = re.compile(r"(?<!\w)(?:[Cc]ụm\s+từ|[Tt]ừ|[Cc]hữ)\s*[“\"«][^”\"»“]{0,80}$")
_TERMINATED = re.compile(r"(?:[.:;!?…]|như\s+sau|sau\s+đây)\s*[”\"’)\]]*\s*$")
_NOI_NHAN = re.compile(r"^(?:Nơi nhận|NƠI NHẬN)\b")
# An article heading with its title ("Điều 1. Sửa đổi …"), which starts a paragraph even after a comma.
_TITLED_HEADING = re.compile(r"^(?:Điều|ĐIỀU)\s+\d{1,3}[a-zđ]?\s*[.:]\s+[" + _UPPER + r"]")
# A clause or point at the end of a line and an article reference (not a heading) starting the next: one unit.
_LOWER_UNIT_END = re.compile(r"(?<!\w)(?:[Kk]hoản|KHOẢN|[Đđ]iểm|ĐIỂM)\s+(?:\d{1,3}[a-zđ]?|[a-zđ]\d?)\s*$")
_ARTICLE_REF_START = re.compile(r"^(?:Điều|ĐIỀU)\s+\d{1,3}[a-zđ]?(?!\s*[.:\-–]|[\w/])")
# A unit path wrapped inside: a lower unit then a comma, and an article of a numbered document on the next line ("…
# Điểm b, Khoản 3,\nĐiều 12. Quyết định số …"); a point, and its clause of an article ("điểm a\nKhoản 1 Điều 7"); an
# amending verb, and its object ("… và sửa đổi\nĐiều 6 của …"). Not a heading's unit words and the item 1 of its list
# ("Bãi bỏ các điều, khoản\n1. Bãi bỏ …").
_LOWER_UNIT_COMMA = re.compile(r"(?<!\w)(?:[Kk]hoản|KHOẢN|[Đđ]iểm|ĐIỂM)\s+(?:\d{1,3}[a-zđ]?|[a-zđ]\d?)\s*,$")
_ARTICLE_OF_DOC = re.compile(r"^(?:Điều|ĐIỀU)\s+\d{1,3}[a-zđ]?\s*\.\s+(?i:nghị\s+định|thông\s+tư(?:\s+liên\s+tịch)?|quyết\s+định|"
                             r"nghị\s+quyết(?:\s+liên\s+tịch)?|chỉ\s+thị|luật|pháp\s+lệnh)\s+(?i:số)(?!\w)")
_POINT_END = re.compile(r"(?<!\w)(?:[Đđ]iểm|ĐIỂM)\s+[a-zđ]\d?(?:\s*(?:,|và)\s*[a-zđ]\d?)*\s*$")    # (… "các điểm a, b, e")
_CLAUSE_OF_ARTICLE = re.compile(r"^(?:[Kk]hoản|KHOẢN)\s+\d{1,3}[a-zđ]?\s*,?\s+(?:(?i:của)\s+)?(?:Điều|ĐIỀU|điều)\s+\d")
_VERB_END = re.compile(r"(?<!\w)(?i:sửa\s+đổi|bổ\s+sung|bãi\s+bỏ|hủy\s+bỏ|huỷ\s+bỏ|thay\s+thế)$")
_UNIT_REF_LINE = re.compile(r"^(?:Điều|ĐIỀU|[Kk]hoản|KHOẢN|[Đđ]iểm|ĐIỂM)\s+(?:\d{1,3}[a-zđ]?|[a-zđ])(?!\s*[.:\-–)]|\w)")


_UNIT_WORD_LIST_END = re.compile(r"(?<!\w)(?:(?i:các|một\s+số)\s+(?i:điều|khoản|điểm)(?:\s*,\s*(?i:điều|khoản|điểm))*|"
                                 r"(?i:điều|khoản|điểm)(?:\s*,\s*(?i:điều|khoản|điểm))+)$")


def _item_instruction(line: str) -> bool:
    item = _ITEM_START.match(line)
    return item is not None and bool(_LEAD_VERB.match(_mask_quotes(line[item.end():]).lstrip()))


# A unit at the end of a line and a numbered document starting the next ("…, Điều 12\nThông tư số 9/2031/…"): one ref.
_UNIT_END = re.compile(r"(?<!\w)(?:Điều|ĐIỀU|[Kk]hoản|KHOẢN|[Đđ]iểm|ĐIỂM)\s+(?:\d{1,3}[a-zđ]?|[a-zđ]\d?)\s*$")
_DIGIT_LOOKALIKE = re.compile(r"(?<=\d)[IlO](?=\d)")
# An issuer code split by spaces in the extracted text ("14/2031/Q Đ -UBND", "34/2031/ Q Đ- U BND", "15/2031/N Q -HĐND"):
# one code again, so that the number is read whole, not cut at "Q" (FZ-9).
_SPLIT_CODE = re.compile(r"(?<=\d/) ?([A-ZĐ]) ([A-ZĐ]) ?([-–]) ?(?:([A-ZĐ]) (?=[A-ZĐ]{2,}))?")
# Misspelt verbs seen in the texts ("Sủa đổi", "bổ xung"), read as written correctly; the first letter's case is kept.
_VERB_TYPOS = re.compile(r"(?<!\w)(?:([Ss])(?:ủa|ữa)(\s+)(đổi)|([Bb])(?:ổ|ỏ)(\s+)(?:xung|sung)(?<!ổ\ssung))(?!\w)")
# A syllable cut in two by PDF extraction: a short fragment, then one that starts with a marked vowel ("S ửa").
_MARKED_VOWELS = ("ạảãàáâầấẩẫậăằắẳẵặẹẻẽèéêềếểễệịỉĩìíọỏõòóôồốổỗộơờớởỡợụủũùúưừứửữựỵỷỹỳý"
                  "ẠẢÃÀÁÂẦẤẨẪẬĂẰẮẲẴẶẸẺẼÈÉÊỀẾỂỄỆỊỈĨÌÍỌỎÕÒÓÔỒỐỔỖỘƠỜỚỞỠỢỤỦŨÙÚƯỪỨỬỮỰỴỶỸỲÝ")
_SPLIT_SYLLABLE = re.compile(r"(?<!\w)[A-ZĐa-zđ]{1,3} [" + _MARKED_VOWELS + "]")


def _normalize(text: str) -> str:
    """No invisible characters (removed first, see ``_INVISIBLE``), then NFC; the Latin "Ð"/"ð" (U+00D0/U+00F0) read
    as "Đ"/"đ"; "\\n" line ends (the Unicode line and paragraph separators too)."""
    text = _INVISIBLE.sub("", text).replace("\r\n", "\n").replace("\r", "\n").replace("\u2028", "\n").replace(
        "\u2029", "\n")
    text = V.nfc(text).replace("\u00d0", "Đ").replace("\u00f0", "đ")
    text = _DIGIT_LOOKALIKE.sub(lambda m: "0" if m.group(0) == "O" else "1", text)  # "151/20I7" -> "151/2017"
    return _VERB_TYPOS.sub(lambda m: f"{m.group(1)}ửa{m.group(2)}đổi" if m.group(1) else f"{m.group(4)}ổ{m.group(5)}sung",
                           text)


def _is_caps(s: str) -> bool:
    letters = [c for c in s if c.isalpha()]
    return len(letters) >= 2 and sum(c.isupper() for c in letters) / len(letters) > 0.85


def _continues(head: str, tail: str, length: int, last: str, line: str) -> bool:
    """Whether ``line`` continues the paragraph so far (its first 240 characters ``head``, its last 120 ``tail``, its
    ``length``; its last physical line ``last``): a hard wrap rather than a new paragraph. Only the ends of the
    paragraph are read, so long paragraphs stay linear."""
    end = tail[-60:]
    if end.endswith(",") and _TITLED_HEADING.match(line) and not (
            _LOWER_UNIT_COMMA.search(end) and _ARTICLE_OF_DOC.match(line)):
        return False                # "… ban hành Thông tư …,\nĐiều 1. Sửa đổi, bổ sung …": a heading after a comma
    if length <= 40 and _LONE_MARKER.match(head) or _PUNCT_END.search(end):
        return True                 # ("… Điểm b, Khoản 3,\nĐiều 12. Quyết định số …": one unit path, FZ-3)
    if (_UNIT_WORD_END.search(end) and _UNIT_NUMBER_START.match(line) and not (
            _UNIT_WORD_LIST_END.search(end) and _item_instruction(line))
            or _POINT_WORD_END.search(end) and _POINT_LETTER_START.match(line)):
        return True                 # (not "… Bãi bỏ các điều, khoản\n1. Bãi bỏ khoản 4 Điều 7": the item 1, AS-7)
    if _POINT_END.search(end) and _CLAUSE_OF_ARTICLE.match(line):
        return True                 # "Bãi bỏ điểm a\nKhoản 1 Điều 7 …": one unit path (FZ-3)
    if _ITEM_START.match(line) or _POINT_START.match(line):
        return False
    if _CONNECTOR_END.search(end):
        return True
    heading = _HEADING.match(line[:80])
    if _OPEN_PHRASE.search(tail[-120:]) and not _TERMINATED.search(end) and not (heading and heading.group(2)):
        return True
    if _STRUCT_START.match(line):
        return False
    if heading:  # "Điều 5. Tên" starts an article; a bare "Điều 5." ends a wrapped sentence unless one just ended
        return not heading.group(2) and not _TERMINATED.search(end)
    first = line[0]
    if first.islower() or first.isdigit() or first in ",;:.)]}%”’":
        return True
    if _LOWER_UNIT_END.search(end) and _ARTICLE_REF_START.match(line) or _UNIT_END.search(end) and _DOC_START.match(
            line):
        return True                 # "…, Khoản 2\nĐiều 34 , …", "…, Điều 12\nThông tư số …": a list wrapped in a heading
    if length <= 240 and _UNITS_ONLY_ITEM.match(head) and _UNIT_LIST_START.match(line):
        return True                 # "d) Khoản 1 Điều 3; Điều 4;\nĐiều 13; Điều 21 Thông tư số …": one item, wrapped
    if not _TERMINATED.search(end) and _NAME_THEN_ISSUED.match(line) and _DOC_NUM_RE.search(line, 0, 300):
        return True                 # "… của Sở Mẫu tỉnh Bình\nPhước ban hành kèm theo Quyết định số …": a name cut by the
                                    # wrap, in a heading too (AO-1)
    if _VERB_END.search(end) and _UNIT_REF_LINE.match(line):
        return True                 # "Bãi bỏ Điều 5 và sửa đổi\nĐiều 6 của …": the verb's object goes on (FZ-3)
    if _HEADING.match(head[:80]):
        return False
    if _is_caps(last) and _is_caps(line):
        return True
    return not _TERMINATED.search(end) and not _is_caps(last)


# A list item made of units only, ended by ";" ("d) Khoản 1 Điều 3; Điều 4; Điều 12;"), and a next line that goes on
# with units ("Điều 13; Điều 21; Điều 22 Thông tư số …"): the item was wrapped before the document that owns them all.
_UNIT_REF = (r"(?:(?:[Đđ]iểm|ĐIỂM)\s+[a-zđ]\d?(?:\s*,\s*[a-zđ]\d?)*\s+)?(?:(?:[Kk]hoản|KHOẢN)\s+\d{1,3}[a-zđ]?"
             r"(?:\s*,\s*\d{1,3}[a-zđ]?)*\s+)?(?:Điều|ĐIỀU|điều)\s+\d{1,3}[a-zđ]?")
_UNITS_ONLY_ITEM = re.compile(r"^(?:[a-zđ]\d?\s*\)|\d{1,3}\s*[.)])?\s*" + _UNIT_REF + r"(?:\s*[;,]\s*(?:(?:và|hoặc)\s+)?"
                              + _UNIT_REF + r")*\s*;$")
_UNIT_LIST_START = re.compile(r"^" + _UNIT_REF + r"\s*[;,]")


# An article's letter written after a dot or in upper case ("Điều 11.a", "Điều 4A"), or after a space where the text
# adds that article ("Bổ sung Điều 1 a vào sau Điều 1", "“Điều 1 a. Tên", "Điều 9 a được bổ sung"): the article "11a",
# "4a", "1a". A letter followed by ")" is a list marker ("Điều 5.a)"), and a spaced letter elsewhere may be a split
# syllable or a marker ("khoản 3 Điều 1 a. Hộ …"), so it is left alone.
_SUFFIX_DOT = re.compile(r"(?<!\w)((?:Điều|ĐIỀU|điều)\s+\d{1,3})\.([a-zđ])(?![\w)/])")
_SUFFIX_UPPER = re.compile(r"(?<!\w)((?:Điều|ĐIỀU|điều)\s+\d{1,3})([A-ZĐ])(?![\w/])")
_SUFFIX_SPACE = re.compile(r"(?<!\w)((?:(?:[Bb]ổ\s+sung|BỔ\s+SUNG)\s+(?:(?i:thêm)\s+)?|[“\"«]\s*)(?:Điều|ĐIỀU|điều)\s+\d{1,3}) "
                           r"([a-zđ])(?=[\s.:,;]|$)"
                           r"|(?<!\w)((?:Điều|ĐIỀU|điều)\s+(\d{1,3})) ([a-zđ])(?=\s+(?:(?i:vào)\s+)?(?i:sau|trước)\s+"
                           r"(?:Điều|ĐIỀU|điều)\s+\4(?!\d)|\s+(?:(?i:được)\s+)?(?i:bổ\s+sung)(?!\w))")


_SUFFIX_ANY = re.compile(r"(?:Điều|ĐIỀU|điều)\s+\d{1,3}(?:\.[a-zđ]|[A-ZĐ]| [a-zđ])")
# ... and a clause's letter after a space where the text adds that clause ("Bổ sung khoản 1 a Điều 6"): "1a".
_SUFFIX_CLAUSE = re.compile(r"(?<!\w)((?:[Bb]ổ\s+sung|BỔ\s+SUNG)\s+(?:(?i:thêm)\s+)?(?:[Kk]hoản|KHOẢN)\s+\d{1,3}) "
                            r"([a-zđ])(?=[\s.:,;]|$)")
# A verb cut by PDF extraction after a marked vowel ("sửa đổ i, bổ sung khoản 4"), read whole (FZ-13).
_SPLIT_VERB = re.compile(r"(?<!\w)([Ss]ửa|SỬA)(\s+)(đổ|ĐỔ) ([iI])(?!\w)")


def _suffixes(line: str) -> str:
    if "đổ " in line or "ĐỔ " in line:
        line = _SPLIT_VERB.sub(r"\1\2\3\4", line)
    if "khoản" in line or "Khoản" in line or "KHOẢN" in line:
        line = _SUFFIX_CLAUSE.sub(r"\1\2", line)
    if not _SUFFIX_ANY.search(line):
        return line
    line = _SUFFIX_DOT.sub(r"\1\2", line)
    line = _SUFFIX_UPPER.sub(lambda m: m.group(1) + m.group(2).lower(), line)
    return _SUFFIX_SPACE.sub(lambda m: (m.group(1) + m.group(2)) if m.group(1) else (m.group(3) + m.group(5)), line)


def logical_lines(text: str) -> list[str]:
    """The text as paragraphs: NFC, hard wraps re-joined ("Điều\\n 6", "136. Sửa\\nđổi"), markers alone on a line
    ("141.", "a)", "Điều 2.") joined to what follows them, syllables split by PDF extraction re-joined ("S ửa đổi").
    A paragraph's pieces are joined once, so a paragraph of many wrapped lines costs linear time."""
    out: list[str] = []
    parts: list[str] = []           # the current paragraph's pieces
    head = tail = last = ""
    length = 0
    for raw in _normalize(text).split("\n"):
        line = _SPACES.sub(" ", raw).strip()
        if not line:
            continue
        if "/" in line:
            line = _SPLIT_CODE.sub(lambda m: m.group(1) + m.group(2) + "-" + (m.group(4) or ""), line)
        if parts and _continues(head, tail, length, last, line):
            sep = ". " if length <= 40 and _BARE_ARTICLE.match(head) else " "
            parts += (sep, line)
            length += len(sep) + len(line)
            if len(head) < 240:
                head = (head + sep + line)[:240]
            tail = (tail + sep + line)[-120:]
        else:
            if parts:
                out.append("".join(parts))
            parts, head, tail, length = [line], line[:240], line[-120:], len(line)
        last = line
    if parts:
        out.append("".join(parts))
    return [_suffixes(V.repair_split_syllables(ln)[0] if _SPLIT_SYLLABLE.search(ln) else ln) for ln in out]


# --- quotes and parentheses -----------------------------------------------------------------------------------
_OPENING = "“«"
_CLOSING = "”»"


def _quote_depth(text: str, depth: int = 0) -> int:
    """Quote nesting after ``text``: curly quotes and guillemets nest, a straight quote opens at depth 0 and
    closes otherwise."""
    for ch in text:
        if ch in _OPENING:
            depth += 1
        elif ch in _CLOSING:
            depth = max(0, depth - 1)
        elif ch == '"':
            depth = depth - 1 if depth else 1
    return depth


def _mask_quotes(text: str) -> str:
    """Quoted passages blanked, same length: the outer opening quote becomes "⟨", the closing one "⟩", the
    inside spaces. An unclosed quote blanks the rest."""
    out = []
    depth = 0
    for ch in text:
        if ch in _OPENING or (ch == '"' and depth == 0):
            out.append("⟨" if depth == 0 else " ")
            depth += 1
        elif depth and (ch in _CLOSING or ch == '"'):
            depth -= 1
            out.append("⟩" if depth == 0 else " ")
        else:
            out.append(" " if depth else ch)
    return "".join(out)


def _mask_parens(text: str) -> str:
    """Closed parentheses blanked with their content (history notes, explanations), same length."""
    chars = list(text)
    stack: list[int] = []
    for i, ch in enumerate(text):
        if ch == "(":
            stack.append(i)
        elif ch == ")" and stack:
            start = stack.pop()
            if not stack:
                chars[start:i + 1] = " " * (i + 1 - start)
    return "".join(chars)


# --- document references --------------------------------------------------------------------------------------
_TYPE_ALT = (r"hiến\s+pháp|bộ\s+luật|(?<![Pp][Hh][Áá][Pp]\s)luật|pháp\s+lệnh|nghị\s+quyết\s+liên\s+tịch|"
             r"nghị\s+quyết|nghị\s+định|thông\s+tư\s+liên\s+tịch|thông\s+tư|quyết\s+định|chỉ\s+thị|lệnh")
_CANON_TYPES = {"hiến pháp": "Hiến pháp", "bộ luật": "Bộ luật", "luật": "Luật", "pháp lệnh": "Pháp lệnh",
                "nghị quyết liên tịch": "Nghị quyết liên tịch", "nghị quyết": "Nghị quyết", "nghị định": "Nghị định",
                "thông tư liên tịch": "Thông tư liên tịch", "thông tư": "Thông tư", "quyết định": "Quyết định",
                "chỉ thị": "Chỉ thị", "lệnh": "Lệnh"}
NAME_TYPES = ("Hiến pháp", "Bộ luật", "Luật", "Pháp lệnh")
_CODE = r"(?:TTg|[A-ZĐ][A-ZĐ0-9]*)(?![" + _LOWER + r"])"
# A code written in lower case after the year ("29/2031/tt-bma", "86/2031/nđ-cp"): read, as upper case (_norm_number,
# FZ-9); it needs a hyphen (or a legislature's "qh14"), so that a word after the year ("… số 15/2031/ ngày …") is none.
_LOWER_CODE = r"(?:[a-zđ]{1,6}\d{0,2}(?:\s?[-–]\s?[a-zđ][a-zđ0-9]{0,9})+|qh\d{1,2})(?![\w-])"
# (a hyphen or a space written for the slash after the year, "21/2031-TT-BTC", "30/2031 QĐ-UBND": the same number)
_NUM = (r"\d{1,5}[a-zA-Z]{0,2}\s?/\s?(?:19|20)\d{2}(?:\s?/\s?|\s?[-–]\s?(?=[A-ZĐ])|\s(?=[A-ZĐ]{2}))(?:" + _CODE
        + r"(?:\s?[-–/]\s?" + _CODE + r")*|" + _LOWER_CODE + r")"
        r"|\d{1,5}[A-ZĐ]{0,4}\s?/\s?" + _CODE + r"(?:\s?[-–/]\s?" + _CODE + r")*"
        r"|\d{1,5}\s?[-–]\s?" + _CODE + r"(?:\s?/\s?" + _CODE + r")*")
_TYPE_WORD = r"(?i:" + _TYPE_ALT + r")(?!\w)"
# A name before a number: anything short of digits, sentence punctuation and another document type.
_NUM_NAME = (r"(?!(?i:số|ngày|năm|này|sửa\s+đổi|bổ\s+sung)(?!\w))(?:(?!\s" + _TYPE_WORD + r")[^\d\n.;:()⟨⟩“”\"]){1,90}?")
# A name without a number (laws, codes, ordinances): ends at punctuation or at a word that can't be in a name.
_NAME_STOP = (r"(?i:và|hoặc|số(?=\s*(?:\d|hiệu|:))|ngày(?=\s*\d)|năm(?=\s*\d)|đã|được|theo|tại|quy\s+định|như\s+sau|này|"
              r"kèm|về|ban\s+hành|sửa\s+đổi|"
              r"bổ\s+sung|hiện\s+hành|có\s+liên\s+quan|chuyên\s+ngành|khác|mới|thì|có|để|đối\s+với|trong|nêu|"
              + _TYPE_ALT + r")(?!\w)")
_NAME_CHAR = r"(?:(?!\s" + _NAME_STOP + r")(?:[^\d\n,.;:()⟨⟩“”\"]|,(?=\s[" + _LOWER + r"])))"
_DATE_TAIL = (r"(?:\s*+,?\s*+(?i:ban\s+hành\s+)?(?i:ngày)\s*(?P<d>\d{1,2})\s*(?:(?i:tháng)\s*(?P<m>\d{1,2})\s*"
              r"(?i:năm)\s*(?P<y>\d{4})|[/.\-]\s*(?P<m2>\d{1,2})\s*[/.\-]\s*(?P<y2>\d{4})))?")
# Whitespace is matched possessively (it can never be part of a name's start, a comma, "số" or a number): a long run
# of masked text after a type word ("Nghị định (…)" with its parentheses blanked) stays linear instead of backtracking
# through every split of the run.
_DOC_NUM_RE = re.compile(r"(?<!\w)(?P<type>(?i:" + _TYPE_ALT + r"))(?!\w)"
                         r"(?:\s++(?P<name>" + _NUM_NAME + r"))?"
                         r"\s*+,?\s*+(?:(?i:số)\s*+(?:(?i:hiệu)\s*+)?:?\s*+)?(?P<num>" + _NUM + r")(?![\w/])"
                         + _DATE_TAIL)
_DOC_NAME_RE = re.compile(r"(?<!\w)(?<![Pp][Hh][Áá][Pp]\s)(?P<type>Hiến pháp|HIẾN PHÁP|Bộ luật|BỘ LUẬT|Luật|LUẬT|Pháp lệnh|"
                          r"PHÁP LỆNH)\s+(?P<name>(?!" + _NAME_STOP + r")[^\d\n,.;:()⟨⟩“”\"\s]" + _NAME_CHAR + r"{0,79}?)"
                          r"(?:\s+(?:(?i:năm)\s+)?(?P<year>(?:19|20)\d{2}))?"
                          r"(?=\s*(?:,(?!\s[" + _LOWER + r"])|[.;:()⟨⟩“”\"]|$)|\s" + _NAME_STOP + r")")
# A numbered document at the start of a line ("Thông tư số 9/2031/TT-BXX …"), for re-joining a wrapped unit reference.
_DOC_START = re.compile(r"^(?i:" + _TYPE_ALT + r")\s+(?:(?i:số)\s*:?\s*)?\d")
# A short form an older text defines for itself ("… Nghị định số 54/CP …, dưới đây gọi tắt là Nghị định 54").
_DOC_SHORT_RE = re.compile(r"(?<!\w)(?P<type>(?i:nghị\s+định|thông\s+tư|quyết\s+định|nghị\s+quyết|pháp\s+lệnh))\s+(?P<n>\d{1,4})"
                           r"(?![\w/\-]|\.\d|\s*(?i:năm|ngày|tháng))")
_SHORT_TITLE = re.compile(r"^(?P<type>Nghị định|Thông tư|Quyết định|Nghị quyết|Pháp lệnh) (?P<n>\d{1,4})$")
_PLACE_WORD = re.compile(r"(?<!\w)(?i:tại|vào)(?!\w)")
# A document named with "số" and a number-like token (digits, then "/" or "-"); _owner_refs keeps it when _DOC_NUM_RE can't
# read it.
_UNREAD_DOC = re.compile(r"(?<!\w)(?i:" + _TYPE_ALT + r")(?!\w)\s*+,?\s*+(?i:số)\s*+(?:(?i:hiệu)\s*+)?:?\s*+\d{1,5}"
                         r"[\w.]*\s?[/\-–][\w/.\-–]*")
_FOREIGN_RE = re.compile(r"(?<!\w)(?:QCVN|TCVN)(?=\s*[\d:])|(?<!\w)(?i:quy\s+chuẩn\s+kỹ\s+thuật\s+quốc\s+gia|tiêu\s+chuẩn\s+quốc"
                         r"\s+gia)(?!\w)")
# An annex right after units owns them ("Điều 6 Phụ lục I", "khoản 2 của Phụ lục 3"); not after a list separator, nor
# after "và"/"hoặc", where it is one more item of the list ("… Điều 5 Quy định … và Phụ lục I ban hành kèm theo …": the
# units are the regulation's, AS-10).
_ANNEX_OWNER_RE = re.compile(r"(?<=[\w\d)])(?<![\s,]và)(?<![\s,]hoặc)\s+(?:(?i:của)\s+)?(?i:phụ\s+lục)(?!\w)")
_DOC_SELF_RE = re.compile(r"(?<!\w)(?:(?i:" + _TYPE_ALT + r")|(?i:văn\s+bản))\s+(?i:này)(?!\w)")
_HISTORY_GAP = re.compile(r"(?i:(?:đã\s+được|được|đã)\s+(?:sửa\s+đổi|bổ\s+sung|thay\s+thế|hợp\s+nhất)"
                          r"[^;]{0,160}?(?:theo|tại|bởi)\b[^;]{0,160}$|(?:hợp\s+nhất|văn\s+bản\s+hợp\s+nhất)[^;]{0,60}$)")
_LIST_GAP = re.compile(r"^(?:\s*+(?:của\s+[^,;:]{0,60}?)?\s*+(?:,|(?<!\w)và(?!\w)|(?<!\w)hoặc(?!\w))\s*+)$")
_NAME_TAIL = re.compile(r"(?i:\s+(?:và|hoặc|của))+$")


@dataclass(frozen=True)
class _Ref:
    start: int
    end: int
    target: TargetRef | None    # None: the acting text itself ("Luật này") or a technical regulation
    history: bool = False       # a past amendment named in passing ("đã được sửa đổi, bổ sung theo …")
    foreign: str = ""           # "foreign": a technical regulation ("QCVN …"); "annex": "Phụ lục …"; numbered on
                                #   their own
    issues: bool = False        # named with the regulation it issues ("Quyết định số … ban hành Quy chế …", _ISSUES)


_YEAR_CODE_SEP = re.compile(r"^(\d{1,5}[a-zA-Z]{0,2}\s?/\s?(?:19|20)\d{2})\s?[-\s]\s?(?=[A-ZĐa-zđ])")


def _norm_number(s: str) -> str | None:
    s = _YEAR_CODE_SEP.sub(r"\1/", s.replace("–", "-"))
    return V.norm_docnum(s if any(c.isupper() for c in s) else s.upper())   # "29/2031/tt-bma" -> "29/2031/TT-BMA"


def _canon_type(s: str) -> str | None:
    return _CANON_TYPES.get(" ".join(s.lower().split()))


def _date_of(m: re.Match[str]) -> str | None:
    if m.group("d") is None:
        return None
    if m.group("m") is not None:
        return V.mkdate(m.group("d"), m.group("m"), m.group("y"))
    return V.mkdate(m.group("d"), m.group("m2"), m.group("y2"))


def _title(doc_type: str | None, name: str | None, year: str | None = None) -> str | None:
    """"Bộ luật Hình sự" from a type and a name as written (an all-caps name in lower case)."""
    if doc_type not in NAME_TYPES or not name:
        return None
    name = _NAME_TAIL.sub("", " ".join(name.split()).strip(" ,-–"))
    if not name:
        return None
    if _is_caps(name):
        name = name.lower()
    return f"{doc_type} {name}" + (f" năm {year}" if year else "")


def _doc_refs(text: str) -> list[_Ref]:
    """Document references in ``text`` (quotes already masked), in reading order: by number, by name (laws,
    codes, ordinances), or the acting text itself. History notes are marked."""
    refs: list[_Ref] = []
    taken: list[tuple[int, int]] = []
    for m in _DOC_NUM_RE.finditer(text):
        doc_type = _canon_type(m.group("type"))
        target = TargetRef(_norm_number(m.group("num")), _date_of(m), doc_type, _title(doc_type, m.group("name")))
        refs.append(_Ref(m.start(), m.end(), target, issues=bool(_ISSUES.match(text, m.end()))))
        taken.append((m.start(), m.end()))
    for m in _DOC_NAME_RE.finditer(text):
        if any(s < m.end() and m.start() < e for s, e in taken):
            continue
        doc_type = _canon_type(m.group("type"))
        title = _title(doc_type, m.group("name"), m.group("year"))
        if title:
            refs.append(_Ref(m.start(), m.end(), TargetRef(None, None, doc_type, title)))
            taken.append((m.start(), m.end()))
    for m in _DOC_SELF_RE.finditer(text):
        if not any(s < m.end() and m.start() < e for s, e in taken):
            refs.append(_Ref(m.start(), m.end(), None))
            taken.append((m.start(), m.end()))
    for m in _DOC_SHORT_RE.finditer(text):
        if not any(s < m.end() and m.start() < e for s, e in taken):
            doc_type = _canon_type(m.group("type"))
            refs.append(_Ref(m.start(), m.end(), TargetRef(None, None, doc_type, f"{doc_type} {m.group('n')}")))
    refs.sort(key=lambda r: r.start)
    out: list[_Ref] = []
    prev_end, prev_history = 0, False
    for r in refs:
        gap = text[max(prev_end, r.start - 240):r.start]
        history = bool(_HISTORY_GAP.search(gap)) or (prev_history and bool(_LIST_GAP.match(text[prev_end:r.start])))
        out.append(_Ref(r.start, r.end, r.target, history and r.target is not None, r.foreign, r.issues))
        prev_end, prev_history = r.end, history
    return out


_YEAR_TAIL = re.compile(r"\s+(?:năm\s+)?(?:19|20)\d{2}$")


def _same_law(named: TargetRef, numbered: TargetRef | None) -> bool:
    """A law named without its number ("Luật Đất đai") is ``numbered`` when the names agree; a name read up to a
    conjunction ("Luật Phòng cháy" of "Luật Phòng cháy và chữa cháy") agrees too."""
    if not (numbered is not None and numbered.number and numbered.title and named.number is None and named.title):
        return False
    short = V.name_key(_YEAR_TAIL.sub("", named.title))
    full = V.name_key(_YEAR_TAIL.sub("", numbered.title))
    return full == short or full.startswith((short + " và ", short + " hoặc "))


def _owner_refs(text: str) -> list[_Ref]:
    """What owns the units right before it without being a document of the pack: a technical regulation ("Điều 7
    QCVN …"), a numbered document whose number the reader cannot read ("Điều 7 Thông tư số 9/2031/TT BMA …": its units
    go to no other document, FZ-9) or an annex ("Điều 6 Phụ lục I"). Binding only."""
    refs = [_Ref(m.start(), m.end(), None, foreign="foreign") for m in _FOREIGN_RE.finditer(text)]
    refs += [_Ref(m.start(), m.end(), None, foreign="foreign") for m in _UNREAD_DOC.finditer(text)
             if not _DOC_NUM_RE.match(text, m.start())]
    # (an annex right after a form, a section or another annex of a list owns that item, not the units before the
    # list: "Điều 16; khoản 4 Điều 23; Mẫu số 15, Mẫu số 16 Phụ lục ban hành kèm theo Nghị định số …")
    refs += [_Ref(m.start(), m.end(), None, foreign="annex") for m in _ANNEX_OWNER_RE.finditer(text)
             if not _PART_BEFORE.search(text, max(0, m.start() - 120), m.start())]
    return refs


@functools.lru_cache(maxsize=4096)
def _target_key(t: TargetRef) -> tuple[str, ...]:
    if t.number:
        return ("num", V.docnum_key(t.number) or t.number)
    if t.title:
        return ("name", V.name_key(t.title))
    return ("none",)


# --- units ------------------------------------------------------------------------------------------------------
_ALPHABET = tuple("abcdđeghiklmnopqrstuvxy")    # the letters of points, in order
_UPPER_POINT = r"[A-HJKM-UYĐ](?!\w)"            # a point letter written in upper case (not I, L, V, X: Roman numerals)
# ... also written without "từ" when both ends name the unit ("Điều 5 đến Điều 19", "khoản 1 đến khoản 7")
_RANGE = (r"(?i:(?:các\s+)?(?P<k1>điều|khoản|điểm)\s+từ|từ\s+(?P<k2>điều|khoản|điểm)|(?<!\w)(?:các\s+)?(?P<k3>điều|khoản|điểm)"
          r"(?=\s+(?:\d{1,3}|[a-zđ])\s+đến\s+(?P=k3)\s+(?:\d{1,3}|[a-zđ])(?![\w/])))\s+(?P<ra>\d{1,3}|[a-zđ])"
          r"\s*(?i:đến)\s+(?i:(?:điều|khoản|điểm)\s+)?(?P<rb>\d{1,3}|[a-zđ])(?![\w/])")
_TOKEN_RE = re.compile(
    r"(?P<range>" + _RANGE + r")"
    r"|(?P<art>(?<!\w)(?i:các\s+điều\s*:?|điều)\s+(?P<an>\d{1,3}[a-zđ]?)(?![\w/]|[.,]\d))"
    r"|(?P<cl>(?<!\w)(?<![Tt]ài\s)(?i:các\s+khoản\s*:?|khoản|khoảng(?=\s+\d{1,3}[a-zđ]?\s*,?\s*(?:Điều|ĐIỀU|điều)\s+\d))\s+"
    r"(?P<cn>\d{1,3}[a-zđ]?)(?![\w/]|[.,]\d))"
    # an old lettered "khoản c" is the point c directly under its article (gold D5); never "l" (a "1" misread), nor
    # "i", "v", "x" (Roman numerals)
    r"|(?P<lk>(?<!\w)(?<![Tt]ài\s)(?i:các\s+khoản\s*:?|khoản)\s+(?P<ln>[abcdđeghkmnopqrstuy])(?![\w/)])(?!\.\d)"
    r"(?!\s*\)))"
    # a point letter in upper case is that point ("điểm Đ", gold D21), except the Roman-looking I, V, X, L (sections)
    r"|(?P<pt>(?<!\w)(?<![Đđ]ịa\s)(?<![Tt]hời\s)(?i:(?:các\s+)?điểm)\s+(?P<pn>[a-zđ]\d?|" + _UPPER_POINT + r")"
    r"(?P<sub>\.\d+)?(?!\w))"
    r"|(?P<this>(?<!\w)(?i:điều|khoản|điểm)\s+(?i:này)(?!\w))"
    r"|(?P<sec>(?<!\w)(?<![Đđ]ịa\s)(?<![Tt]hời\s)(?i:(?:các\s+)?(?:điểm|tiết|tiểu\s+mục|mục|phần))\s+"
    r"(?:[IVXLC]+(?!\w)|\d+[a-z]?(?:\.\d+[a-zđ]?)*(?!\w)|(?i:thứ)\s+\w+|[A-ZĐ](?!\w)))"
    r"|(?P<chap>(?<!\w)(?i:(?:các\s+)?chương)\s+(?:[IVXLC]+|\d+)[a-zA-Z]?(?!\w))"
    r"|(?P<annex>(?<!\w)(?:(?i:phụ\s+lục|biểu\s+mẫu|danh\s+mục)|(?i:mẫu)(?=\s+(?:(?i:số)\s+)?[\dA-Z])|(?i:biểu)(?=\s+(?i:số)))"
    r"(?!\w))")
_NUMBERED = ("range", "art", "cl", "pt", "lk")
_LEVEL = {"pt": 1, "lk": 1, "cl": 2, "art": 3}
_MORE_NUM = re.compile(r"\s*(?:,\s*(?:(?:và|hoặc)\s+)?|(?:và|hoặc)\s+)(?P<n>\d{1,3}[a-zđ]?)(?![\w/]|[.,]\d)")
_MORE_PT = re.compile(r"\s*(?:,\s*(?:(?:và|hoặc)\s+)?|(?:và|hoặc)\s+)(?P<n>[a-zđ]\d?|" + _UPPER_POINT + r")(?!\w)(?!\.\d)")
_MORE_LK = re.compile(r"\s*(?:,\s*(?:(?:và|hoặc)\s+)?|(?:và|hoặc)\s+)(?P<n>[abcdđeghkmnopqrstuy])(?![\w/)])(?!\.\d)")
# "Thay Điều 9 bằng Điều 9 mới như sau:" (older drafting): replacing a unit amends it.
_THAY_UNIT = r"thay(?=\s+(?:(?:các|toàn\s+bộ)\s+)?(?:điều|khoản|điểm)\s+[\da-zđ])"
# "Hủy các phụ lục số 1, 2 …", "Hủy Điều 5": cancelling units (or annexes) repeals them.
_HUY_UNIT = r"h(?:ủ|u)y(?=\s+(?:(?:các|toàn\s+bộ)\s+)?(?:điều|khoản|điểm|phụ\s+lục|chương|mục|mẫu)(?!\w))"
# "Thay đổi (một số) cụm từ sau:", "… thay đổi cụm từ “A” thành “B”": changing words is a wording change (AS-5, FZ-2).
_THAY_DOI_WORDS = r"thay\s+đổi(?=\s+(?:(?:một\s+số|các|những)\s+)?(?:cụm\s+)?từ(?!\w))"
_VERB_RE = re.compile(r"(?<!\w)(?P<v>(?i:sửa\s+đổi\s*,?\s*(?:và\s+)?bổ\s+sung|sửa\s+đổi|sửa\s+lại|bổ\s+sung|"
                      r"bãi\s+bỏ|hủy\s+bỏ|huỷ\s+bỏ|thay\s+thế|đính\s+chính|bỏ|thay(?=\s+(?:các\s+)?(?:cụm\s+)?từ(?!\w))|"
                      + _THAY_DOI_WORDS + "|" + _THAY_UNIT + "|" + _HUY_UNIT + r"))(?!\w)")
# After the verb of a replacement, "bằng …" introduces the new content: units there are its own numbering ("Thay Điều
# 9 bằng Điều 9 mới"), until a place word names where the replacement happens ("… bằng cụm từ “B” tại khoản 2 Điều 5").
_REPLACING = re.compile(r"(?i:thay|thay\s+thế)")
_BY_PLACE = re.compile(r"(?<!\w)(?i:tại|ở|trong|vào)(?!\w)")
_PHRASE_MARK = re.compile(r"(?<!\w)(?i:cụm\s+từ|từ\s+ngữ|các\s+từ|từ(?=\s*⟨)|chữ(?=\s*⟨)|ký\s+hiệu(?=\s*⟨)|"
                          r"dấu(?=\s*(?:⟨|chấm|phẩy|ngoặc|gạch|hai\s+chấm)))(?!\w)")
# A part of a unit, not all of it: "đoạn", "câu", "nội dung “…”", "phần chế độ …", "quy định về …", "một số quy
# định tại", "quy định <content> tại <unit>" ("(các) quy định tại <unit>" is the whole unit).
_PART_OF_DOC = r"(?!\s+(?:của\s+)?(?:các\s+)?(?:" + _TYPE_ALT + r"|văn\s+bản)(?!\w))"
_PARTIAL = (r"phần(?!\s+(?:thứ|[IVXLC]+(?!\w)|\d))" + _PART_OF_DOC + r"(?=\s+[^\W\d])|(?:quy\s+định|nội\s+dung)\s+(?:về|liên\s+quan)|nội\s+dung\s+sau|quy\s+định(?=\s+(?!(?:tại|"
            r"ở|của|sau|này|như|đã|được|trên)(?!\w))[^;:]{1,200}?(?:tại|ở)\s*$)")
_PART_MARK = re.compile(r"(?<!\w)(?i:đoạn|câu|nội\s+dung(?=\s*⟨)|gạch\s+đầu\s+dòng|dòng|một\s+số\s+quy\s+định|"
                        + _PARTIAL + r")(?!\w)")
_LIST_PART_MARK = re.compile(r"(?<!\w)(?i:phần(?!\s+(?:thứ|[IVXLC]+(?!\w)|\d))" + _PART_OF_DOC + r"(?=\s+[^\W\d])|(?:quy\s+định|nội\s+dung)\s+"
                             r"(?:về|liên\s+quan)|nội\s+dung\s+sau)"
                             r"(?!\w)")
_NAME_MARK = re.compile(r"(?<!\w)(?i:tên(?:\s+gọi)?(?:\s+của)?|tiêu\s+đề(?:\s+của)?)\s*$")
_VAO = re.compile(r"(?<!\w)(?i:vào)(?!\w)")
_AFTER = re.compile(r"(?<!\w)(?i:sau|trước|tiếp\s+theo|kế\s+tiếp)(?!\w)")
_PHRASE_GLUE = re.compile(r"^[\s,]*(?:(?i:của)\s*)?$")
# ... and the units an annex or a section of a cited document's title is placed in ("… về việc sửa đổi … Phụ lục kèm
# theo khoản 1 Điều 2 Quyết định số …"): the title's too
_TITLE_PLACE_GLUE = re.compile(r"^\s*+,?\s*+(?:(?i:ban\s+hành\s+)?(?i:kèm\s+theo)|(?i:của|tại|thuộc|trong))\s*+$")
# Annexes, forms, chapters or sections listed after the units, before the words that name their owner ("…, Điều 17, Phụ
# lục 1 và Phụ lục 2 của Quy chế … ban hành kèm theo …", "Điều 12, 13 và Chương VII của Nghị định số …"): more items of
# the same document, so the units bind across them (FZ-14, ADJ-2). Each needs its own number.
_LISTED_PART = (r"(?:(?i:các)\s+)?(?:(?i:phụ\s+lục|biểu\s+mẫu|mẫu|biểu|danh\s+mục)(?:\s+(?i:số))?|(?i:chương|mục|phần))\s*+"
                r"[\dIVXLC][\w.\-]*(?:\s*+,\s*+[\dIVXLC][\w.\-]*)*")
_PART_LIST = r"(?:\s*+(?:,|;|(?<!\w)(?i:và|hoặc)(?!\w))\s*+" + _LISTED_PART + r")*+"
_PART_BEFORE = re.compile(r"(?<!\w)" + _LISTED_PART + r"\s*$")
_BIND_GAP = re.compile(r"^" + _PART_LIST + r"\s*+,?\s*+(?:(?i:của|tại|thuộc|trong)\s++)?$")    # possessive: gaps can be
                                                                                                # long blanks
# Units of a regulation issued with a document ("Điều 3 Quy chế … ban hành kèm theo Quyết định số …"): bound to that
# document, but numbered as the regulation, so their changes carry ``attached`` (ParsedChange).
# "quy định" names a regulation as a name ("Quy định …") or right after "của/tại …" ("Điều 4 của quy định bồi thường …
# ban hành kèm theo Quyết định số …"); "các/những/một số quy định … ban hành kèm theo" are provisions.
_REGULATION = (r"(?:(?i:quy\s+chế|điều\s+lệ|chương\s+trình|quy\s+trình|hướng\s+dẫn|quy\s+chuẩn|tiêu\s+chuẩn|chế\s+độ|"
               r"kế\s+hoạch|đề\s+án|nội\s+quy|biểu)|Quy\s+định|QUY\s+ĐỊNH|"
               r"(?<![Cc]ác\s)(?<![Nn]hững\s)(?<!số\s)(?<![Mm]ọi\s)quy\s+định)(?!\w)")
_ISSUED_WITH = r"(?i:ban\s+hành\s+)?(?i:kèm(?:\s+theo)?|ban\s+hành\s+(?:theo|tại))"
_REGULATION_NAME = re.compile(r"(?<!\w)" + _REGULATION)
# The name of a regulation, from its word up to "ban hành kèm theo": anything short of ":", and of a ";" that starts
# another item (a unit, a verb, an annex, a document); a ";" inside the name ("… thử nghiệm; hệ sinh thái …") goes on
# (AO-4). A quoted name ("“Quy chế …”", masked "⟨ … ⟩") is one piece whatever its length (FZ-8).
_SEMI_ITEM = (r"(?i:sửa\s+đổi|sửa\s+lại|bổ\s+sung|bãi\s+bỏ|hủy\s+bỏ|huỷ\s+bỏ|thay\s+thế|đính\s+chính|bỏ|thay|hủy|huỷ|xóa|xoá|"
              r"điều|khoản|điểm|chương|mục|phần|phụ\s+lục|mẫu|biểu|danh\s+mục|đồng\s+thời|" + _TYPE_ALT + r")(?!\w)")
_NAME_SPAN = (r"(?:⟨[^⟩]{0,1000}⟩|[^;:⟨]|;(?=\s*+[" + _LOWER + r"])(?!\s*+" + _SEMI_ITEM + r")){0,400}?")   # (names
                                                                                                    # run long)
# A ";" that ends a name: not followed by a lower-case word that starts no other item.
_ITEM_SEMI = re.compile(r";(?!(?=\s*+[" + _LOWER + r"])(?!\s*+" + _SEMI_ITEM + r"))")
# ... or the name in quotes alone, after "của/tại/…" ("… Điều 2 của “Quy chế …” (được) ban hành kèm theo …", FZ-8)
_QUOTED_NAME = r"⟨[^⟩]{0,1000}⟩\s*+,?\s*+(?:(?i:(?:đã\s+)?được)\s+)?"   # (a comma may close the name)
_BIND_ATTACHED = re.compile(r"^" + _PART_LIST + r"\s*+,?\s*+(?:(?i:của|tại|thuộc|trong|vào)\s++)?(?:" + _REGULATION + _NAME_SPAN
                            + r"|" + _QUOTED_NAME + r")" + _ISSUED_WITH + r"\s+$")
# A document named with the regulation it issues, right after its number, date and issuer ("Quyết định số 18/2031/QĐ-UBND
# ngày … của Ủy ban nhân dân tỉnh (về việc) ban hành Quy định …"): its units, as an amendment names them, are that
# regulation's (an issuing decision has two or three articles of its own), so they carry ``attached`` (AO-8).
_ISSUER = (r"(?i:của)\s+(?:(?!(?i:được|bị|đã|về|và|hoặc|tại|theo|sửa|bổ|bãi|hướng|thay|quy|ban\s+hành)(?!\w))"
           r"[^\W\d][\w-]*\s+){1,10}?")
# (only a regulation that has articles of its own: a decision "ban hành chế độ …", "… Kế hoạch …" holds them itself)
_ARTICLED_REGULATION = (r"(?:(?i:quy\s+chế|điều\s+lệ|quy\s+trình|nội\s+quy)|Quy\s+định|QUY\s+ĐỊNH|"
                        r"(?<![Cc]ác\s)(?<![Nn]hững\s)(?<!số\s)(?<![Mm]ọi\s)quy\s+định)(?!\w)")
_ISSUES = re.compile(r"\s*+,?\s*+(?:" + _ISSUER + r")?(?:(?i:ngày)\s*\d{1,2}\s*(?:(?i:tháng)\s*\d{1,2}\s*(?i:năm)\s*\d{4}|"
                     r"[/.\-]\s*\d{1,2}\s*[/.\-]\s*\d{4})\s*+,?\s*+(?:" + _ISSUER + r")?)?(?:(?i:về\s+việc|về|v/v)\s+)?"
                     r"(?i:ban\s+hành)\s+(?:(?i:kèm\s+theo)\s+)?" + _ARTICLED_REGULATION)
# A unit the instruction places in the decision itself, by its bare type ("Sửa đổi Điều 3 Quyết định, như sau:", "… tại
# Điều 3 của Quyết định;"): the decision's own article, whatever its heading says the decision issues.
_UNIT_OF_SELF_TYPE = re.compile(r"(?<!\w)(?i:điều|khoản|điểm)\s+[\da-zđ]{1,4}\s*+,?\s*+(?:(?i:của)\s+)?"
                                r"(?P<type>(?i:" + _TYPE_ALT + r"))(?!\w)(?!\s*+(?:(?i:số|này)(?!\w)|\d))")
# ... and an amending verb's target named the same way ("… một số điều của Quy chế … ban hành kèm theo Quyết định số …").
# Every unit of such a regulation is a change of that document flagged ``attached``, whatever its number: the pack's
# article list of the document is often the regulation's, and the reader knows that an attached article at or below
# the issuing document's own article count (Điều 1-3, rarely up to 5) says nothing about the document's own article.
_ATTACHED_TAIL = re.compile(r"(?:" + _REGULATION + _NAME_SPAN + r"|(?<!\w)(?i:của|tại|thuộc|trong|vào)\s+" + _QUOTED_NAME + r")"
                            + _ISSUED_WITH + r"\s*+[,(]?\s*+$")
_WHOLE_RE = re.compile(r"(?i:toàn\s+bộ|toàn\s+văn|các\s+điều,?\s+khoản)\s+(?i:" + _TYPE_ALT + r"|văn\s+bản)")
# A line that goes on with the rest of a name cut by a hard wrap ("Phước ban hành kèm theo …" after "… tỉnh Bình"): one to
# three capitalized words, then the formula of a regulation issued with a document; no paragraph starts that way.
_NAME_THEN_ISSUED = re.compile(r"^(?:[" + _UPPER + r"][" + _LOWER + r"]*\s+){1,3}(?:(?i:đã\s+)?(?i:được)\s+)?" + _ISSUED_WITH
                               + r"\s")


@dataclass(slots=True)
class _Unit:
    art: str
    clause: str | None
    point: str | None
    op: str
    end: int                    # end of the unit's last token (binding looks right after it)
    target: TargetRef | None = None
    dropped: bool = False       # bound to the acting text or to a history note
    explicit: bool = False      # bound to a document named right after it
    attached: bool = False      # ... through a regulation issued with it ("Điều 3 Quy chế … kèm theo Quyết định …")
    narrowed: bool = False      # a repeal of part of the unit, recorded as ``amended`` (ParsedChange.narrowed)


# Inside the reader, a repeal narrowed to a part of its unit carries this operation until it is emitted as ``amended``
# with ``narrowed`` set (pending lower units and dangling ones keep their operation as a plain string).
_NARROWED = "amended~"


def _op_of(op: str) -> tuple[str, bool]:
    """(operation, narrowed) of a reader operation."""
    return ("amended", True) if op == _NARROWED else (op, False)


@dataclass
class _Units:
    units: list[_Unit] = field(default_factory=list)
    dangling: list[tuple[str | None, str | None, str]] = field(default_factory=list)  # (clause, point, op)
    flags: set[str] = field(default_factory=set)
    # chapters and sections the verb names as objects of its own (not a locator after an article, "Điều 17 Chương V",
    # nor a part of the unit after it, "Mục VII Điều 1"): (kind, end of the token); each records a reason (ADJ-3)
    objects: list[tuple[str, int]] = field(default_factory=list)
    unread_tail: str | None = None  # the operation of lower units the reader could not read, with no unit above them
    dangling_end: int = -1          # where the last lower unit left without an article ends (its document follows it)


def _verb_op(verb: str) -> str:
    v = " ".join(verb.lower().split())
    if v in ("bãi bỏ", "hủy bỏ", "huỷ bỏ", "bỏ", "hủy", "huỷ", "huy"):
        return "repealed"
    if v == "bổ sung":
        return "added"
    if v == "đính chính":
        return "wording"
    return "amended"


def _expand(a: str, b: str) -> list[str] | None:
    """A range "từ Điều 5 đến Điều 11", "từ điểm a đến điểm đ"; None when it can't be expanded safely."""
    if a.isdigit() and b.isdigit() and int(a) < int(b) <= int(a) + 300:
        return [str(n) for n in range(int(a), int(b) + 1)]
    if a in _ALPHABET and b in _ALPHABET and _ALPHABET.index(a) < _ALPHABET.index(b):
        return list(_ALPHABET[_ALPHABET.index(a):_ALPHABET.index(b) + 1])
    return None


def _token_values(m: re.Match[str], text: str) -> tuple[str, list[str], int]:
    """(kind, numbers, end) of a unit token, with its bare continuations ("Điều 13, 14 và 15", "điểm a, b")."""
    if m.group("range"):
        kind = (m.group("k1") or m.group("k2") or m.group("k3")).lower()
        values = _expand(m.group("ra"), m.group("rb")) or []
        if kind == "khoản" and values and not values[0].isdigit():
            kind = "điểm"                   # "từ khoản a đến khoản d": lettered clauses are points (gold D5)
        return {"điều": "art", "khoản": "cl", "điểm": "pt"}[kind], values, m.end()
    kind = m.lastgroup or ""
    if kind not in ("art", "cl", "pt", "lk"):
        return kind, [], m.end()
    first = m.group({"art": "an", "cl": "cn", "pt": "pn", "lk": "ln"}[kind])
    values = [first]
    end = m.end()
    more = {"pt": _MORE_PT, "lk": _MORE_LK}.get(kind, _MORE_NUM)
    while True:
        nxt = more.match(text, end)
        if not nxt:
            break
        values.append(nxt.group("n"))
        end = nxt.end()
    if kind in ("pt", "lk"):            # "điểm Đ", "khoản c": the points đ, c (lettered clauses are points, gold D5)
        return "pt", [v.lower() for v in values], end
    return kind, values, end


# A cited document's title that says what that document does to units ("… Quyết định số 19/2031/QĐ-UBND ngày … của UBND
# tỉnh về sửa đổi, bổ sung Điều 2, Điều 3 tại …", "… Thông tư số … về việc hướng dẫn chi tiết Điều 4 Nghị định số …"):
# right after the number, date and issuer, "về (việc)" or "ban hành <type>" and a verb whose objects are those units.
_TITLE_PREDICATE = (r"(?i:sửa\s+đổi|bổ\s+sung|bãi\s+bỏ|thay\s+thế|hướng\s+dẫn(?:\s+(?:chi\s+tiết|thi\s+hành|thực\s+hiện))?|"
                    r"quy\s+định\s+chi\s+tiết)(?!\w)")
_TITLE_ISSUER = (r"\s*+,?\s*+(?:(?i:của)\s+(?:(?!(?i:được|bị|đã|về|và|hoặc|tại|theo|sửa|bổ|bãi|hướng|quy|thay|ban\s+hành)(?!\w))"
                 r"[^\W\d][\w-]*\s+){1,10}?)?")    # ("ban hành" ends it; the "ban" of "Ủy ban nhân dân" does not, FZ-4)
_TITLE_OBJECT = re.compile(_TITLE_ISSUER + r"(?:(?:(?i:về(?:\s+việc)?|v/v)\s+|(?i:ban\s+hành)\s+(?:(?i:" + _TYPE_ALT + r")\s+)?)"
                           + _TITLE_PREDICATE + r"|(?i:hướng\s+dẫn(?:\s+(?:chi\s+tiết|thi\s+hành|thực\s+hiện))?|quy\s+định\s+chi"
                           r"\s+tiết)(?:\s+(?i:thi\s+hành|một\s+số\s+điều(?:,\s*khoản)?|việc\s+thi\s+hành))?(?!\w))"
                           r"(?:\s*,?\s*(?:(?i:và)\s+)?" + _TITLE_PREDICATE + r")*\s+(?:(?i:một\s+số|các)\s+)?"
                           r"(?:(?i:nội\s+dung|quy\s+định|điều\s*,\s*khoản|điều)\s+(?i:tại|của|thuộc|ở)\s+)?$"
                           # ... or a title that only places the units it describes, with no list joined to it ("…
                           # hướng dẫn trợ cấp đối với đối tượng quy định tại khoản 1 Điều 1 Nghị định số …"; "về A và
                           # mức B quy định tại Điều 5 …" is a list item of its own)
                           r"|" + _TITLE_ISSUER + r"(?i:về(?:\s+việc)?|v/v|hướng\s+dẫn|quy\s+định)\s+(?:(?!(?<!\w)(?i:và|hoặc)"
                           r"(?!\w))[^;,⟨]){0,150}?(?<!\w)(?i:quy\s+định|nêu)\s+(?i:tại|ở)\s+$"
                           # ... and a guide's title, whose words may list ("… hướng dẫn thực hiện kê khai, nộp và quyết
                           # toán các khoản thu … quy định tại Điều 18 Quy chế … kèm theo Nghị định số …": what it guides
                           # is the title's, FIX4-BUILD-2); never across ";" or a quote, never "nội dung/quy định" listed
                           r"|" + _TITLE_ISSUER + r"(?i:hướng\s+dẫn)\s+(?:(?!(?<!\w)(?i:và|hoặc)\s+(?:(?i:các|những)\s+)?"
                           r"(?i:nội\s+dung|quy\s+định|điều|khoản|điểm)(?!\w))[^;⟨“”\"]){0,200}?(?<!\w)(?i:quy\s+định|nêu)\s+"
                           r"(?i:tại|ở)\s+$")
_LIST_GLUE = re.compile(r"\s*(?:,|;|(?<!\w)(?:và|hoặc)(?!\w))\s*$")
_JOIN = re.compile(r"\s*(?:,\s*(?:(?:và|hoặc)\s+)?|(?<!\w)(?:và|hoặc)(?!\w))\s*")
_OF_LIST = re.compile(r"(?<!\w)(?i:của|thuộc)\s*$")
_PLURAL = re.compile(r"(?i:các)(?!\w)")
# An exception ("Bãi bỏ Thông tư số …, trừ các nội dung sau:", "… Điều 6, trừ khoản 2", "… trừ trường hợp …") or a
# scope ("… đối với các quy định về …"): the units it names are not changed, and a repeal it narrows is partial.
_EXCEPT = re.compile(r"(?<!\w)(?<!bù\s)(?<!khấu\s)(?<!giảm\s)(?<!miễn\s)(?<!loại\s)(?<!cấn\s)(?i:trừ)(?=\s+(?:(?i:các|"
                     r"những)\s+)?(?i:nội\s+dung|quy\s+định|trường\s+hợp|điều|khoản|điểm|tiết|phần|đối\s+tượng|phụ\s+lục|"
                     r"mẫu|chương|mục|biểu|danh\s+mục)(?!\w)|\s*:)")
_SCOPE = re.compile(r"(?<!\w)(?i:đối\s+với|riêng\s+đối\s+với)\s+(?:(?i:các|những)\s+)?(?i:quy\s+định|nội\s+dung|trường\s+hợp|"
                    r"đối\s+tượng|hoạt\s+động|lĩnh\s+vực)(?!\w)")
_TITLE_START = re.compile(r"(?<!\w)(?i:về|v/v|quy\s+định|hướng\s+dẫn|ban\s+hành|sửa\s+đổi|bổ\s+sung)(?!\w)")


def _restriction(text: str, scope: bool = False) -> bool:
    """An exception ("…, trừ …") or (``scope``) a scope ("… đối với các quy định về …") in ``text`` (quotes masked),
    not words of a title: before the first numbered document only until a regulation's or a title's name starts ("…
    của Quy định về … đối với …"), after the last one only before its title starts."""
    pats = (_EXCEPT, _SCOPE) if scope else (_EXCEPT,)
    refs = list(_DOC_NUM_RE.finditer(text))
    first = refs[0].start() if refs else len(text)
    named = [m.start() for m in (_TITLE_START.search(text, 0, first), _REGULATION_NAME.search(text, 0, first)) if m]
    if any(p.search(text, 0, min(named, default=first)) for p in pats):
        return True
    if not refs:
        return False
    title = _TITLE_START.search(text, refs[-1].end())
    return any((m := p.search(text, refs[-1].end())) is not None and (title is None or m.start() <= title.start())
               for p in pats)


# --- the residue of an object (D12) ---------------------------------------------------------------------------------
# A change covers only what the reader read. What a repeal's or an addition's object may hold besides the units it names
# in full: list glue, binders, "(các) quy định / nội dung (quy định) tại", "toàn bộ", "hiệu lực (thi hành)", an intro's
# "các điều, khoản sau đây:", a date; for an addition also the place of a new unit ("vào sau khoản 2", "Bổ sung thêm").
# Anything else between the verb and a unit, or right before the next unit of a list, is a residue: words or quoted
# text placed at the unit ("Bãi bỏ định mức … tại điểm a", "Bãi bỏ nội dung: “…” tại Điều 1"), another verb's clause
# ("…; đồng thời, điều chỉnh … theo quy định tại khoản 1"), a place inside the unit ("Bổ sung cuối khoản 1"). The
# repeal then covers a part of the unit only, and the addition cannot be confirmed as a new unit: either is recorded as
# ``amended`` on the smallest unit read in full (a caution), never as a repeal or an addition of it.
_OBJ_DATE = re.compile(r"(?<!\w)(?i:kể\s+)?(?i:từ)\s+(?i:ngày)\s*(?:\d{1,2}\s*(?:(?i:tháng)\s*\d{1,2}\s*(?i:năm)\s*\d{4}|"
                       r"[/.\-]\s*\d{1,2}\s*[/.\-]\s*\d{4})|(?i:ký|ban\s+hành)(?:\s+(?i:ban\s+hành))?|(?:(?i:" + _TYPE_ALT
                       + r")|(?i:văn\s+bản))\s+(?i:này)\s+(?i:có\s+hiệu\s+lực)(?:\s+(?i:thi\s+hành))?)")
_GLUE_COMMON = (r"các|những|toàn\s+bộ|cả|riêng|của|tại|thuộc|trong|ở|và|hoặc|gồm|bao\s+gồm|cụ\s+thể(?:\s+là|\s+như\s+sau)?|"
                r"như\s+sau|sau\s+đây|dưới\s+đây|"
                r"(?:một\s+số|các|những)\s+(?:điều|khoản|điểm)(?:\s*,\s*(?:điều|khoản|điểm))*\s+(?:sau(?:\s+đây)?|dưới\s+đây)")
_REPEAL_GLUE = re.compile(r"(?<!\w)(?i:" + _GLUE_COMMON + r"|sau|là|"
                          r"(?:(?:các|những)\s+)?(?:quy\s+định|nội\s+dung|văn\s+bản)"
                          r"(?:\s+(?:đã\s+)?(?:được\s+)?(?:quy\s+định|nêu))?|(?:đã\s+)?(?:được\s+)?(?:quy\s+định|nêu)\s+(?:tại|ở)|"
                          r"hiệu\s+lực(?:\s+thi\s+hành)?|thi\s+hành|điều|khoản|điểm)(?!\w)")
_ADD_GLUE = re.compile(r"(?<!\w)(?i:" + _GLUE_COMMON + r"|thêm|mới|vào|sau|trước|tiếp\s+theo|kế\s+tiếp|ngay|điều|khoản|"
                       r"điểm)(?!\w)")
_HAS_WORD = re.compile(r"[^\W_]|⟨")
_ITEM_SEP = re.compile(r"[,:]|(?<!\w)(?:và|hoặc)(?!\w)")
# A lower unit in a notation the reader does not read: a Roman-numeral, decimal, comma-joined or one-letter number
# ("khoản III", "khoản 2.3.1", "Khoản 3,4", "khoản l", "tiết g", "điểm ê", "khổ thứ nhất"); its level (tiết 0, điểm 1, khoản 2,
# điều 3) says which units read before it are inside it.
_UNREAD = re.compile(r"(?<!\w)(?P<w>(?i:điều|khoản|tiểu\s+khoản|điểm|mục|tiểu\s+mục|tiết|khổ|ý))\s+(?:(?i:số|thứ)\s+)?"
                     r"(?:\d+(?:\s*[.,]\s*\d+)+(?!\d)|\d+(?=[a-zđ]{2})|(?i:[ivxlc]+)(?![\w])|[a-zđA-ZĐăâêơưĂÂÊƠƯ](?![\w])|"
                     r"(?i:nhất|hai|ba|tư|bốn|năm|sáu|bảy|tám|chín|mười)(?!\w))")
_UNREAD_LEVEL = {"điều": 3, "khoản": 2, "tiểu khoản": 1, "điểm": 1, "mục": 1, "tiểu mục": 0, "tiết": 0, "khổ": 0, "ý": 0}
# ... or a list that goes on with numbers the reader does not read ("khoản 1, 2, 3,4, 5 Điều 7": after "2"; "các điểm a, b,
# e.3, e.4 khoản 2": after "b").
_UNREAD_MORE = re.compile(r"^\s*+(?:,|(?<!\w)(?:và|hoặc)(?!\w))\s*+(?:\d+(?:\s*[.,]\s*\d+)*[a-zđ]?|[a-zđ](?:\.\d+)+)(?:\s*(?:,|và|hoặc)"
                          r"\s*(?:\d+(?:\s*[.,]\s*\d+)*[a-zđ]?|[a-zđ](?:\.\d+)+))*")
_PATH_GLUE = re.compile(r"^[\s,]*+(?:(?i:của|thuộc|tại|trong)\s++)?$")
# ... the units a chapter or section is made of, after its title if given ("Mục 3 Chương II - Giáo dục nghề nghiệp gồm các
# Điều 32, …", "Chương IV “…” từ Điều 15 đến Điều 17"): the container's, no residue.
_CONTAINER_TITLE = r"^[\s,]*+(?:(?:[-–—:.]\s*+[^\W\d][^;:⟨\d]{0,150}?|⟨[^⟩]*⟩)\s*+,?\s*+)?"
_EXPANDS = re.compile(_CONTAINER_TITLE + r"(?:(?i:gồm|bao\s+gồm)(?:\s+(?i:các))?(?:\s+(?i:điều|khoản|điểm))?\s*+:?|(?i:từ))"
                      r"\s*+$")
_RANGE_EXPANDS = re.compile(_CONTAINER_TITLE + r"$")       # (before a range token, "từ Điều 15 đến Điều 17")
_RANGE_TOKEN = re.compile(r"(?i:từ)(?!\w)")
_DOC_NOUN = re.compile(r"(?<!\w)(?:(?i:các|những)\s+)?(?:(?i:văn\s+bản)|(?i:" + _TYPE_ALT + r"))(?!\w)")
_UNITS_OF_DOCS = re.compile(r"(?<!\w)(?i:một\s+số|các|những)\s+(?i:điều|khoản|điểm)(?:\s*,\s*(?i:điều|khoản|điểm))*\s+(?i:của|tại|"
                            r"thuộc|trong)(?=\s+(?:(?i:các|những)\s+)?(?:(?i:văn\s+bản)|(?i:" + _TYPE_ALT + r"))(?!\w))")      # "Chương IIIa gồm Điều 8a, 8b"
_PLACE_WORD_END = re.compile(r"(?<!\w)(?i:vào|sau|trước|tại|trong|thuộc|của)\s*$")
_SMALL_SEC = re.compile(r"^(?:(?i:các)\s+)?(?i:điểm|tiết|tiểu\s+mục)(?!\w)")
_WIDE_GLUE = re.compile(r"^(?:[\s,]|(?<!\w)(?i:và|hoặc|của|thuộc|tại|trong|vào|sau|trước|ngay)(?!\w))*+$")
_TAIL_SCOPE = re.compile(r"^\s*+,?\s*+(?i:đối\s+với|riêng\s+đối\s+với)(?!\w)")    # (possessive: long blanks)


def _sentence_end(text: str, start: int, end: int) -> bool:
    """Whether a sentence of words ends in ``text[start:end]`` before the unit at ``end``: a full stop after a number or
    a lower-case word, then a capital letter (not an abbreviation such as "TP.", nor an item's number), then words that
    do not list what a container is made of ("Mục 4. Khai thác … gồm các Điều: …"); not a stray stop in a list ("Điều
    12. Điều 13, …")."""
    for m in _FULL_STOP.finditer(text, start, end):
        before = text[m.start() - 1] if m.start() else ""
        after = text[m.end()] if m.end() < len(text) else ""
        if (before.isdigit() or before.islower()) and after.isupper() and not _ITEM_NUMBER_END.search(
                text, 0, m.start()) and _HAS_LETTER.search(text, m.end(), end) and not _CONTAINS.search(text, m.end(), end):
            return True
    return False


_CONTAINS = re.compile(r"(?<!\w)(?i:gồm|bao\s+gồm)(?!\w)")


_ITEM_NUMBER_END = re.compile(r"(?:^|[.;:]\s*+)\d{1,3}$")     # "… . 2. Điều 7 …": an item's number, not a sentence


_FULL_STOP = re.compile(r"\.\s+")


def _unread_levels(gap: str) -> list[int]:
    return [_UNREAD_LEVEL[" ".join(m.group("w").lower().split())] for m in _UNREAD.finditer(gap)]


def _residue(gap: str, first: bool, op: str) -> bool:
    """Whether ``gap`` (quotes and parentheses masked) holds a residue for the unit after it (see above): the whole gap
    when it opens the verb's object (``first``), else the words that qualify the next unit, after the last item
    separator ("; ", else ",", ":", "và", "hoặc"). A document named in the gap closes the units before it, and the
    words after it are its title, unless they end by placing the next unit ("…; nội dung về phí tại Điều 7")."""
    if not _HAS_WORD.search(gap):
        return False
    gap = _OBJ_DATE.sub(lambda m: " " * len(m.group()), gap)    # ("Kể từ ngày Nghị định này có hiệu lực, Điều 5 …")
    if not first:                   # ("khoản 1, 2, 3,4 …": the list goes on with numbers the reader does not read)
        gap = _UNREAD_MORE.sub(lambda m: " " * len(m.group()), gap)
    refs = _doc_refs(gap)
    if refs:                        # a document named in the gap closes an item of its own ("Thông tư này thay thế Điều
        tail = gap[refs[-1].end:]   # lệ … ban hành kèm theo Quyết định số … và Điều 2 …")
        text = tail if _PLACE_END.search(tail) else ""
    else:
        text = gap
        if first:                   # "bãi bỏ một số điều của các Quyết định liên quan đến …: Điều 1 …": the words after
            text = _UNITS_OF_DOCS.sub(" ", text)    # a document noun describe documents, not the units
            noun = _DOC_NOUN.search(text)
            text = text[:noun.start()] if noun else text
    if first and ":" in text:
        text = text[text.rfind(":") + 1:]   # "Bãi bỏ một số khoản tại một số điều của …: khoản 5 Điều 14, …": the list
    elif not first:
        cut = text.rfind(";") + 1 or max((m.end() for m in _ITEM_SEP.finditer(text)), default=0)
        text = text[cut:]
        if not _HAS_WORD.search(_QUOTED_SPAN.sub(" ", text).replace("⟩", " ")):
            return False            # the words of the unit before, quoted ("Khoản 2 “…” Điều 7")
    text = _GAP_ITEM_MARK.sub(" ", _UNREAD.sub(" ", text))
    return bool(_HAS_WORD.search((_ADD_GLUE if op == "added" else _REPEAL_GLUE).sub(" ", text).replace("⟩", " ")))


# The marker of a list item written on one line with the others ("Bãi bỏ: 1. Điều 5 …; 2. Điều 7 …", "a) …"): no residue.
_GAP_ITEM_MARK = re.compile(r"(?:(?<=^)|(?<=[\s:;.,]))(?:\d{1,3}(?:\.\d{1,3})*[.)]|[a-zđ]\))(?=\s|$)")


_TITLE_LEAD = re.compile(r"\s*+,?\s*+(?:(?i:của)\s+[^;:.⟨]{0,80}?)?\s*+,?\s*+(?:(?i:về(?:\s+việc)?|v/v)\s+)?")


_ITEM_OR_PLACE_END = re.compile(r"(?:[,;:.]|(?<!\w)(?i:và|hoặc|tại|ở|của|thuộc|trong|vào|gồm|bao\s+gồm|là|cả|đồng\s+thời|trừ|"
                                r"riêng|đối\s+với)(?!\w))"
                                r"\s*+(?:(?i:các|toàn\s+bộ|một\s+số|những)\s+)?$")


def _title_tail(text: str, start: int, end: int) -> bool:
    """Whether the words between a numbered document (ending at ``start``) and the unit at ``end`` are that document's
    description, so the unit is one its title names ("… Thông tư số X ngày … của Bộ trưởng Bộ Y quy định chi tiết Điều
    20 Nghị định số Z", "… số X … về sửa đổi, bổ sung Điều 2 Quy chế …"), not a new item of this text's list: no list
    separator, place word or verb of this text ends them ("…; Điều 7", "… và Điều 7", "… tại Điều 7")."""
    tail = text[start:end]
    if ";" in tail or ":" in tail or not _HAS_LETTER.search(tail):
        return False
    if _REFERENCE_END.search(tail):
        return True                 # "… về việc hướng dẫn … theo quy định tại Khoản 4, Điều 1 Luật …": a reference
    first = _VERB_RE.search(tail)
    if first is not None and _TITLE_LEAD.fullmatch(tail, 0, first.start()) and not _ITEM_OR_PLACE_END.search(
            tail, 0, first.start()) and not _OWN_VERB_LEAD.search(tail, 0, first.start()):
        # a verb right after the document's issuer is its title's ("… của Bộ Y bổ sung vào điểm a khoản 2 Điều 7 …"),
        # unless its own object ends before the unit, which then opens a new item ("… của Chính phủ … Luật sửa đổi,
        # bổ sung một số điều của Luật Z (…) và Điều 104 …")
        after = _ITEM_END.search(tail, first.end())
        return after is None or not _HAS_LETTER.search(tail, first.end(), after.start())
    if _ITEM_OR_PLACE_END.search(tail):
        return False
    verbs = list(_VERB_RE.finditer(tail))
    return not (verbs and not tail[verbs[-1].end():].strip())     # one ending them after other words is this text's


def _masked_title_list(text: str, start: int, end: int) -> bool:
    """After a numbered document whose title's verb and units are masked right after its issuer ("… số X ngày … của
    Chính phủ ⟨sửa đổi, bổ sung Điều 15 của Nghị định số Y⟩ … và Điều 30 của Nghị định số Z …"), whether the unit at
    ``end`` goes on that title's list (as :func:`_title_list`)."""
    tail = text[start:end]
    opening = tail.find("⟨")
    closing = tail.find("⟩", opening + 1) if opening >= 0 else -1
    if closing < 0 or not _TITLE_LEAD.fullmatch(tail, 0, opening):
        return False
    return _title_list(tail, closing + 1, len(tail))


def _title_list(text: str, start: int, end: int) -> bool:
    """After a unit a cited title names and the document it belongs to, whether the unit at ``end`` goes on that
    title's list ("… số X … sửa đổi, bổ sung Điều 15 của Nghị định số Y … và Điều 30 của Nghị định số Z …"): only the
    description of that document, with no separator, place word or verb of this text, stands before "và" or ","."""
    tail = text[start:end]
    return ";" not in tail and ":" not in tail and _ITEM_END.search(tail) is not None and _VERB_RE.search(tail) is None


_HAS_LETTER = re.compile(r"[^\W\d_]")
_ITEM_END = re.compile(r"(?:,|(?<!\w)(?i:và|hoặc)(?!\w))\s*+(?:(?i:các|toàn\s+bộ|một\s+số|những)\s+)?$")


def _title_verb(gap: str, verb: re.Match[str]) -> bool:
    """A verb right after a numbered document in ``gap``, with only that document's date and issuer between ("…
    Thông tư số X ngày … của Bộ Y sửa đổi, bổ sung một số điều của …"): words of that document's title; not one joined
    to this text's instruction ("… của Ủy ban nhân dân thành phố và huỷ bỏ điểm b …", "…, cụ thể bãi bỏ …")."""
    last = None
    for r in _DOC_NUM_RE.finditer(gap, 0, verb.start()):
        last = r
    return last is not None and bool(_TITLE_LEAD.fullmatch(gap, last.end(), verb.start())) and not (
        _OWN_VERB_LEAD.search(gap, last.end(), verb.start()))


# What joins a verb to this text's instruction after a document's issuer ("… và huỷ bỏ …", "…, cụ thể bãi bỏ …"); and
# a reference phrase ending a cited document's description ("… theo quy định tại"): the units after it are that title's.
_OWN_VERB_LEAD = re.compile(r"(?<!\w)(?i:và|hoặc|đồng\s+thời|cụ\s+thể|theo\s+đó)\s*$")
_REFERENCE_END = re.compile(r"(?<!\w)(?i:theo)\s+(?i:quy\s+định)(?:\s+(?i:tại|của))?\s*$")


class _UnitReader:
    """The state machine behind :func:`_parse_units`."""

    def __init__(self, op0: str | None, refs: list[_Ref] | None = None, narrowed0: bool = False):
        self.res = _Units()
        self.ref_ends = sorted(r.end for r in refs or () if r.target is not None and r.target.number)
        self.numbered = sorted((r for r in refs or () if r.target is not None and r.target.number), key=lambda r: r.end)
        self.title_owner: _Ref | None = None    # the cited document whose title the units read last belong to
        self.in_title = False               # the last units read were objects of a cited document's title
        self.title_level = 0                # ... the level of the last one ("khoản 1, 2 Điều 1": the article too)
        self.op = _NARROWED if narrowed0 and op0 == "amended" else op0
        self.marker: str | None = None      # "wording" | "part"
        self.item_residue = False           # ... "part" set by a residue that qualifies one list item only
        self.closed = False                 # the verb's sentence has ended: no unit is its object until a new verb
        self.seg_new = False                # this verb's segment named a new (added) unit
        self.anchor = False                 # inside the place of an addition ("vào sau khoản 2 Điều 1")
        self.place_first = False            # "Bổ sung vào <place> <new units>"
        self.place: dict[str, str] = {}
        self.after_place = 0
        self.pending: list[tuple[str | None, str | None, str, bool]] = []   # (clause, point, op, is_anchor)
        self.points: list[tuple[str, str, bool]] = []                      # (point, op, is_anchor)
        self.last_level = 0
        self.replacing = False              # the verb replaces units ("Thay Điều 9 …", "Thay thế khoản 2 Điều 5 …")
        self.by = False                     # ... and "bằng" has introduced the new content
        self.replaced: set[str] = set()     # the articles it replaces
        self.seg = 0                        # the first unit of the current verb's segment
        self.excepting = False              # after "trừ": the units named are exceptions, not changes
        self.lower_end = -1                 # the end of the last clause or point read (a dangling one's place)
        self.art_run = 0                    # articles in the run of article tokens just read ("Điều 12, 13 và 15")
        self.excepted: set[str] = set()     # ... the articles they belong to
        self.seg_end = 0                    # the end of the units the exception narrows
        self.of_list = False                # the article token is "của (các) Điều …" / "các Điều 6, 7"
        self.dist: list[tuple[str | None, str | None, str]] | None = None   # lower units shared by such a list
        self.glue = False                   # the gap before the token only joins a list ("," / "và")
        self.part_next = False              # a section named right before ("Mục VII Điều 1"): a part of the unit
        self.unread: int | None = None      # the level of lower units read in no notation, waiting for a unit above
        self.struct: list[tuple[str, int, bool]] = []   # chapters or sections whose role the next token tells
        self.prev = ""                      # the previous token's kind ("loc": a chapter or section locating units)

    def emit(self, art: str, clause: str | None, point: str | None, op: str, end: int) -> None:
        op, narrowed = _op_of(op)
        self.res.units.append(_Unit(art, clause, point, op, end, narrowed=narrowed))

    def flush_place(self, rest: str, end: int) -> None:
        """Close a place-first addition ("Bổ sung vào <place> <new units>"): the new units take the place's article
        and clause; with none, the place itself is the changed unit ("Bổ sung vào cuối khoản 2 Điều 7 đoạn sau").
        A place without an article waits for the parent's ("Bổ sung vào khoản 2 nội dung sau")."""
        place, self.place = self.place, {}
        if not (self.place_first and place):
            self.place_first, self.after_place = False, 0
            return
        news = [(clause, point, op) for clause, point, op, anchor in self.pending if not anchor]
        news += [(place.get("cl"), point, op) for point, op, anchor in self.points if not anchor]
        if not news and not self.after_place:
            op = "wording" if self.marker == "wording" or _PHRASE_MARK.search(rest) else "amended"
            news = [(place.get("cl"), place.get("pt"), op)]
        self.pending.clear()
        self.points.clear()
        if place.get("art"):
            for clause, point, op in news:
                self.emit(place["art"], clause, point, op, end)
        else:
            self.pending.extend((clause, point, op, False) for clause, point, op in news)
        self.place_first, self.after_place = False, 0

    def read(self, text: str) -> None:
        pos = 0
        first = True                        # the next unit opens its verb's object
        for m in _TOKEN_RE.finditer(text):
            gap = text[pos:m.start()]
            i = bisect.bisect_right(self.ref_ends, m.start())
            ref_end = self.ref_ends[i - 1] if i else -1
            level = _LEVEL.get(m.lastgroup or "", 0)
            fresh = ref_end >= pos and bool(_TITLE_OBJECT.fullmatch(text, ref_end, m.start()) or _title_tail(
                text, ref_end, m.start()) or _masked_title_list(text, ref_end, m.start()) and not self.later_doc(
                ref_end, m.start()))
            if fresh or self.in_title and (
                    _LIST_GLUE.fullmatch(gap) or level > self.title_level and (
                        _PHRASE_GLUE.match(gap) or self.title_level == 0 and _TITLE_PLACE_GLUE.match(gap)) or (
                        self.title_level > 0 and _title_list(text, pos, m.start()) and not (
                            self.title_owner is not None and self.later_doc(self.title_owner.end, m.start())))):
                # what a cited document's title says about units, not this text's change ("… số 19/2031/QĐ-UBND về sửa
                # đổi, bổ sung Điều 2, Điều 3 …"); the instruction's own verb before that document still counts
                verbs = list(_VERB_RE.finditer(text, pos, max(pos, ref_end))) if ref_end >= pos else []
                if verbs:
                    self.op = _verb_op(verbs[-1].group("v"))
                    self.marker, self.seg_new, self.anchor = None, False, False
                if fresh:
                    self.title_owner = next((r for r in self.numbered if r.end == ref_end), None)
                self.in_title, self.title_level = True, level
                pos = _token_values(m, text)[2]
                continue
            after_title, self.in_title = self.in_title, False
            # (read with the token in sight: a verb may need to see its object, "Thay Điều 9 …"; a verb of a cited
            # document's title is none: "… Thông tư số X ngày … sửa đổi, bổ sung một số điều của …; Điều 7 …")
            verbs = [v for v in _VERB_RE.finditer(text[pos:m.end()]) if v.end() <= len(gap) and not _title_verb(gap, v)]
            if verbs:
                self.flush_place(gap[:verbs[-1].start()], m.start())
                self.op = _verb_op(verbs[-1].group("v"))
                self.marker, self.seg_new, self.anchor, self.item_residue = None, False, False, False
                self.replacing = bool(_REPLACING.fullmatch(" ".join(verbs[-1].group("v").split()))) and not (
                    _PHRASE_MARK.search(gap[verbs[-1].end():]) or "⟨" in gap[verbs[-1].end():])
                self.by, self.replaced = False, set()
                self.end_exception()
                self.seg = len(self.res.units)
                gap_after = gap[verbs[-1].end():]
                first, self.unread, self.closed = True, None, False
            else:
                gap_after = gap
                if not self.closed and self.res.units and self.prev not in ("sec", "chap", "loc-sec", "loc-chap") and (
                        _sentence_end(text, pos, m.start())):
                    self.closed = True      # the verb's sentence ended: units after it, with no verb of their own,
            if self.closed:                 # are references ("Bãi bỏ Điều 3, Điều 11. Mức hỗ trợ … thực hiện theo quy
                pos = _token_values(m, text)[2]     # định tại các Điều 82, Điều 83 Thông tư số …")
                continue
            if not self.excepting and _restriction(gap_after + m.group(0)):   # (with the token: "trừ khoản 2 …")
                self.excepting, self.excepted, self.seg_end = True, set(), len(self.res.units)
            if self.excepting:              # "…, trừ khoản 2 Điều 6": an exception, not a change
                kind, values, end = _token_values(m, text)
                if kind == "art":
                    self.excepted.update(values)
                pos = end
                continue
            if self.replacing and self.replaced:
                if _BY_WORD.search(gap_after):
                    self.by = True
                elif self.by and _BY_PLACE.search(gap_after):
                    self.by = False
                if self.by:             # "… bằng Điều 9 mới", "… bằng các Điều 30a, 30b": the new content; only
                    kind, values, end = _token_values(m, text)   # new articles of the replaced one's number are added
                    pos = end
                    bases = {_int(r) for r in self.replaced}
                    new = [v for v in values if v not in self.replaced and _int(v) in bases] if kind == "art" else []
                    if new:
                        self.token(kind, new, "added", end)
                    continue
            kind, values, end = _token_values(m, text)
            level = _LEVEL.get(kind, 0)
            expanded = self.struct_role(kind, gap_after, end, m.group(0))
            # the gap opens the verb's object, unless the units before it were a cited title's: its words go on there
            # ("Bãi bỏ Thông tư số X … ban hành Danh mục thuốc …; Điều 3 Thông tư số Y …"), so only the words after the
            # last item separator qualify the unit
            opens = first and not (after_title and not verbs)
            same_phrase = bool(self.last_level) and level > self.last_level and bool(_PHRASE_GLUE.match(gap))
            if self.anchor and not same_phrase:
                self.anchor = False
            if self.item_residue and ";" in gap:
                self.marker, self.item_residue = None, False    # a new list item: the last one's residue ends there
            marks = _marker_text(gap_after)
            seen = marks + m.group(0)       # (with the token: "một phần Điều 5" is a part of Điều 5)
            if _PHRASE_MARK.search(seen):
                self.marker = "wording"
            elif self.marker is None and (_PART_MARK.search(marks) or _PART_MARK.search(seen) or _content_part(marks)):
                self.marker = "part"
            elif self.marker is None and self.op in ("repealed", "added") and not _NAME_MARK.search(gap) and not expanded and (
                    _residue(gap_after, opens, self.op)):
                self.marker, self.item_residue = "part", not opens
            if kind in ("art", "cl", "pt"):
                self.unread_in(gap_after if first else gap)
            if self.op == "added" and self.marker is None:
                if self.seg_new and (_VAO.search(gap_after) or _AFTER.search(gap_after)):
                    self.anchor = True      # "Bổ sung khoản 2a (vào) sau khoản 2 Điều 1": the place, not a change
                elif not self.seg_new and not self.place_first and _VAO.search(gap_after):
                    self.anchor, self.place_first, self.place = True, True, {}
            uop = self.op or "?"
            if self.marker == "wording" or _NAME_MARK.search(gap):
                uop = "wording"
            elif self.marker == "part" and self.op in ("added", "repealed"):
                uop = _narrowed(self.op)
            if kind == "pt" and m.group("sub") and uop in ("repealed", "added"):
                uop = _narrowed(uop)        # "điểm b.5": point b changes only in part
            if self.part_next and kind in ("art", "cl", "pt") and uop in ("repealed", "added") and len(gap.strip(" ,")) <= 4:
                uop = _narrowed(uop)        # "Mục VII Điều 1", "điểm 2.2 khoản 3", "Mục 3 điểm d": a section of the unit
            whole_too = False
            if self.unread is not None and kind in ("art", "cl", "pt") and level > self.unread:
                # the smallest unit read in full above lower units the reader could not read: the one changed
                whole_too = kind == "art" and bool(self.pending or self.points) or kind == "cl" and bool(self.points)
                if not whole_too and uop in ("repealed", "added"):
                    uop = _narrowed(uop)
                self.unread = None
            self.part_next = False
            self.of_list = kind == "art" and bool(_OF_LIST.search(gap) or _PLURAL.match(m.group(0)))
            self.glue = bool(_JOIN.fullmatch(gap))
            pos = end
            self.last_level = level
            first = first and kind not in ("art", "cl", "pt")
            if self.replacing and kind == "art":
                self.replaced.update(values)
            self.token(kind, values, uop, end, whole_too)
        if self.struct:
            self.res.objects.append(self.struct[0][:2])
            self.struct = []
        self.flush_place(text[pos:], len(text))
        self.end_exception()
        tail = text[pos:]
        if _restriction(tail, scope=True) or _TAIL_SCOPE.match(tail):
            self.narrow(self.seg, len(self.res.units))  # "Bãi bỏ khoản 2 Điều 5 … đối với các quy định về …": a part
        levels = _unread_levels(_marker_text(tail)) if not first and self.op in ("repealed", "added") else []
        if self.unread is not None or levels:
            lv = max([*levels, -1 if self.unread is None else self.unread])
            if lv >= 2:
                self.points.clear()         # "Bỏ điểm b Khoản 12.1": the point is the unread clause's
            if lv >= 3:
                self.pending.clear()
            if self.pending or self.points or not self.res.units[self.seg:]:
                self.res.unread_tail = self.op
            self.narrow(self.seg, len(self.res.units))  # "Bãi bỏ Điều 4 Khoản 3,4": what of Điều 4 goes is not read
        self.res.dangling = [(c, p, pop) for c, p, pop, anchor in self.pending if not anchor]
        self.res.dangling_end = self.lower_end
        self.res.dangling += [(None, p, pop) for p, pop, anchor in self.points if not anchor]

    def later_doc(self, owner_end: int, at: int) -> bool:
        """Whether the document the unit at ``at`` belongs to (the next one named) was issued after the cited document
        ending at ``owner_end``: that document's title cannot name it ("… Nghị quyết số X/2013 … về sửa đổi khoản 1
        Điều 1 Nghị quyết số Y/2011 … và khoản 2 Điều 1 Nghị quyết số Z/2015 …": Z's unit is an item of this text)."""
        owner = next((r for r in self.numbered if r.end == owner_end), None)
        unit_doc = next((r for r in self.numbered if r.start >= at), None)
        if owner is None or unit_doc is None or owner.target is None or unit_doc.target is None:
            return False
        a, b = owner.target.issue_date, unit_doc.target.issue_date
        return bool(a and b and b > a)

    def unread_in(self, gap: str) -> None:
        """Lower units in a notation the reader does not read ("khoản III", "khoản 2.3.1", "Khoản 3,4", "khoản l",
        "tiết g"), or a list going on with numbers it does not read ("khoản 1, 2, 3,4, 5"): what they hold can only be
        placed on the next unit read in full above them, which is then the one changed (amended); the lower units read
        before them that they contain are dropped."""
        levels = _unread_levels(gap)
        if self.last_level and _UNREAD_MORE.match(gap):
            levels.append(self.last_level)
        if not levels:
            return
        lv = max(levels)
        if lv >= 2:
            self.points.clear()             # points read before an unread clause are that clause's
        if lv >= 3:
            self.pending.clear()
        self.unread = lv if self.unread is None else max(self.unread, lv)

    def struct_role(self, kind: str, gap: str, end: int, token: str = "") -> bool:
        """A chapter or section is a locator of the units before it ("Điều 17 Chương V", "Điều 20 Mục 2 Chương IV"), a
        part of the unit after it ("Mục VII Điều 1", "tiết 3.2.2, điểm 3.2, khoản 3", "Điểm 4, Khoản III, Điều 1"), the
        container of the units it lists ("Chương IIIa gồm Điều 8a, 8b"), the place of an addition ("… vào Chương III")
        or a name ("tên Chương II"); or else an object of the verb's own, which records a reason (ADJ-3). A path of them
        ("Mục 2 Chương IV") is one object: its first. True when the unit is one the container is made of (its gap is
        the container's title, no residue)."""
        bare = _UNREAD_MORE.sub(" ", _UNREAD.sub(" ", gap))
        if self.struct:
            # a small section ("điểm 2.2", "tiết 3.1.1": inside a clause) goes on in a list or a place ("tiết 2.2 và
            # tiết 2.5, khoản 2", "Điểm 2.12 vào Khoản 2"); a large one ("Mục 2") only in a path
            small = self.struct[-1][2]
            glued = bool(_PATH_GLUE.match(bare) or small and _WIDE_GLUE.match(bare))
            if kind in ("sec", "chap") and glued and not (kind == "chap" and self.struct[-1][0] == "chap"):
                self.struct.append((kind, end, kind == "sec" and bool(_SMALL_SEC.match(token))))
                self.prev = kind            # "Mục 2 Chương IV", "tiết 3.2.2, điểm 3.2": one path
                return False
            expands = kind in ("art", "cl", "pt") and bool(_EXPANDS.match(bare) or _RANGE_TOKEN.match(token) and (
                _RANGE_EXPANDS.match(bare)))
            if not (kind in ("art", "cl", "pt") and (self.struct[0][0] == "sec" and glued or expands)):
                self.res.objects.append(self.struct[0][:2])
            self.struct = []
            if expands:
                self.prev = kind
                return True
        if kind in ("sec", "chap"):
            # after a comma, a chapter that follows a locator chapter ("Mục 3 Chương II, Chương VI"), or a chapter or
            # a large section that follows a list of articles ("Điều 12, 13 và 15, Chương VI của …", "Điều 12, Điều
            # 13, Mục 2 …"), is an object of its own and records its reason (ADJ-2, ADJ-3); after one unit it locates
            # it ("Khoản 11, Điều 3, Chương II", "Điều 6, Chương II và Điều 10, Chương III"). (PT masks a locator
            # written without a comma before this reader sees it: "Điều 12 … 15 Mục 3 Chương II, Chương VI" reads as
            # the list, a comma, Chương VI.)
            listed = "," in gap and (kind == "chap" and self.prev == "loc-chap" or self.art_run >= 2 and (
                kind == "chap" or not _SMALL_SEC.match(token)))
            if self.prev in ("art", "cl", "pt", "loc-sec", "loc-chap") and _PATH_GLUE.match(gap) and not listed or (
                    self.op == "added" and _PLACE_WORD_END.search(gap)) or _NAME_MARK.search(gap):
                self.prev = "loc-" + kind   # it locates the units before it, the place of an addition, or a name
                return False
            self.struct = [(kind, end, kind == "sec" and bool(_SMALL_SEC.match(token)))]
        self.prev = kind
        return False

    def end_exception(self) -> None:
        """After an exception: the repeals it narrows keep a part (those of the articles it names, else all of them)."""
        if self.excepting:
            self.narrow(self.seg, self.seg_end, self.excepted)
            self.excepting = False

    def narrow(self, start: int, stop: int, arts: set[str] | None = None) -> None:
        """Repeals among units[start:stop] (of ``arts`` when given) keep a part: amended, never repealed."""
        for u in self.res.units[start:stop]:
            if u.op == "repealed" and (not arts or u.art in arts):
                u.op, u.narrowed = "amended", True
        self.pending = [(c, p, _narrowed(op) if op == "repealed" else op, a) for c, p, op, a in self.pending]
        self.points = [(p, _narrowed(op) if op == "repealed" else op, a) for p, op, a in self.points]

    def token(self, kind: str, values: list[str], uop: str, end: int, whole_too: bool = False) -> None:
        self.art_run = self.art_run + len(values) if kind == "art" else 0
        if kind == "this":
            self.pending.clear()
            self.points.clear()
            self.res.flags.add("self")
            return
        if kind in ("sec", "chap", "annex"):
            self.res.flags.add(kind)
            self.part_next = kind == "sec"
            self.dist = None
            return
        if not values:
            return
        if self.anchor and self.place_first:
            self.place[{"pt": "pt", "cl": "cl", "art": "art"}[kind]] = values[0]
            return
        if kind in ("pt", "cl"):
            self.dist = None
            self.lower_end = end
        if kind == "pt":
            self.points.extend((p, uop, self.anchor) for p in values)
        elif kind == "cl":
            for i, c in enumerate(values):
                if i == 0 and self.points:
                    for p, pop, panchor in self.points:
                        self.pending.append((c, p, pop, panchor))  # a new point takes its place's clause
                    self.points.clear()
                    if whole_too:           # ... and what the clause holds that was not read ("Bổ sung điểm ê, điểm g
                        self.pending.append((c, None, _narrowed(uop), False))   # vào sau điểm e khoản 11 Điều 6")
                    continue
                self.pending.append((c, None, uop, self.anchor))
        else:
            if self.pending or self.points:     # lower units waiting for their article: theirs ("khoản 1 Điều 5"), or
                lower = [(c, p, op) for c, p, op, anchor in self.pending if not anchor]  # every article of "của (các)
                lower += [(None, p, op) for p, op, anchor in self.points if not anchor]  # Điều 6, 7, 9 và Điều 12"
                spread = values if self.of_list else values[:1]
                for a in spread:
                    for clause, point, pop in lower:
                        self.emit(a, clause, point, pop, end)
                    if whole_too and uop in ("repealed", "added", _NARROWED, "amended"):
                        self.emit(a, None, None, _narrowed(uop), end)   # ... and what it holds that was not read
                self.pending.clear()
                self.points.clear()
                self.dist = lower if self.of_list else None
                values = values[len(spread):]
            elif self.dist is not None and self.glue:
                for a in values:                # "… khoản 4 của Điều 5 và Điều 8": the same lower units of Điều 8
                    for clause, point, pop in self.dist:
                        self.emit(a, clause, point, pop, end)
                values = []
            else:
                self.dist = None
            for a in values:
                if not self.anchor:
                    self.emit(a, None, None, uop, end)
                    if self.place_first:
                        self.after_place += 1
        if uop == "added" and not self.anchor:
            self.seg_new = True


def _narrowed(op: str) -> str:
    """A repeal or an addition the reader cannot confirm in full: ``amended`` (a narrowed repeal keeps the mark)."""
    return _NARROWED if op in ("repealed", _NARROWED) else "amended" if op == "added" else op


_PLACE_END = re.compile(r"(?<!\w)(?i:tại|ở|của|thuộc|trong)\s*$")


def _marker_text(gap: str) -> str:
    """The words of a gap that may qualify the units after it. A document numbered in the gap closes the units before
    it, and the words after it are its title ("… Nghị định số 32/2031/NĐ-CP … quy định về phân định … và Điều 34 …"),
    unless they end by placing the next units ("…; nội dung về phí tại Điều 7")."""
    refs = list(_DOC_NUM_RE.finditer(gap))
    if not refs:
        return gap
    tail = gap[refs[-1].end():]
    return gap[:refs[0].start()] + (tail if _PLACE_END.search(tail) else "")


def _parse_units(text: str, refs: list[_Ref], op0: str | None, narrowed0: bool = False) -> _Units:
    """The units an instruction's text (quotes and parentheses masked) changes, each with its operation.

    Lower units wait for the article that follows them ("khoản 1; điểm c khoản 2 Điều 12"); points wait for their
    clause. A verb sets the operation of what follows it; "cụm từ"/"từ"/"dấu" make it ``wording``, "đoạn"/"câu" an
    ``amended`` unit. In an addition, the units of the place ("vào sau khoản 2 Điều 1") are not changes. A repeal or
    an addition whose object holds more than units read in full is ``amended`` (D12, see ``_residue``).
    ``narrowed0``: the inherited ``op0`` "amended" is a parent's narrowed repeal.
    """
    reader = _UnitReader(op0, refs, narrowed0)
    reader.read(text)
    _bind(reader.res, text, sorted(refs + _owner_refs(text), key=lambda r: r.start))
    return reader.res


_ISSUED_WITH_END = re.compile(r"(?<!\w)(?:(?i:được)\s+)?(?:(?i:ban\s+hành)\s+)?(?i:kèm\s+theo)\s*$")


def _named_in_regulation(text: str, ref: _Ref, refs: list[_Ref]) -> bool:
    """A document named without a number inside a regulation's name that runs on to "(ban hành) kèm theo" and a
    numbered document ("Quy định … của Luật Nhà ở trên địa bàn tỉnh … ban hành kèm theo Quyết định số …"): a word of the
    name, never the units' document."""
    if ref.target is None or ref.target.number:
        return False
    after = next((r for r in refs if r.start >= ref.end and r.target is not None and r.target.number), None)
    if after is None:
        return False
    between = text[ref.end:after.start]
    return len(between) <= 400 and ";" not in between and bool(_ISSUED_WITH_END.search(between)) and not any(
        t.lastgroup in _NUMBERED for t in _TOKEN_RE.finditer(between))


def _bind(res: _Units, text: str, refs: list[_Ref]) -> None:
    """A document named right after units is theirs ("khoản 2 Điều 5 Nghị định số …", "Điều 5 của Luật này",
    "Điều 3 Quy chế … ban hành kèm theo Quyết định số …"); history notes and the acting text drop them, and so does
    a technical regulation named right after them ("Điều 5; điểm 7.1 Điều 7 QCVN …": its own numbering)."""
    units = res.units               # in text order: their ends never decrease
    start = 0
    for ref in refs:
        stop = start
        while stop < len(units) and units[stop].end <= ref.start:
            stop += 1
        group = units[start:stop]
        if ref.foreign and group:   # an annex or a regulation owns the units of its own "tại …" phrase only
            places = [m.end() for m in _PLACE_WORD.finditer(text, 0, ref.start)]
            if places:
                group = [u for u in group if u.end > places[-1]]
        gap = text[group[-1].end:ref.start] if group else ""
        attached = bool(group) and not ref.foreign and bool(_BIND_ATTACHED.match(gap))
        if attached and _named_in_regulation(text, ref, refs):
            continue                # "Điều 6 của Quy định … của Luật Nhà ở … ban hành kèm theo Quyết định số Y": the
                                    # law is a word of the regulation's name; its units are Y's (FIX4-PT-1)
        if group and (_BIND_GAP.match(gap) or attached):
            for u in group:
                if ref.target is None or ref.history:
                    u.dropped = True
                else:
                    u.target, u.explicit, u.attached = ref.target, True, attached or ref.issues   # (AO-8, PT)
            if ref.foreign:
                res.flags.add(ref.foreign)
        if group:                   # (a filtered group keeps the last units, so it ends where the whole one does)
            start = stop


# --- instructions ----------------------------------------------------------------------------------------------
# (an old-style item is numbered with a dash glued to its number: "1- Nghị định này …", "2- Khoản c …")
_MARKER = re.compile(r"^(?:(?P<item>\d{1,3}(?=\s*[.)/])|\d{1,2}(?=-\s+[" + _UPPER + r"]))(?:\s*[.)/]|-)|(?P<sub>[a-zđ])\d?\s*[)/]|"
                     r"(?P<dash>[-–+•*]))\s*")
_LEAD = (r"^(?:(?i:kể\s+)?(?i:từ)\s+(?i:ngày)\s*\d{1,2}\s*(?:(?i:tháng)\s*\d{1,2}\s*(?i:năm)\s*\d{4}|[/.\-]\s*\d{1,2}\s*"
         r"[/.\-]\s*\d{4})\s*,\s*)?(?:(?i:nay)\s+)?(?:(?i:" + _TYPE_ALT + r"|văn\s+bản)\s+(?i:này)\s+)?")
_LEAD_VERB = re.compile(_LEAD + r"(?i:sửa\s+đổi|sửa\s+lại|bổ\s+sung|bãi\s+bỏ|hủy\s+bỏ|huỷ\s+bỏ|thay\s+thế|"
                        r"đính\s+chính|bỏ|thay(?=\s+(?:các\s+)?(?:cụm\s+)?từ(?!\w))|" + _THAY_DOI_WORDS + "|" + _THAY_UNIT
                        + "|" + _HUY_UNIT + r")(?!\w)")
_UNIT_LEAD = re.compile(r"^(?i:(?:tên|tiêu\s+đề)(?:\s+gọi)?(?:\s+của)?\s+)?"
                        r"(?:(?i:đoạn|câu|tiết|gạch\s+đầu\s+dòng|dòng)(?!\w)[^,;:⟨]{0,40}?\s+(?:(?i:của|tại|thuộc)\s+)?)?"
                        r"(?:(?i:các|một\s+số)\s+)?"
                        r"(?:(?i:điều|khoản)\s+\d|(?i:điểm)\s+(?:[a-zđ]\d?|" + _UPPER_POINT + r")(?!\w)|"
                        r"(?i:khoản)\s+[abcdđeghkmnopqrstuy](?![\w/)])|(?i:chương|mục|phần)\s+(?:[IVXLC]+|\d)"
                        r"|(?i:phụ\s+lục)(?!\w)|(?i:mẫu)\s+(?:(?i:số)\s+)?[\dA-Z]|(?i:các|một\s+số)\s+(?i:điều|khoản|điểm)(?!\w))")
_PASSIVE = re.compile(r"(?<!\w)(?P<v>(?i:(?:được|bị)\s+(?:sửa\s+đổi\s*,?\s*(?:và\s+)?bổ\s+sung|sửa\s+đổi|sửa\s+lại|"
                      r"bổ\s+sung|thay\s+thế|bãi\s+bỏ|hủy\s+bỏ|huỷ\s+bỏ|thay\s+bằng|viết\s+lại)|(?<!(?i:ngày)\s)(?:hết|không\s+còn)"
                      r"\s+hiệu\s+lực))(?!\w)")    # "từ ngày hết hiệu lực" is a date, not an expiry
_EXPIRY_INTRO = re.compile(r"(?<!\w)(?<!(?i:ngày)\s)(?i:hết\s+hiệu\s+lực|bị\s+bãi\s+bỏ|được\s+bãi\s+bỏ)(?:\s+(?i:thi\s+hành))?"
                           r"[^:;.]{0,80}:\s*$")
_PASSIVE_HISTORY = re.compile(r"^\s*,?\s*(?:(?i:bổ\s+sung)\s*)?(?:(?i:một\s+số\s+điều)\s+)?(?i:tại|bởi|theo)(?!\w)")
_LEAD_VERBS = (r"(?i:sửa\s+đổi|bổ\s+sung|bãi\s+bỏ|hủy\s+bỏ|huỷ\s+bỏ|thay\s+thế|bỏ)"
               r"(?:\s*,?\s*(?:(?i:và)\s+)?(?i:sửa\s+đổi|bổ\s+sung|bãi\s+bỏ|hủy\s+bỏ|huỷ\s+bỏ|thay\s+thế|bỏ))*")
# Outside amending articles a line is an instruction only when its verb takes a unit, words or provisions.
_STRONG_LEAD = re.compile(_LEAD + _LEAD_VERBS + r"\s+(?i:(?:các|một\s+số|toàn\s+bộ)\s+)?(?i:điều\s+\d|khoản\s+\d|"
                          r"điểm\s+[a-zđ]|cụm\s+từ|từ\s+⟨|quy\s+định|điều|khoản|điểm|nội\s+dung|"
                          r"chương\s+(?:[ivxlc]+|\d)|mục\s+(?:[ivxlc]+|\d)|phần\s+(?:thứ|[ivxlc]+|\d))")
# A verb that introduces a list ("Bãi bỏ:", "Bãi bỏ các Thông tư sau:").
_LIST_INTRO = re.compile(_LEAD + _LEAD_VERBS + r"(?:\s+[^:;]{0,150}?)?\s*:\s*$")
_NHU_SAU = re.compile(r"(?i:như\s+sau|sau\s+đây)\s*:?")
_INTRO_END = re.compile(r"(?:(?i:như\s+sau|sau\s+đây|sau)\s*:?|:)\s*$")
_INTRO_GAP = re.compile(r"(?:(?<!\w)(?i:của|tại|trong|thuộc|một\s+phần)|^)\s*$")
_EFFECT_HEADING = re.compile(r"(?i:hiệu\s+lực|thi\s+hành|chuyển\s+tiếp|tổ\s+chức\s+thực\s+hiện|trách\s+nhiệm\s+thực\s+hiện"
                             r"|điều\s+khoản\s+cuối)")
_HEADING_VERB = (r"(?i:sửa\s+đổi|sửa\s+lại|bổ\s+sung|bãi\s+bỏ|hủy\s+bỏ|huỷ\s+bỏ|thay\s+thế|đính\s+chính|bỏ)"
                 r"(?:\s+(?i:lại|thêm))?")
_HEADING_OBJECT = (r"(?:(?i:một\s+số|các|toàn\s+bộ|một\s+phần|tên)\s+){0,2}(?:(?i:điều|khoản|điểm|cụm\s+từ|từ|chương|mục|phần|"
                   r"phụ\s+lục|mẫu|biểu|quy\s+định|nội\s+dung|tên|tiêu\s+đề|văn\s+bản|danh\s+mục|quy\s+chế|quy\s+chuẩn|"
                   r"điều\s+lệ|chế\s+độ)(?!\w)|(?:Hiến pháp|Bộ luật|Luật|Pháp lệnh|Nghị quyết|Nghị định|Thông tư|"
                   r"Quyết định|Chỉ thị|Lệnh|HIẾN PHÁP|BỘ LUẬT|LUẬT|PHÁP LỆNH|NGHỊ QUYẾT|NGHỊ ĐỊNH|THÔNG TƯ|QUYẾT ĐỊNH|"
                   r"CHỈ THỊ)(?!\w)|(?i:" + _TYPE_ALT + r")\s+(?i:số)(?!\w)|\d)")
_AMEND_HEADING = re.compile(_LEAD + r"(?:" + _HEADING_VERB + r")(?:\s*,?\s*(?:(?i:và)\s+)?" + _HEADING_VERB + r")*\s*,?\s+"
                            + _HEADING_OBJECT + r"|^(?i:(?:những\s+|các\s+)?(?:nội\s+dung|quy\s+định)\s+(?:được\s+)?"
                            r"(?:sửa\s+đổi|bổ\s+sung))")
_AMEND_PHRASE = re.compile(r"(?<!\w)(?i:sửa\s+đổi\s*,?\s*(?:và\s+)?bổ\s+sung|sửa\s+đổi|bổ\s+sung|bãi\s+bỏ|hủy\s+bỏ|huỷ\s+bỏ|"
                           r"thay\s+thế|đính\s+chính)(?!\w)")
_HISTORY_VERB = re.compile(r"(?<!\w)(?i:được|đã)\s*$")
_HISTORY_AFTER = re.compile(r"^\s*(?i:một\s+số\s+điều\s+)?(?i:bởi|theo)(?!\w)")


@dataclass
class _Instr:
    level: int                      # 0 heading, 1 numbered or unmarked, 2 lettered, 3 dash
    text: str                       # the line without its marker
    acting_article: str | None
    item: str | None
    sub: str | None
    target: TargetRef | None        # the article's target (heading's, else chapter's, else title's)
    parent: _Instr | None = None
    children: list[_Instr] = field(default_factory=list)
    inherit_op: str | None = None   # a bare unit list under a repeal or wording parent
    inherit_narrowed: bool = False  # ... the parent's repeal is narrowed ("Bãi bỏ một số nội dung tại các điều sau:")
    explicit_only: bool = False     # outside an amending article: counts only with a document named
    units: _Units | None = None
    active: str = ""
    has_text: bool = False          # introduced its own new text, so it has no sub-instructions
    own_date: str | None = None     # a date the instruction gives itself ("… hết hiệu lực kể từ ngày …")
    unrecognized: bool = False      # a line with a verb and a unit that is no instruction the reader knows
    attached: bool = False          # ``target`` names a regulation issued with that document, not the document
    renumber_note: str | None = None    # a renumbering written as the instruction's last sentence, cut from its units
    place: str | None = None        # the article an item opens with as a place ("2. Điều 12. Tên, bãi bỏ điểm b …")
    cut: int = 0                    # ... where the instruction proper starts in ``text``
    opaque: bool = False            # a numbered item the reader does not know, kept only for the structure


# The verb right after the units in older drafting ("Khoản 1 Điều 23 sửa đổi, bổ sung như sau:", "Điều 3 bổ sung khoản 6
# như sau:"): followed by its new text ("như sau", ":", or the end of an instruction cut before it), "thành" or the unit
# it adds.
_BARE_ACTIVE = re.compile(r"(?<!\w)(?P<v>(?i:sửa\s+đổi\s*,?\s*(?:và\s+)?bổ\s+sung|sửa\s+đổi|sửa\s+lại|bổ\s+sung|bãi\s+bỏ|"
                          r"thay\s+thế))(?=\s*(?:(?i:như\s+sau|thành)(?!\w)|:|$|(?:(?i:thêm|các)\s+)?(?:(?i:điều|khoản)\s+\d|"
                          r"(?i:điểm)\s+[a-zđ]\d?(?!\w))))")
_BARE_PREFIX = re.compile(r"^[^;:.⟨]{0,150}$")
_PREFIX_GLUE = frozenset(("và", "hoặc", "của", "tại", "các", "số", "thuộc", "trong"))


def _bare_active(text: str) -> re.Match[str] | None:
    """The verb of "<units> <verb> như sau", when only units (and a document or regulation naming them) stand before
    it."""
    m = _BARE_ACTIVE.search(text)
    if m is None or not _BARE_PREFIX.match(text[:m.start()]) or _GUARD_VERB.search(text, 0, m.start()):
        return None
    words = [w for w in re.findall(r"[^\W\d_]+", _TOKEN_RE.sub(" ", text[:m.start()])) if w.lower() not in _PREFIX_GLUE]
    return m if len(words) <= 3 else None   # units and a short name ("Điều 3, Quy chế"), not a sentence about them


def _passive(text: str) -> re.Match[str] | None:
    """The first passive instruction verb ("được sửa đổi", "bị bãi bỏ", "hết hiệu lực"), skipping past amendments
    named in passing ("đã được sửa đổi, bổ sung tại khoản 6 Điều 1 Nghị định số …")."""
    for m in _PASSIVE.finditer(text):
        if re.search(r"(?<!\w)(?i:đã)\s*$", text[max(0, m.start() - 4):m.start()]):
            continue
        if _PASSIVE_HISTORY.match(text[m.end():m.end() + 40]):
            continue
        return m
    return None


def _next_letter(letter: str | None) -> str | None:
    if letter is None:
        return "a"
    return _ALPHABET[_ALPHABET.index(letter) + 1] if letter in _ALPHABET[:-1] else None


def _instruction_text(text: str) -> str:
    """The instruction itself: quotes masked; cut before the new text ("… như sau: “…")."""
    masked = _mask_quotes(text)
    m = _NHU_SAU.search(masked)
    return masked[:m.start()] if m else masked


def _passive_to_active(text: str) -> str:
    """"Khoản 2 Điều 5 được sửa đổi như sau" -> "Sửa đổi khoản 2 Điều 5"; "Điều 5 được bổ sung khoản 3" ->
    "Bổ sung khoản 3 vào Điều 5"; "<units> hết hiệu lực" -> "Bãi bỏ <units>"; the older "Điều 5 sửa đổi như sau" and
    "Điều 3 bổ sung khoản 6 như sau" alike. Active text is returned as is."""
    if _LEAD_VERB.match(text.lstrip()):
        return text
    m = _passive(text)
    if not m and _UNIT_LEAD.match(text.lstrip()):
        bare = _bare_active(text)
        if bare is not None:
            units, rest = text[:bare.start()], text[bare.end():]
            verb = " ".join(bare.group("v").lower().split())
            if verb in ("bãi bỏ",):
                return f"Bãi bỏ {units}"
            if verb == "bổ sung":
                return f"Bổ sung {rest} vào {units}" if _TOKEN_RE.search(rest) else f"Bổ sung nội dung vào {units}"
            return f"Sửa đổi {units} {rest}"
    if not m:
        return text
    units, rest = text[:m.start()], text[m.end():]
    verb = " ".join(m.group("v").lower().split())
    if verb.endswith("hiệu lực") or verb.endswith(("bãi bỏ", "hủy bỏ", "huỷ bỏ")):
        if _EXCEPT_REST.match(rest):    # "<units> hết hiệu lực, trừ khoản 2 Điều 5": the exception stays readable
            return f"Bãi bỏ {units}{rest}"
        return f"Bãi bỏ {units}"
    if verb.endswith("bổ sung") and not verb.startswith(("được sửa", "bị sửa")):
        if _TOKEN_RE.search(rest):
            return f"Bổ sung {rest} vào {units}"
        return f"Bổ sung nội dung vào {units}"
    if any(t.lastgroup in _NUMBERED for t in _TOKEN_RE.finditer(rest)):
        return f"Sửa đổi {rest} {units}"   # "Điều 63 được sửa đổi khoản 1, điểm e khoản 2": the units inside it
    return f"Sửa đổi {units} {rest}"


# "<this document> thay thế <units of another document>" with no new text and no "bằng …": the units stop applying and
# their content now lives in the acting text, so they are repealed (gold D3; "Thay thế khoản 2 Điều 5 như sau:" and
# "… thay thế … bằng …" stay amended).
_SELF_REPLACES = re.compile(r"^\s*(?:(?i:nay)\s+)?(?:(?i:" + _TYPE_ALT + r")|(?i:văn\s+bản))\s+(?i:này)\s+"
                            r"(?P<v>(?i:thay\s+thế))(?!\w)")
_BY_WORD = re.compile(r"(?<!\w)(?i:bằng)(?!\w)")


def _self_replacement(text: str) -> str:
    """"Nghị định này thay thế khoản 1 Điều 13 Nghị định số …" -> "Bãi bỏ khoản 1 Điều 13 Nghị định số …"."""
    m = _SELF_REPLACES.match(text)
    if m is None or _BY_WORD.search(text, m.end()):
        return text
    return "Bãi bỏ" + text[m.end("v"):]


# "<content> quy định tại <unit>" ("mức trợ cấp hằng tháng quy định tại Điều 5"): a described part of the unit's content;
# "(các|những) (nội dung) (đã được) quy định tại …" names the whole unit.
_CONTENT_AT = re.compile(r"(?<!\w)(?P<w>[^\W\d_]+)\s+(?:(?i:đã)\s+)?(?:(?i:được)\s+)?(?i:quy\s+định)\s+(?i:tại|ở)\s*$")
_WHOLE_WORDS = frozenset(("các", "những", "bộ", "dung", "này", "và", "hoặc", "là", "đã", "theo", "điều", "khoản",
                          "điểm", "số", "định", "riêng", "cả", "mọi", "thời", "đó", "trên", "sau", "đây"))


def _content_part(gap: str) -> bool:
    m = _CONTENT_AT.search(gap)
    return m is not None and m.group("w").lower() not in _WHOLE_WORDS


_HISTORY_SPAN = re.compile(r"(?<!\w)(?i:(?:đã\s+được|được|đã)\s+(?:sửa\s+đổi|bổ\s+sung|thay\s+thế|hợp\s+nhất)"
                           r"(?:\s*,\s*(?:bổ\s+sung|thay\s+thế))?(?:\s+(?:một\s+số\s+điều|lần\s+\w+))?\s+(?:tại|theo|bởi))(?!\w)")


def _mask_history(text: str) -> str:
    """Past amendments named in passing blanked, same length, up to the document they name ("khoản 1 Điều 21 đã được
    sửa đổi tại khoản 3 Điều 1 Nghị định số …"): their units are not this text's changes."""
    for m in _HISTORY_SPAN.finditer(text):
        ref = next((r for r in _doc_refs(text[m.end():m.end() + 300]) if r.target is not None), None)
        if ref is not None and ";" not in text[m.end():m.end() + ref.start]:
            end = m.end() + ref.end
            text = text[:m.start()] + " " * (end - m.start()) + text[end:]
    return text


# The title of an amending document an instruction names ("… Nghị định số … của Chính phủ sửa đổi điểm b khoản 13
# Điều 1 của Nghị định số …"): its units describe that document and are no change of this one. Only this narrow
# shape is masked: right after the number, date and issuer (an issuer without "được", "bị", "đã", "về" …) an amending
# verb whose object is a unit, up to the document those units belong to. Other titles are left alone: whether a
# phrase after them is still the title, the next item of a list ("… và mức trợ cấp quy định tại Điều 5 …") or the
# instruction's own verb ("… của Chính phủ được sửa đổi như sau") the words don't tell.
# ... and, after "về (việc)", any amending verbs of a title, whose object may be words placing the units ("… Nghị
# quyết số … của Hội đồng nhân dân tỉnh về sửa đổi, bổ sung, bãi bỏ một số nội dung tại Điều 1 Nghị quyết số …", FZ-4).
_TITLE_VERBS = (r"(?i:(?:sửa\s+đổi|bổ\s+sung|bãi\s+bỏ|thay\s+thế)(?:\s*,?\s*(?:và\s+)?(?:sửa\s+đổi|bổ\s+sung|bãi\s+bỏ|"
                r"thay\s+thế))*)")
_TITLE_VERB = re.compile(r"\s*+(?:(?i:c[ủử]a)\s+(?:(?!(?i:được|bị|đã|về|và|hoặc|tại|theo|sửa|bổ)(?!\w))[^\W\d][\w-]*\s+){1,10}?)?"
                         r"(?:(?P<about>(?i:về(?:\s+việc)?|v/v))\s+" + _TITLE_VERBS + r"\s+(?:(?i:một\s+số|các)\s+"
                         r"(?i:nội\s+dung|quy\s+định)\s+(?i:tại|của)\s+)?(?=(?i:điều|khoản|điểm)\s+[\da-zđ]|(?i:phụ\s+lục)(?!\w))|"
                         r"(?P<t>(?i:(?:sửa\s+đổi|bổ\s+sung)(?:\s*,?\s*(?:và\s+)?(?:sửa\s+đổi|bổ\s+sung))?))\s+"
                         r"(?=(?i:điều|khoản|điểm)\s+[\da-zđ]))")    # ("cửa": a common misspelling of "của" there)


# A section or chapter written right after an article list, with no comma, only locates those articles ("Điều 12, 13, 14
# và 15 Mục 3 Chương II của Nghị định số …", gold g1 D11): no object of the verb, and no gap between the units and their
# document (ADJ-2). After a comma ("…, Mục 1, Chương II") it may be an object of its own and is left as it is.
_LOCATOR = re.compile(r"(?<!\w)(?i:điều)\s+\d{1,3}[a-zđ]?(?:\s*(?:,|(?<!\w)và|(?<!\w)hoặc)\s*(?:(?i:điều)\s+)?\d{1,3}[a-zđ]?)*"
                      r"(?P<loc>\s+(?:(?i:mục|tiểu\s+mục)\s+(?:\d{1,3}|[IVXLC]+)(?!\w)(?:\s*,?\s*(?i:chương|phần)\s+(?:[IVXLC]+|\d{1,3})"
                      r"(?!\w))?|(?i:chương|phần)\s+(?:[IVXLC]+|\d{1,3})(?!\w)))"
                      # (not a path into an annex: "Điều 10 Mục I Phụ lục I" is a unit of the annex)
                      r"(?!\s*+,?\s*+(?:(?i:của|thuộc)\s+)?(?i:phụ\s+lục|biểu\s+mẫu|mẫu|danh\s+mục)(?!\w))")


def _mask_locators(text: str) -> str:
    """Section and chapter locators right after an article list blanked, same length (see ``_LOCATOR``)."""
    if not _LOCATOR.search(text):
        return text
    return _LOCATOR.sub(lambda m: m.group(0)[:m.start("loc") - m.start()] + " " * len(m.group("loc")), text)


_TITLE_HINT = re.compile(r"(?i:sửa\s+đổi|bổ\s+sung|bãi\s+bỏ|thay\s+thế)")
# A whole document repealed or replaced ("Bãi bỏ Quyết định số …", "Quyết định này thay thế Quyết định số …") and the units
# it keeps, wherever they stand in the sentence ("… trừ điểm d khoản 3 Điều 1 và Quyết định số … trừ điểm d Điều 1
# Quyết định số …"): the units an exception names stay, so they are no change of any kind (FIX4-PT-2's harm, see the
# report; the reader's own exception rule only looks before the first and after the last document).
_WHOLE_LEAD = re.compile(r"^\s*(?:(?:(?i:nay)\s+)?(?:(?i:" + _TYPE_ALT + r")|(?i:văn\s+bản))\s+(?i:này)\s+(?i:thay\s+thế)|"
                         r"(?i:bãi\s+bỏ|hủy\s+bỏ|huỷ\s+bỏ))\s+(?:(?i:toàn\s+bộ)\s+)?(?:(?i:" + _TYPE_ALT + r"))\s+(?:(?i:số)\s*)?\d")
_EXCEPTED_UNITS = re.compile(r"(?<!\w)(?i:trừ)\s+(?:(?i:các|những)\s+)?" + _UNIT_REF + r"(?:\s*(?:,|(?<!\w)và|(?<!\w)hoặc)\s*"
                             + _UNIT_REF + r")*(?:\s+(?:(?i:của)\s+)?(?i:" + _TYPE_ALT + r")\s+(?:(?i:số)\s*)?" + _NUM + r")?")


# ... and a whole document listed on its own (an item under "Các văn bản sau đây hết hiệu lực …:", "Bãi bỏ các văn bản
# sau:"): "Thông tư số X ngày … của …, trừ Điều 8 của Thông tư số X;" spares Điều 8 (FIX4-BUILD-3)
_DOC_LEAD = re.compile(r"^\s*(?:(?i:" + _TYPE_ALT + r"))\s+(?:(?i:số)\s*)?\d")


def _mask_titles(text: str) -> str:
    """The amending titles of the documents an instruction names blanked as an opaque span (see ``_TITLE_VERB``); and
    the section and chapter locators of its article lists (``_LOCATOR``), which describe, not change."""
    text = _mask_locators(text)
    if (_WHOLE_LEAD.match(text) or _DOC_LEAD.match(text)) and "trừ" in text:
        text = _EXCEPTED_UNITS.sub(lambda m: " " * len(m.group(0)), text)
    if not _TITLE_HINT.search(text):
        return text             # (no amending verb: no title to mask)
    refs = [r for r in _doc_refs(text) if r.target is not None and not r.history]
    for i in range(len(refs) - 1, -1, -1):
        title = _TITLE_VERB.match(text, refs[i].end)
        if title is None:
            continue
        start = title.start("about") if title.group("about") else title.start("t")
        named = next((r for r in refs[i + 1:] if r.start >= title.end()), None)
        span = 600 if title.group("about") else 300     # (a title "về việc …" names a regulation in full, often long)
        if named is None or named.start - start > span or _ITEM_SEMI.search(text, start, named.start) or _passive(
                text[start:named.end]) or _EXPIRE.search(text, start, named.end):
            continue
        text = text[:start] + "⟨" + " " * (named.end - start - 2) + "⟩" + text[named.end:]
    return text


def _units_of(instr: _Instr) -> _Units:
    if instr.units is None:
        text = _mask_parens(_instruction_text(instr.text[instr.cut:]))
        note = _RENUMBER_NOTE.search(text)
        if note is not None:        # "Bãi bỏ Điều 4. Đánh số lại tương ứng Điều 5 và Điều 6.": 5 and 6 move, not go
            instr.renumber_note, text = note.group(), text[:note.start()]
        instr.active = _passive_to_active(_new_number(_self_replacement(_mask_titles(_mask_history(text)))))
        inherited = instr.inherit_op is not None and not _VERB_RE.match(instr.active)
        op0 = instr.inherit_op if inherited else None
        instr.units = _parse_units(instr.active, _doc_refs(instr.active), op0, inherited and instr.inherit_narrowed)
        if _VERB_SCOPE.search(text):    # "… hết hiệu lực thi hành đối với ngân hàng …": a part of each unit (D12)
            _narrow_all(instr.units)
    return instr.units


def _narrow_all(parsed: _Units) -> None:
    for u in parsed.units:
        if u.op == "repealed":
            u.op, u.narrowed = "amended", True
    parsed.dangling = [(c, p, _NARROWED if op == "repealed" else op) for c, p, op in parsed.dangling]


# The scope or exception of a passive repeal or expiry, right after its verb ("… hết hiệu lực thi hành đối với ngân hàng
# …", "… bị bãi bỏ, trừ …"): the units go for some subjects or in part only (D12).
_VERB_SCOPE = re.compile(r"(?<!\w)(?:(?i:hết|không\s+còn)\s+(?i:hiệu\s+lực)(?:\s+(?i:thi\s+hành))?|(?i:bị|được)\s+(?i:bãi\s+bỏ|"
                         r"hủy\s+bỏ|huỷ\s+bỏ))\s*+,?\s*+(?:(?i:kể\s+)?(?i:từ)\s+(?i:ngày)[^,;:]{0,60}?\s*+,?\s*+)?(?i:đối\s+với|"
                         r"riêng\s+đối\s+với)(?!\w)")
_EXCEPT_REST = re.compile(r"^\s*+(?:(?i:thi\s+hành)\s*+)?,?\s*+(?:(?i:kể\s+)?(?i:từ)\s+(?i:ngày)[^,;:]{0,60}?\s*+,?\s*+)?"
                          r"(?i:trừ)(?!\w)")
# An addition whose new number is written without its unit word ("Bổ sung 28b vào sau Điều 28a"): the unit of the
# place's level (AO-3).
_BARE_NEW = re.compile(r"(?<!\w)((?i:bổ\s+sung)\s+(?:(?i:thêm)\s+)?)(\d{1,3}[a-zđ])(?=\s+(?:(?i:vào)\s+)?(?i:sau|trước)\s+"
                       r"(?P<w>(?i:điều|khoản))\s+\d)")


def _new_number(text: str) -> str:
    if not _BARE_NEW.search(text):
        return text
    return _BARE_NEW.sub(lambda m: f"{m.group(1)}{m.group('w')} {m.group(2)}", text)


def _own_target(instr: _Instr) -> tuple[TargetRef | None, bool]:
    """The document an instruction names for itself: the one its units are bound to, or the one its intro names
    ("Bãi bỏ một số điều, khoản của Thông tư số …:", "Sửa đổi, bổ sung một số điều của Luật … như sau:"); and whether
    it names a regulation issued with that document ("… của Quy chế … ban hành kèm theo Quyết định số …")."""
    parsed = _units_of(instr)
    bound = {_target_key(u.target): u.target for u in parsed.units if u.explicit and u.target is not None}
    if len(bound) == 1:
        return next(iter(bound.values())), all(u.attached for u in parsed.units if u.explicit and u.target)
    if bound:
        return None, False
    own = _UNIT_OF_SELF_TYPE.search(instr.active)
    if (own is not None and instr.target is not None and instr.attached and not _REGULATION_NAME.search(instr.active)
            and _canon_type(own.group("type")) == instr.target.doc_type):
        return instr.target, False      # "Sửa đổi Điều 3 Quyết định, như sau:": the decision's own article
    verb = _VERB_RE.search(instr.active)
    if verb is None:
        return None, False
    own_refs = _doc_refs(instr.active)
    for ref in own_refs:
        if ref.start < verb.end() or ref.history or _named_in_regulation(instr.active, ref, own_refs):
            continue
        between = instr.active[verb.end():ref.start]
        if ref.target is None or any(t.lastgroup in _NUMBERED for t in _TOKEN_RE.finditer(between)):
            return None, False
        if _ATTACHED_TAIL.search(between):
            return ref.target, True
        return (ref.target, ref.issues) if _INTRO_GAP.search(between) else (None, False)
    return None, False


def _inherited_target(instr: _Instr) -> tuple[TargetRef | None, bool]:
    """The nearest document named by the instruction or one of its parents (and whether through a regulation)."""
    node: _Instr | None = instr
    while node is not None:
        target, attached = _own_target(node)
        if target is not None:
            return target, attached
        node = node.parent
    return None, False


def _parent_op(instr: _Instr) -> str | None:
    """The operation a parent announces for the lines under it, by its first verb ("Bãi bỏ các điều sau:" -> repealed,
    "Thay cụm từ … như sau:" -> wording): how the structure is read (``_opens_block``). What it hands to bare unit
    lists is :func:`_parent_inherit`'s."""
    if _restriction(_instruction_text(_mask_parens(instr.text))):
        return "except"             # "Bãi bỏ Thông tư số …, trừ các nội dung sau:": the list names what stays
    if _EXPIRY_INTRO.search(_mask_quotes(instr.text)):
        return "repealed"
    active = _passive_to_active(_mask_parens(_instruction_text(instr.text)))
    verb = _VERB_RE.search(active)
    if not verb:
        return None
    if _PHRASE_MARK.search(active[verb.end():]):
        return "wording"
    op = _verb_op(verb.group("v"))
    # (up to the document it names: the words after it are that document's title, "… quy định về …")
    ref = next((r for r in _doc_refs(active) if r.start >= verb.end() and r.target is not None), None)
    if op == "repealed" and _LIST_PART_MARK.search(active, verb.end(), ref.start if ref else len(active)):
        return "amended"            # "Bãi bỏ các quy định về … tại các văn bản sau:": parts of the units listed
    return op if op in ("repealed", "wording") else None


# An intro that announces a list of units ("Bãi bỏ một số điều, khoản sau:", "… các khoản sau của Điều 5"), and the words
# an intro's object may hold besides (D12).
_PLURAL_INTRO = re.compile(r"(?<!\w)(?i:các|một\s+số|những)\s+(?i:điều|khoản|điểm)(?:\s*,\s*(?i:điều|khoản|điểm))*\s+"
                           r"(?i:sau|dưới\s+đây)(?!\w)")
_INTRO_GLUE = re.compile(r"(?<!\w)(?i:(?:một\s+số|các|những)\s+(?:(?:chương|mục|phần|điều|khoản|điểm)(?:\s*(?:,|và)\s*(?:chương|mục|phần|"
                         r"điều|khoản|điểm))*|"
                         r"(?:quy\s+định|nội\s+dung)(?=\s+(?:của|sau|dưới\s+đây)(?!\w)|\s*:)))(?!\w)")


_PART_OF_DOCS = re.compile(r"(?<!\w)(?:(?i:một\s+phần|một\s+số|toàn\s+bộ)\s+)?(?:(?i:các)\s+|\d+\s+)?$")
# "(một số) nội dung (có liên quan) sau:", "một số nội dung (quy định) tại <document or units>": the list under the intro
# names those contents, each a whole unit; "… tại các điều, khoản sau:" places contents in units: parts of them.
_INTRO_CONTENTS = re.compile(r"(?<!\w)(?:(?i:một\s+số|các|những)\s+)?(?i:nội\s+dung|quy\s+định)(?:\s+(?i:có\s+liên\s+quan|cụ\s+thể))?"
                             r"(?:\s+(?:(?i:đã)\s+)?(?:(?i:được)\s+)?(?i:quy\s+định))?(?:\s+(?i:tại|của|ở)(?=\s*$))?(?!\w)")
_CONTENTS_AT_UNITS = re.compile(r"(?<!\w)(?i:nội\s+dung|quy\s+định)(?!\w)[^:;⟨]{0,80}?(?<!\w)(?i:tại|ở|trong)\s+(?i:các|những|"
                                r"một\s+số)\s+(?i:điều|khoản|điểm)(?!\w)")


_VERB_JOIN = re.compile(r"\s*+,?\s*+(?:(?i:và|hoặc)\s++)?")


def _parent_inherit(instr: _Instr) -> tuple[str | None, bool]:
    """(operation, narrowed): what a parent hands to the bare unit lists under it ("Bãi bỏ các điều sau: a) Điều 5;",
    "Các văn bản sau hết hiệu lực:"). ``narrowed``: the parent's repeal covers a part of each unit only (its object holds
    a residue, "Bãi bỏ một số nội dung tại các điều sau:", or a scope, "… hết hiệu lực thi hành đối với ngân hàng …:"),
    so the units are ``amended``. It hands nothing when its verbs announce different operations ("Bãi bỏ một số điều và
    thay đổi một số cụm từ") or when it is a whole instruction on units of its own and announces no list ("Bãi bỏ điểm
    b khoản 3"): "mixed" or "complete" then, and the line under it is reported, not read (FZ-2, FZ-3)."""
    op = _parent_op(instr)
    if op is None or op == "except":
        return op, False
    masked = _mask_quotes(instr.text)
    if _EXPIRY_INTRO.search(masked):
        return ("amended", True) if _VERB_SCOPE.search(masked) else ("repealed", False)
    text = _mask_parens(_instruction_text(instr.text))
    active = _passive_to_active(text)
    verbs = [v for v in _VERB_RE.finditer(active) if not _past(active, v)]
    ops: set[str] = set()
    group: list[re.Match[str]] = []
    for v, nxt in zip(verbs, [*verbs[1:], None], strict=True):
        group.append(v)                 # verbs joined by "," or "và" share the object after the last ("Thay thế, bãi bỏ
        if nxt is not None and _VERB_JOIN.fullmatch(active, v.end(), nxt.start()):     # một số cụm từ sau:")
            continue
        wording = _PHRASE_MARK.search(active, v.end(), nxt.start() if nxt else len(active))
        ops |= {"wording" if wording else _verb_op(g.group("v")) for g in group}
        group = []
    if len(ops) > 1:
        return "mixed", False
    if any(t.lastgroup in _NUMBERED for t in _TOKEN_RE.finditer(active)) and not (
            _INTRO_END.search(masked) or _PLURAL_INTRO.search(active)):
        return "complete", False
    if op == "repealed" and verbs:
        # the object up to the documents it names: their parts listed under it are whole units ("Bãi bỏ một phần các
        # văn bản quy phạm pháp luật do … ban hành sau đây:", "Bãi bỏ một phần Thông tư số … như sau:")
        noun = _DOC_NOUN.search(active, verbs[0].end())
        if _CONTENTS_AT_UNITS.search(active, verbs[0].end()):
            return "amended", True      # "Bãi bỏ một số nội dung tại các điều, khoản sau:": parts of the units listed
        obj = active[verbs[0].end():noun.start() if noun else len(active)].rstrip(" ,:.").rstrip() + " "
        obj = _PART_OF_DOCS.sub(" ", obj)    # ("Bãi bỏ một phần:": the list names the parts)
        obj = _INTRO_CONTENTS.sub(" ", _TOKEN_RE.sub(" ", obj).rstrip(" ,:.").rstrip())
        if _residue(_INTRO_GLUE.sub(" ", obj), True, "repealed"):
            return "amended", True      # "Bãi bỏ một số nội dung tại các điều, khoản sau:": parts of the units listed
    if op == "amended":
        return "amended", True          # (_LIST_PART_MARK) "Bãi bỏ các quy định về … tại các văn bản sau:"
    return op, False


# --- the article walk -------------------------------------------------------------------------------------------
@dataclass
class _Article:
    number: str | None
    heading: str
    kind: str                     # "amend" | "effect" | "other"
    target: TargetRef | None
    lines: list[str] = field(default_factory=list)
    attached: bool = False        # the target is a regulation issued with that document (its own numbering)


@dataclass
class _Block:
    quoted: bool
    depth: int
    level: int
    fresh: bool = True            # its first line has not been read yet
    inner: int | None = None      # the last item number of the new text's own numbering ("1. …", "2. …")


# What may stand between an amending verb and the document it amends: "… một số điều của", "… Quy chế … ban hành
# kèm theo", "… Mục II", or nothing. "… theo Nghị quyết số …" names a basis, not a target.
_TARGET_GAP = re.compile(r"(?:(?<!\w)(?i:của|tại|trong|thuộc|kèm(?:\s+theo)?|ban\s+hành\s+theo)|(?<!\w)(?i:điều|khoản|điểm|chương|"
                         r"mục|phần|phụ\s+lục)(?:\s+[\w.]+)?|(?<!\w)(?i:quy\s+định|nội\s+dung|văn\s+bản)|^\W{0,3})\s*+[,(]?\s*+$")


def _attached(window: str, ref: _Ref) -> bool:
    return bool(_TARGET_GAP.search(window[:ref.start]))


def _amend_target(text: str) -> tuple[TargetRef | None, bool]:
    """The first document an amending verb attaches to ("… một số điều của Nghị định số …"), not a past amendment
    named in passing ("đã được sửa đổi …") nor a basis ("… theo Nghị quyết số …"); and whether the verb names a
    regulation issued with it ("… một số điều của Quy chế … ban hành kèm theo Quyết định số …")."""
    masked = _mask_quotes(text)
    for amend in _AMEND_PHRASE.finditer(masked):
        if _is_history(masked, amend):
            continue
        window = masked[amend.end():amend.end() + 400]
        refs = [r for r in _doc_refs(window) if not r.history]
        refs = [r for r in refs if not _named_in_regulation(window, r, refs)]   # a word of a regulation's name
        if refs and refs[0].start <= 260 and _attached(window, refs[0]):
            return refs[0].target, bool(_ATTACHED_TAIL.search(window[:refs[0].start])) or refs[0].issues
    return None, False


def _heading_target(heading: str, context: TargetRef | None,
                    context_attached: bool = False) -> tuple[str, TargetRef | None, bool]:
    """(kind, target, attached) of an article from its heading; ``context`` is the chapter's or the title's target;
    attached: the target is a regulation issued with that document ("… của Quy chế … ban hành kèm theo …")."""
    masked = _mask_quotes(heading)
    passive = _passive(masked) if _INTRO_END.search(masked) else None
    amend = _AMEND_HEADING.match(masked)
    if amend or passive:
        verb = _VERB_RE.search(masked) if amend else None
        refs = [r for r in _doc_refs(masked) if not r.history
                and (r.start >= verb.end() if verb is not None else r.start < passive.start())]  # type: ignore[union-attr]
        refs = [r for r in refs if not _named_in_regulation(masked, r, refs)]   # a word of a regulation's name (FIX4-PT-1)
        if refs and refs[0].target is None:
            return "other", None, False  # "… của Luật này"
        if refs and verb is not None and not _attached(masked[verb.end():], _Ref(
                refs[0].start - verb.end(), refs[0].end - verb.end(), refs[0].target)):
            refs = []                   # "… theo Nghị quyết số …": a basis, the context's target stands
        if refs:
            first = refs[0].target
            attached = bool(_ATTACHED_TAIL.search(masked[verb.end() if verb is not None else 0:refs[0].start])) or (
                refs[0].issues)
            if first is not None and _same_law(first, context):
                return "amend", context, attached or context_attached   # the title's law, here without its number
            return "amend", first, attached
        return "amend", context, context_attached
    if _EFFECT_HEADING.search(masked):
        return "effect", None, False
    return "other", None, False


def _title_target(preamble: list[str]) -> tuple[TargetRef | None, bool]:
    """The one document the title or the enacting sentence amends ("… sửa đổi, bổ sung một số điều của Nghị định
    số …"), None when there is none or several; and whether every mention names a regulation issued with it."""
    text = _mask_quotes(" ".join(ln for ln in preamble if not ln.startswith(("Căn cứ", "CĂN CỨ"))))
    found: list[TargetRef] = []
    attached: list[bool] = []
    for amend in _AMEND_PHRASE.finditer(text):
        if _is_history(text, amend):
            continue
        window = text[amend.end():amend.end() + 400]
        refs = [r for r in _doc_refs(window) if r.target is not None and not r.history]
        if not refs or refs[0].start > 260 or not _attached(window, refs[0]):
            continue
        first = refs[0]
        found.append(first.target)  # type: ignore[arg-type]
        attached.append(bool(_ATTACHED_TAIL.search(window[:first.start])) or first.issues)
        if len(refs) > 1 and _LIST_GAP.match(window[first.end:refs[1].start]):
            return None, False      # "… của Luật A và Luật B": several targets
    numbered: dict[tuple[str, ...], TargetRef] = {}
    for t in found:
        if t.number:
            numbered[_target_key(t)] = _merge(numbered.get(_target_key(t)), t)
    if len(numbered) == 1:
        key = next(iter(numbered))
        return numbered[key], all(a for t, a in zip(found, attached, strict=True) if _target_key(t) == key)
    if numbered:
        return None, False
    named = {_target_key(t): t for t in found if t.title}
    if len(named) != 1:
        return None, False
    key = next(iter(named))
    return named[key], all(a for t, a in zip(found, attached, strict=True) if _target_key(t) == key)


def _merge(a: TargetRef | None, b: TargetRef) -> TargetRef:
    """Two mentions of one document, the details of both (the first mention's wording wins)."""
    if a is None:
        return b
    return TargetRef(a.number, a.issue_date or b.issue_date, a.doc_type or b.doc_type, a.title or b.title)


def _is_history(text: str, amend: re.Match[str]) -> bool:
    """"(đã) được sửa đổi, bổ sung (bởi|theo) …": a past amendment named in passing, not this text's."""
    return bool(_HISTORY_VERB.search(text[max(0, amend.start() - 12):amend.start()])
                or _HISTORY_AFTER.match(text[amend.end():amend.end() + 30]))


def _int(number: str) -> int:
    return int(re.sub(r"\D", "", number) or 0)


def _split_articles(lines: list[str]) -> tuple[list[str], list[tuple[str, str, list[str], TargetRef | None, bool,
                                                                    bool]]]:
    """(preamble, [(number, heading, lines, chapter target, chapter named one, chapter target attached)]): headings
    found outside quoted new text, each with the target its chapter heading names ("Chương I. Sửa đổi, … của Nghị
    định số …")."""
    preamble: list[str] = []
    articles: list[tuple[str, str, list[str], TargetRef | None, bool, bool]] = []
    depth = 0
    last_no: int | None = None
    chapter_target: TargetRef | None = None
    chapter_amends = chapter_attached = False
    ordinary = False                # the current article changes nothing: a quote it leaves open is no new text
    # (line, looked): ``looked`` marks the rest of a line already searched for glued headings, cut off at a glued item;
    # it holds none, so it is not searched again (a paragraph of many glued items stays linear, RP-7)
    queue = [(ln, False) for ln in reversed(lines)]
    while queue:
        line, looked = queue.pop()
        glued = _GLUED_HEADING.search(line) if last_no is not None and not looked else None
        if glued and _int(glued.group(2)) == last_no + 1 and _amends_numbered(glued.group(3)):  # type: ignore[operator]
            queue.append((line[glued.start(1):], False))    # "… 1 loại” Điều 2. Sửa đổi, bổ sung Quyết định số …"
            line = line[:glued.start(1)].rstrip()
        elif last_no is not None and not looked and (cut := _glued_heading(line, depth, last_no)) is not None:
            queue.append((line[cut:], False))   # "… Điều 8. Điều 2. Hiệu lực thi hành …": the acting text's next article
            line = line[:cut].rstrip()
        if depth and (_resumes_acting_text(line, last_no) or ordinary and _next_heading(line, last_no)):
            depth = 0               # a quote left open in the new text (or by mistake): the acting text goes on here
        if depth == 0:
            split = _SPLIT_NUMBER.match(line) if last_no is not None else None
            if split and last_no is not None and last_no < int(split.group(2).replace(" ", "")) <= last_no + 3:
                line = split.group(1) + split.group(2).replace(" ", "") + split.group(3)   # "Điều 1 1 . Tên"
            bare = _BARE_TITLED.match(line) if last_no is not None else None
            if bare and _int(bare.group(2)) == last_no + 1 and _acting_heading_title(bare.group(3)):  # type: ignore[operator]
                line = bare.group(1) + ". " + bare.group(3)     # "Điều 2 Thay thế Phụ lục I": a heading, period lost
            m = _HEADING.match(line)
            if m and (last_no is None or _int(m.group(1)) == 1 or last_no < _int(m.group(1)) <= last_no + 3):
                first = _HEADING_FIRST_ITEM.match(m.group(2))
                marker = _MARKER.match(first.group(2)) if first else None
                if first and marker and _instr_like(first.group(2)[marker.end():]):
                    queue.append((first.group(2), False))   # "Điều 1. … như sau: 1. Bãi bỏ Điều 6.": item 1 is its own line
                    line = line[:m.start(2)] + first.group(1)
                    m = _HEADING.match(line)
                    assert m is not None
                articles.append((m.group(1), m.group(2), [], chapter_target, chapter_amends, chapter_attached))
                last_no = _int(m.group(1))
                depth = _quote_depth(m.group(2))
                title = _mask_quotes(m.group(2))
                ordinary = bool(title.strip()) and not chapter_amends and not _GUARD_VERB.search(title)
                continue
            if _CHAPTER.match(line):
                chapter_amends = bool(_AMEND_PHRASE.search(line))
                chapter_target, chapter_attached = _amend_target(line) if chapter_amends else (None, False)
                if not articles:
                    continue
        if articles and (cut := _glued_item(line, depth)) is not None:
            queue.append((line[cut:], True))    # "… “2. Nội dung.” 2. Bãi bỏ Điều 6.": the next item is its own line
            line = line[:cut].rstrip()
        if articles:
            articles[-1][2].append(line)
        else:
            preamble.append(line)
        depth = 0 if _NOI_NHAN.match(line) else _quote_depth(line, depth)
    return preamble, articles


# An item glued after the closing quote of the new text before it ("… “2. Nội dung.” 2. Bãi bỏ Điều 6.").
_QUOTE_THEN_ITEM = re.compile(r"[”\"»]\s*[.;,]?\s*(?=(?:\d{1,3}|[a-zđ])\s*[.)]\s+\S)")


def _glued_item(line: str, depth: int) -> int | None:
    """Where an item glued after a closing quote starts: the quotes are all closed there, and what follows the marker
    is an instruction beyond doubt (see :func:`_strong_instruction`). One pass: the quote depth is carried from one
    match to the next, and each candidate is read up to the next one (its own text, not the rest of the line), so a
    paragraph of many such matches costs linear work (RP-7)."""
    matches = _QUOTE_THEN_ITEM.finditer(line)
    m = next(matches, None)
    pos = 0
    while m is not None:
        after = next(matches, None)
        depth = _quote_depth(line[pos:m.end()], depth)
        pos = m.end()
        if depth == 0:
            item = line[m.end():after.start() if after is not None else len(line)]
            mk = _MARKER.match(item)
            if mk is not None and _strong_instruction(item[mk.end():]):
                return m.end()
        m = after
    return None


# An article number split by spaces in the raw text ("Điều 1 1 . Sửa đổi …" for Điều 11), read whole when the
# article sequence expects it.
_SPLIT_NUMBER = re.compile(r"^((?:Điều|ĐIỀU)\s+)(\d(?: \d){1,2})(\s*[.:\-–]+\s*.*)$")


def _own_number_key(lines: list[str]) -> str | None:
    """The acting text's own number from its header ("Số: 168/2024/NĐ-CP", "Luật số: 12/2017/QH14"): a target
    is never the acting text itself, however its title is laid out."""
    m = V.HEADER_NUM.search(" ".join(" ".join(lines[:12]).split())[:2500])
    return V.docnum_key(m.group(1)) if m else None


_ACTING_TITLE = re.compile(r"^(?i:hiệu\s+lực|điều\s+khoản\s+(?:thi\s+hành|chuyển\s+tiếp|cuối)|quy\s+định\s+chuyển\s+tiếp|"
                           r"tổ\s+chức\s+thực\s+hiện|trách\s+nhiệm\s+(?:tổ\s+chức\s+)?(?:thi\s+hành|thực\s+hiện))")


# The acting text's own closing article written as a sentence: "Thông tư này có hiệu lực từ …", "Quyết định này thay thế
# …", "Các quy định trước đây trái với …", "Chánh Văn phòng, … chịu trách nhiệm thi hành Quyết định này".
_SELF_DOC = r"(?:(?i:" + _TYPE_ALT + r")|(?i:văn\s+bản))\s+(?i:này)(?!\w)"
_OWN_CLOSING = re.compile(r"^(?:" + _SELF_DOC + r"|(?i:các\s+quy\s+định\s+trước\s+đây)(?!\w))"
                          r"|(?i:chịu|có)\s+trách\s+nhiệm\s+(?:[^\W\d]+,?\s+){0,4}?(?i:thi\s+hành|thực\s+hiện)\s+" + _SELF_DOC)
# A body line that is such an article's heading ("Điều 2. Thông tư này có hiệu lực …", "Điều 3. Hiệu lực thi hành"):
# the acting text's own article swallowed by a quote left open, or quoted new text; never an instruction.
_CLOSING_HEADING = re.compile(r"^(?:Điều|ĐIỀU)\s+\d{1,3}[a-zđ]?\s*[.:]\s*")


def _closing_heading(line: str) -> bool:
    m = _CLOSING_HEADING.match(line)
    if m is None:
        return False
    title = _mask_quotes(line[m.end():])
    return bool(_ACTING_TITLE.match(title) or _OWN_CLOSING.search(title[:300]))


# An article heading run together with its first item ("Điều 1. Sửa đổi … như sau: 1. Bãi bỏ Điều 6.").
_HEADING_FIRST_ITEM = re.compile(r"^(.*?(?:(?i:như\s+sau|sau\s+đây)\s*:|:))\s*((?:1\s*[.)]|a\s*\))\s+\S.*)$")
# An article heading glued after a closing quote ("… 1 loại” Điều 2. Sửa đổi, bổ sung Quyết định số …").
_GLUED_HEADING = re.compile(r"[”\"»]\s*((?:Điều|ĐIỀU)\s+(\d{1,3})\s*\.\s+(.*))$")


def _amends_numbered(title: str) -> bool:
    """An amending heading that names the numbered document it amends ("Sửa đổi, bổ sung Thông tư số …")."""
    masked = _mask_quotes(title)
    if not _AMEND_HEADING.match(masked):
        return False
    target = _amend_target(masked)[0]
    return target is not None and target.number is not None


def _resumes_acting_text(line: str, last_no: int | None) -> bool:
    """Inside a quote that was never closed, a line that can only be the acting text's own: its next article
    with an amending or closing heading ("Điều 11. Sửa đổi, bổ sung Điều 17", "Điều 2. Thông tư này có hiệu lực …"),
    an article up to three numbers on with a closing heading or one that amends a numbered document ("Điều 3. Sửa đổi,
    bổ sung Thông tư số …"), or an amending chapter heading."""
    m = _HEADING.match(line)
    if m and last_no is not None and last_no < _int(m.group(1)) <= last_no + 3:
        title = _mask_quotes(m.group(2))
        if _ACTING_TITLE.match(title) or _OWN_CLOSING.search(title[:300]) or _amends_numbered(title):
            return True
        return _int(m.group(1)) == last_no + 1 and bool(_AMEND_HEADING.match(title))
    chapter = _CHAPTER_TITLE.match(line)
    return bool(chapter and (_amend_target(line)[0] is not None or _ACTING_TITLE.match(chapter.group(1))))


# The acting text's next article heading run into the line before it (a lost line break, a hard wrap), at a sentence's
# end or a closing quote ("… Điều 8. Điều 2. Hiệu lực thi hành …", "… Thông tư liên tịch 47 . Điều 3. Hiệu lực thi
# hành"), or after a list's "và"/"hoặc"/"," ("… Điều 11 và Điều 2. Hiệu lực thi hành"); and a heading whose period was
# lost ("Điều 2 Thay thế Phụ lục I").
_GLUED_AT = re.compile(r"(?:Điều|ĐIỀU)\s+(\d{1,3})\s*[.:]\s+(?=\S)")
_GLUED_AFTER = re.compile(r"(?:[.;:”\"»,]|(?<!\w)(?:và|hoặc))\s*$")
_HEADING_AT = re.compile(r"(?:Điều|ĐIỀU)\s+\d{1,3}\s*[.:]\s*(.*)$")
_BARE_TITLED = re.compile(r"^((?:Điều|ĐIỀU)\s+(\d{1,3}))\s+([" + _UPPER + r"].*)$")


def _acting_heading_title(title: str) -> bool:
    """A title only the acting text's own article heading has: a closing title, or an amending verb on units, words,
    annexes or documents ("Hiệu lực thi hành", "Thay thế Phụ lục I", "Sửa đổi, bổ sung Thông tư số …")."""
    masked = _mask_quotes(title)
    return bool(_ACTING_TITLE.match(masked) or _AMEND_HEADING.match(masked))


def _glued_heading(line: str, depth: int, last_no: int) -> int | None:
    """Where the acting text's next article heading starts inside ``line`` (FZ-5): its number follows the last one, the
    quotes are all closed there, and after a sentence's end or a closing quote its title is the acting text's (closing,
    or amending a numbered document); after "và", "hoặc" or "," (a list that may go on with "Điều 2. …") only a closing
    title will do."""
    pos = 0
    for m in _GLUED_AT.finditer(line, 1):
        depth = _quote_depth(line[pos:m.start()], depth)
        pos = m.start()
        if depth or _int(m.group(1)) != last_no + 1 or not _GLUED_AFTER.search(line, max(0, m.start() - 12), m.start()):
            continue
        h = _HEADING_AT.match(line, m.start())
        title = _mask_quotes(h.group(1)) if h else ""
        listed = line[:m.start()].rstrip().endswith((",", "và", "hoặc"))
        if _ACTING_TITLE.match(title) or not listed and (_OWN_CLOSING.search(title[:300]) or _amends_numbered(title)):
            return m.start()
    return None


def _next_heading(line: str, last_no: int | None) -> bool:
    """A titled heading numbered right after the last one ("Điều 2. Thông báo" after Điều 1)."""
    m = _HEADING.match(line)
    return bool(m and last_no is not None and m.group(2).strip() and _int(m.group(1)) == last_no + 1)


def _numbered_laws(lines: list[str]) -> list[TargetRef]:
    """The documents ``lines`` name with their number: laws, codes and ordinances by name ("Căn cứ Luật Đất đai số
    …"), so that the articles may name them without it (a name given two numbers is left out), and any numbered
    document, for the short forms an older text uses ("Nghị định 54")."""
    named: dict[str, TargetRef | None] = {}
    numbered: dict[tuple[str, ...], TargetRef] = {}
    for line in lines:
        for ref in _doc_refs(_mask_quotes(line)):
            t = ref.target
            if t is None or not t.number:
                continue
            numbered.setdefault(_target_key(t), t)
            if t.title:
                key = V.name_key(_YEAR_TAIL.sub("", t.title))
                prev = named.get(key, t)
                named[key] = t if prev is not None and _target_key(prev) == _target_key(t) else None
    laws = [t for t in named.values() if t is not None]
    return laws + [t for t in numbered.values() if not t.title]


def _with_number(target: TargetRef | None, laws: list[TargetRef]) -> TargetRef | None:
    """A law named without its number, as the text numbers it elsewhere (when exactly one law there has that name);
    a short form ("Nghị định 54") as the one number of that type it abbreviates ("Nghị định số 54/CP")."""
    if target is None or target.number or not target.title:
        return target
    short = _SHORT_TITLE.match(target.title)
    if short:
        same = [t for t in laws if t.doc_type == short.group("type") and t.number
                and V.docnum_key(t.number).split("/")[0] == str(int(short.group("n")))]
    else:
        same = [t for t in laws if _same_law(target, t)]
    return same[0] if len(same) == 1 else target


def _walk(lines: list[str]) -> tuple[list[_Instr], list[tuple[str, list[str]]], list[TargetRef]]:
    """Instructions of the whole text, the effect articles' (number, lines) for per-instruction dates, and the laws
    the preamble numbers."""
    preamble, raw_articles = _split_articles(lines)
    laws = _numbered_laws(preamble + [heading for _n, heading, _b, _t, _a, _x in raw_articles])
    title_target, title_attached = _title_target(preamble)
    instrs: list[_Instr] = []
    effects: list[tuple[str, list[str]]] = []
    for number, heading, body, chapter_target, chapter_amends, chapter_attached in raw_articles:
        context, attached = (chapter_target, chapter_attached) if chapter_amends else (title_target, title_attached)
        heading, body, kind_text = _item_heading(heading, body)
        kind, target, attached = _heading_target(kind_text, context, attached)
        if kind == "other" and body and _DASH_ITEM1.match(body[0]):
            # an old-style first item ("1- Đoạn đầu của Điều 22 được sửa lại như sau:") read with the heading it was
            # once glued to, so a heading the reader does not know still makes the article an amending one (ADJ-5)
            joined = _heading_target(f"{kind_text} {body[0]}", context, attached)
            if joined[0] == "amend":
                kind, target, attached = joined
        if not heading and kind_text and kind == "amend":
            target, attached = context, attached and context is not None   # (an item's document is that item's own)
        art = _Article(number, heading, kind, _with_number(target, laws), body, attached)
        if kind == "effect":
            effects.append((number, [heading, *body]))
        instrs.extend(_article_instructions(art))
    return instrs, effects, laws


_DASH_ITEM1 = re.compile(r"^1\s*-\s+\S")


# An article heading that is its first item ("Điều 2. 1- Nghị định này thay thế …", "Điều 1. 1. Sửa đổi khoản 2 Điều
# 5 …": a bare heading joined to the item after it), or that ends with a list of unit words glued to its first item
# ("Điều 2. Bãi bỏ các điều, khoản 1. Bãi bỏ khoản 4 Điều 7, …", AS-7): the item is the article's first line, its
# number never a unit's; the article's kind is read from the item's words, or from the words before it.
_HEAD_ITEM1 = re.compile(r"^(?P<head>.*?(?<!\w)(?:(?i:các|một\s+số)\s+(?i:điều|khoản|điểm)(?:\s*,\s*(?i:điều|khoản|điểm))*|"
                         r"(?i:điều|khoản|điểm)(?:\s*,\s*(?i:điều|khoản|điểm))+))\s+(?P<item>1\s*[.)]\s+\S.*)$")


def _item_heading(heading: str, body: list[str]) -> tuple[str, list[str], str]:
    """(heading, body, the words the article's kind is read from)."""
    mk = _MARKER.match(heading)
    if mk is not None and mk.group("item") == "1" and _instr_like(heading[mk.end():]):
        return "", [heading, *body], heading[mk.end():]
    glued = _HEAD_ITEM1.match(heading)
    if glued is not None:
        item = glued.group("item")
        imk = _MARKER.match(item)
        if imk is not None and _strong_instruction(item[imk.end():]):
            return glued.group("head"), [item, *body], glued.group("head")
    return heading, body, heading


# Units moved to another number or merged ("Chuyển khoản 10 thành khoản 11", "khoản 5 đổi thành khoản 4", "Điều 9
# nay là Điều 10", "Gộp điểm a, b thành điểm a"): the change model has no renumbering, so the instruction is reported
# (``renumbered``) and no repeal stands in the articles whose numbers move.
_NUM_UNIT = r"(?:điều\s+\d|khoản\s+\d|điểm\s+[a-zđ](?!\w)|tiết\s+[\da-zđ])"
_RENUMBER = re.compile(r"(?i)(?<!\w)(?:(?:chuyển|đổi|điều\s+chỉnh|đánh\s+số\s+lại|sửa\s+gộp|gộp|ghép)\s+(?:(?:các|tên)\s+)?"
                       + _NUM_UNIT + r"[^.;:⟨]{0,80}?\s+thành\s+(?:(?:các|tên)\s+)?" + _NUM_UNIT
                       + r"|" + _NUM_UNIT + r"[\da-zđ]*[^.;:⟨]{0,40}?\s(?:(?:được|sẽ|bị)\s+)?(?:chuyển|đổi|đánh\s+số(?:\s+lại)?)\s+"
                       r"thành\s+" + _NUM_UNIT + r"|" + _NUM_UNIT + r"[\da-zđ]*\s+nay\s+là\s+" + _NUM_UNIT
                       + r"|(?:ghép|gộp|sáp\s+nhập)\s+" + _NUM_UNIT + r"[^.;:⟨]{0,60}?\s(?:và|với)\s+" + _NUM_UNIT + r")")


_RENUMBER_WORDS = re.compile(r"(?i:thành|nay\s+là|gộp|ghép|sáp\s+nhập)(?!\w)")

# A renumbering written as the last sentence of an instruction, with no "thành" ("Bãi bỏ Điều 4 … . Đánh số lại tương
# ứng Điều 5 và Điều 6."): the numbers it names move into the ones the instruction frees. Its units are not the
# instruction's (a repeal of Điều 4 is no repeal of Điều 5 and 6); it is reported (``renumbered``), and no repeal stands
# in the articles it names nor in those the instruction itself changes, whose numbers the moved ones now take
# (FIX-VERD-1).
_RENUMBER_NOTE = re.compile(r"(?i)(?<=[.;])\s+(?:(?:đồng\s+thời|và)\s+)?(?:đánh\s+số\s+lại|điều\s+chỉnh\s+(?:lại\s+)?"
                            r"số\s+thứ\s+tự)(?!\w)(?![^.;]*(?<!\w)(?:thành|là)(?!\w))[^.;]*[.;]?\s*$")
_NOTE_ARTICLES = re.compile(r"(?i)(?<!\w)(?:các\s+)?điều\s+(\d+[a-zđ]?(?:\s*(?:,|và|đến)\s*(?:điều\s+)?\d+[a-zđ]?)*)")
_NOTE_RANGE = 200       # a range in a note ("từ Điều 5 đến Điều 9") is read out up to this many articles


def _instr_like(rest: str) -> bool:
    masked = _mask_quotes(rest)
    if _LEAD_VERB.match(masked) or _EXPIRY_INTRO.search(masked):
        return True
    if _RENUMBER_WORDS.search(masked):
        nhu_sau = _NHU_SAU.search(masked)
        if _RENUMBER.search(masked[:nhu_sau.start()] if nhu_sau else masked):
            return True
    return bool(_UNIT_LEAD.match(masked) and (_passive(masked[:400]) or _bare_active(masked[:400])))


_BARE_PHRASE = re.compile(r"^(?:(?i:(?:các\s+)?(?:cụm\s+từ|từ))\s*)?⟨")


def _bare_units(rest: str) -> bool:
    """A child that lists units, a document or a phrase without a verb ("a) Điều 5;", "b) Cụm từ “…” tại …")."""
    return bool(_UNIT_LEAD.match(rest) or _DOC_NUM_RE.match(rest) or _BARE_PHRASE.match(rest))


# The recall guard's verbs: any word that changes a unit, known to the reader or not ("xóa", "đình chỉ", "được thay
# bằng", "hết hiệu lực", …).
_GUARD_VERB = re.compile(r"(?<!\w)(?i:sửa\s+đổi|sửa\s+lại|sửa\s+thành|bổ\s+sung|bãi\s+bỏ|hủy\s+bỏ|huỷ\s+bỏ|thay\s+thế|"
                         r"thay\s+bằng|thay(?=\s+(?:các\s+)?(?:cụm\s+)?từ(?!\w))|" + _THAY_UNIT + "|" + _HUY_UNIT
                         + r"|bỏ|xóa|xoá|loại\s+bỏ|"
                         r"đình\s+chỉ|"
                         r"hết\s+hiệu\s+lực|không\s+còn\s+hiệu\s+lực|chấm\s+dứt\s+hiệu\s+lực|ngưng\s+hiệu\s+lực|"
                         r"đính\s+chính|viết\s+lại|(?:được|bị)\s+thay\s+đổi)(?!\w)")


_QUOTED_SPAN = re.compile(r"⟨[^⟩]*⟩?")
# A unit reached through a reference, not as the verb's object: "Bổ sung hồ sơ theo quy định tại khoản 2 Điều 4".
_REFERENCE = re.compile(r"(?<!\w)(?i:theo|căn\s+cứ|(?:quy\s+định|nêu|được\s+quy\s+định)\s+(?:tại|ở))(?!\w)")
# A past amendment named in passing ("đã được sửa đổi", "… được sửa đổi bởi/theo/tại …"), not a passive instruction
# ("… được thay bằng …", "… được sửa đổi như sau").
_PAST_BEFORE = re.compile(r"(?<!\w)(?:(?i:đã)(?:\s+(?i:được|bị))?|(?i:về\s+việc))\s*$")   # also a title "… về việc sửa đổi …"
_PAST_AFTER = re.compile(r"^\s*,?\s*(?:(?i:bổ\s+sung|thay\s+thế)\s*)?(?:(?i:một\s+số\s+điều)\s+)?(?i:bởi|theo|tại)(?!\w)")


def _past(text: str, verb: re.Match[str]) -> bool:
    return bool(_PAST_BEFORE.search(text, max(0, verb.start() - 16), verb.start())
                or _PAST_AFTER.match(text[verb.end():verb.end() + 40]))
_SENTENCE_BREAK = re.compile(r"[.;:!?](?:\s|$)")


def _unrecognized(rest: str) -> bool:
    """A line of an amending article, outside new text, that the reader did not take as an instruction although it has
    an amending verb (not a past amendment named in passing) right next to a unit that is not the acting text's own:
    "<verb> … <unit>" with a short object between them ("Xóa Điều 4", "Đình chỉ thi hành khoản 2 Điều 5", "Thay cụm
    từ “…” bằng “…” tại khoản 2 Điều 5") or "<unit> … <verb>" ("Khoản 1 Điều 23 sửa đổi như sau", "Đoạn 2 Điều 55 được
    sửa đổi"). A verb deep in a sentence about something else ("… phải nộp phí thẩm định yêu cầu sửa đổi văn bằng …
    theo quy định tại khoản 3 Điều 97 …") is subject matter, not an instruction."""
    text = _mask_titles(_mask_history(_mask_parens(_instruction_text(rest))))  # a cited title's verbs are no instruction
    verbs = [m for m in _GUARD_VERB.finditer(text) if not _past(text, m)]
    if not verbs:
        return False
    parsed = _parse_units(text, _doc_refs(text), "amended")
    if not any(not u.dropped for u in parsed.units) and not parsed.dangling:
        return False
    short = _QUOTED_SPAN.sub("⟨⟩", text)        # quoted words, however long, are one object
    for ref in reversed(_doc_refs(short)):      # and so is a document named by number between verb and units
        if ref.target is not None and ref.target.number:
            short = short[:ref.start] + "§" + short[ref.end:]
    tokens = [m for m in _TOKEN_RE.finditer(short) if m.lastgroup in _NUMBERED]
    for verb in _GUARD_VERB.finditer(short):
        if _past(short, verb):
            continue
        after = next((t for t in tokens if t.start() >= verb.end()), None)
        before = next((t for t in reversed(tokens) if t.end() <= verb.start()), None)
        if after is not None and after.start() - verb.end() <= 90 and not _SENTENCE_BREAK.search(
                short, verb.end(), after.start()) and not _REFERENCE.search(short, verb.end(), after.start()):
            return True
        if before is not None and verb.start() - before.end() <= 60 and not _SENTENCE_BREAK.search(
                short, before.end(), verb.start()):
            return True
    return False


def _article_instructions(art: _Article) -> list[_Instr]:
    """The instructions of one article; amending articles read all, the others only explicit ones."""
    out: list[_Instr] = []
    amend = art.kind == "amend"
    stack: list[_Instr] = []
    last_item: int | None = None
    last_sub: str | None = None
    sub_list = False                # a lettered item came since the last numbered one: unmarked lines continue its list
    block: _Block | None = None
    intro: _Instr | None = None     # the last instruction that ends with ":" and opened no new text
    if amend and (_TOKEN_RE.search(_instruction_text(art.heading)) or _LIST_INTRO.match(_mask_quotes(art.heading))
                  and _list_follows(art.lines)):
        # (a heading that introduces a list of documents or units, "Bãi bỏ toàn bộ các văn bản sau đây:", is their
        # parent: a whole document listed is reported, AO-6)
        head = _Instr(0, art.heading, art.number, None, None, art.target, attached=art.attached)
        out.append(head)
        stack.append(head)
        depth = _quote_depth(art.heading)
        if depth:
            block = _Block(True, depth, 0, fresh=False)
        elif _INTRO_END.search(_mask_quotes(art.heading)):
            block = _opens_block(art.heading, 0, art.lines[0] if art.lines else None, None)
        head.has_text = block is not None
    # a heading that is a whole instruction on its units, with no "như sau:" and no list announced: what follows it,
    # unless some line reads as an instruction, is the unit's new text (unquoted), not instructions nobody read
    head_alone = bool(out) and not out[0].has_text and not _INTRO_END.search(_mask_quotes(art.heading)) and bool(
        _LEAD_VERB.match(_mask_quotes(art.heading)))
    lines = _run_on_items(art.lines)
    masked_head = _mask_quotes(art.heading)
    if not amend and _UNIT_LEAD.match(masked_head) and _passive(masked_head[:400]):
        lines = [art.heading, *lines]   # "Điều 2. Khoản 3 Điều 4 của Điều lệ … được sửa đổi như sau: …" (ADJ-5)
    for idx, line in enumerate(lines):
        if _NOI_NHAN.match(line):
            break
        mk = _MARKER.match(line)
        level, item, sub = 1, None, None
        if mk and mk.group("item"):
            item = mk.group("item")
        elif mk and mk.group("sub"):
            level, sub = 2, mk.group("sub")
        elif mk and mk.group("dash"):
            level = 3
        rest = line[mk.end():] if mk else line
        if item and (twice := _REPEATED_ITEM.match(rest)) and twice.group(1) == item:
            rest = rest[twice.end():]   # "3. 3. Sửa đổi …": the marker written twice
        if block is not None:
            ends = False
            if block.fresh:
                block.fresh = False
                if line[:1] in _OPENING + '"':
                    block.quoted = True
                    block.depth = _quote_depth(line)
                    if block.depth == 0:
                        block = None
                    continue
                ends = _ends_block(level, item, sub, rest, block, last_item, last_sub)
            else:
                ends = _ends_block(level, item, sub, rest, block, last_item, last_sub)
                if not ends and block.quoted:
                    block.depth = _quote_depth(line, block.depth)
            if not ends:
                if amend and _hidden_instruction(item, rest, block, last_item):
                    # one of the acting text's own instructions, by its number and words, hidden in new text (a quote
                    # never closed, an item the reader missed): reported, so its pair is never "parsed" on silence
                    out.append(_Instr(level, rest, art.number, item, None, art.target, parent=_parent_for(stack, level),
                                      attached=art.attached, unrecognized=True))
                if item is not None:
                    block.inner = _int(item)
                if block.quoted and block.depth == 0:
                    block = None
                continue
            block = None
        if _CHAPTER.match(line):
            continue
        masked = _mask_quotes(rest)
        if mk is None and intro is not None:
            level = intro.level + 1  # an unmarked line right after an intro: an item of its list
        elif mk is None and _INTRO_END.search(masked) and (_instr_like(rest) or _LIST_INTRO.match(masked)) and (
                not any(t.lastgroup in _NUMBERED for t in _TOKEN_RE.finditer(_instruction_text(rest)))
                or _marked_instruction(lines[idx + 1] if idx + 1 < len(lines) else "")):
            level = 0               # an unmarked intro ("Bãi bỏ các quy định sau:"): what follows is its list
        elif mk is not None and intro is not None and level <= intro.level:
            intro = None
        if mk is None and level == 1 and sub_list and _list_line(rest, lines[idx + 1] if idx + 1 < len(lines) else ""):
            # an unmarked instruction on units among a numbered item's lettered items ("b) Thay thế cụm từ …" then
            # more "Thay thế cụm từ … tại khoản 2 Điều 19" lines, then "c) …"): one more line of that item's list, so
            # it and the lettered items after it keep the item's document (FIX-VERD-2: "2. … của Nghị định số B …" then
            # "đ) Bãi bỏ …" went to the heading's first). A line that is no instruction on units (a bare unit list, a
            # heading, an item whose number was glued to the line before it, "Thay thế … tại Thông tư số …" then "a)")
            # keeps its place.
            level = 2
        if mk is None and _closing_heading(rest):
            continue                # the acting text's own closing article (or new text), never an instruction here
        parent = _parent_for(stack, level)
        inherit: str | None = None
        narrowed = report = False
        place = _ITEM_PLACE.match(masked)   # "2. Điều 12. Cờ Thi đua, bãi bỏ điểm b …": the article is a place (AS-9)
        cut = place.end() if place else 0
        like = _instr_like(rest[cut:])
        if not like and parent is not None and _bare_units(masked) and not (parent.opaque or parent.unrecognized):
            # (a line the reader did not read hands no operation to the lines under it)
            inherit, narrowed = _parent_inherit(parent)
            if inherit == "except":
                continue            # an exception of the parent's repeal: it stays, no instruction
            if inherit in ("mixed", "complete"):
                inherit = None      # the parent hands no operation: the line is reported, not read (FZ-2, FZ-3)
                report = any(t.lastgroup in _NUMBERED for t in _TOKEN_RE.finditer(_instruction_text(rest)))
            if masked.startswith("⟨") and (inherit != "wording" or not _INTRO_END.search(_mask_quotes(parent.text))):
                inherit, report = None, False   # quoted text is new text, except as an item under a wording list intro
            like = inherit is not None
        unrecognized = False
        if not like:
            if not (report or amend and _unrecognized(rest)):
                if item is not None and not _CHAPTER.match(rest) and _int(item) == (last_item or 0) + 1:
                    # the acting text's next item, in a form the reader does not know ("2. Điều chỉnh một số nội dung
                    # sau:"): it keeps its place, so the lettered lines under it are never the item before's (FZ-2)
                    while stack and stack[-1].level >= 1:
                        stack.pop()
                    stack.append(_Instr(1, rest, art.number, item, None, art.target, parent=_parent_for(stack, 1),
                                        attached=art.attached, opaque=True))
                    last_item, last_sub, sub_list = _int(item), None, False
                continue
            unrecognized = True     # reported, not read: its pair can't be "parsed" (the recall guard); it keeps its
                                    # place in the structure, so its list and its new text stay its own
        if not amend and not inherit and not unrecognized and not (
                _STRONG_LEAD.match(masked) or _EXPIRY_INTRO.search(masked) or _LIST_INTRO.match(masked)
                or (_UNIT_LEAD.match(masked) and _passive(masked[:400]))
                or (_SELF_REPLACES.match(masked) and any(t.lastgroup in _NUMBERED for t in _TOKEN_RE.finditer(masked)))
                or _repeal_line(masked) or _whole_line(masked)):
            continue
        if item:
            last_item, last_sub, sub_list = _int(item), None, False
        elif level == 2:
            last_sub = sub
            sub_list = sub_list or sub is not None
        if art.kind == "effect":    # one sentence each; the next ones are read by _effect_repeals
            rest = _PERIOD_SPLIT.split(rest, maxsplit=1)[0]
        instr = _Instr(level, rest, art.number, item, sub, art.target, parent=parent, inherit_op=inherit,
                       inherit_narrowed=narrowed, explicit_only=not amend, attached=art.attached,
                       unrecognized=unrecognized, place=place.group("n") if place else None, cut=cut)
        instr.own_date = _inline_date(rest)
        if level > 1 and parent is not None:
            instr.item = parent.item
        if parent is not None and not unrecognized:     # a line not read never makes its parent a mere intro
            parent.children.append(instr)
        out.append(instr)
        while stack and stack[-1].level >= level:
            stack.pop()
        stack.append(instr)
        block = _opens_block(rest, level, lines[idx + 1] if idx + 1 < len(lines) else None, inherit)
        instr.has_text = block is not None
        if block is None and _INTRO_END.search(masked):
            intro = instr
        elif block is not None:
            intro = None
    if head_alone and not any(i.level and not i.unrecognized for i in out):
        out = [i for i in out if not i.unrecognized]   # "Điều 12. Sửa đổi, bổ sung Điều 110": the body is its new text
    if art.kind == "effect":
        out.extend(_effect_repeals(art))
    return out


# An item that opens with its article's heading as a place ("2. Điều 12. Cờ Thi đua mẫu, bãi bỏ Điểm b, Khoản 2 “…”"): the
# units after the item's verb are that article's, and the heading names no object of the verb (AS-9).
_ITEM_PLACE = re.compile(r"^(?:Điều|ĐIỀU)\s+(?P<n>\d{1,3}[a-zđ]?)\s*[.:]\s+[^.;:⟨]{1,150}?,\s*(?=(?i:sửa\s+đổi|bổ\s+sung|"
                         r"bãi\s+bỏ|hủy\s+bỏ|huỷ\s+bỏ|thay\s+thế|bỏ)(?!\w))")
# Outside amending articles: a repeal whose object lists units with their documents and whole documents ("Bãi bỏ Thông tư
# số A …; Khoản 2 Điều 4 Thông tư số B …"), and a whole document repealed or replaced ("Quyết định này thay thế Quyết
# định số …", "Bãi bỏ Thông tư số …"), which is reported for its target (AO-6).
_REPEAL_LEAD = re.compile(_LEAD + r"(?i:bãi\s+bỏ|hủy\s+bỏ|huỷ\s+bỏ|bỏ)(?!\w)")
_WHOLE_LEAD = re.compile(_LEAD + r"(?:(?i:bãi\s+bỏ|hủy\s+bỏ|huỷ\s+bỏ|thay\s+thế)\s+(?:(?i:toàn\s+bộ)\s+)?(?:(?i:các)\s+)?"
                         r"(?:(?i:" + _TYPE_ALT + r")|(?i:văn\s+bản))(?!\w))")


def _repeal_line(masked: str) -> bool:
    return bool(_REPEAL_LEAD.match(masked)) and any(t.lastgroup in _NUMBERED for t in _TOKEN_RE.finditer(
        _instruction_text(masked))) and bool(_DOC_NUM_RE.search(masked))


def _whole_line(masked: str) -> bool:
    return bool(_WHOLE_LEAD.match(masked)) and bool(_DOC_NUM_RE.search(masked))


# Old-style items run on in one line ("1- Nghị định này thay thế …. 2- Khoản c Điều 4 … được sửa lại: …"): each starts
# its own line (ADJ-5).
_RUN_ON = re.compile(r"(?<=[.;])\s+(?=(\d{1,2})-\s+[" + _UPPER + r"])")


def _run_on_items(lines: list[str]) -> list[str]:
    out: list[str] = []
    for line in lines:
        first = re.match(r"(\d{1,2})-\s", line)
        if first is None or not _RUN_ON.search(line):
            out.append(line)
            continue
        expect, start = int(first.group(1)) + 1, 0
        for m in _RUN_ON.finditer(line):
            if int(m.group(1)) == expect and _quote_depth(line[:m.start()]) == 0:
                out.append(line[start:m.start()].rstrip())
                start, expect = m.end(), expect + 1
        out.append(line[start:])
    return out


def _list_follows(lines: list[str]) -> bool:
    """The first line of an article is an item that lists a numbered document or units ("1. Thông tư số …;")."""
    if not lines:
        return False
    mk = _MARKER.match(lines[0])
    rest = _mask_quotes(lines[0][mk.end():] if mk else lines[0])
    return mk is not None and not _instr_like(rest) and bool(_DOC_NUM_RE.match(rest) or _UNIT_LEAD.match(rest))


def _list_line(rest: str, next_line: str) -> bool:
    """An unmarked line that continues a lettered list: an instruction that names numbered units, not followed by a
    lettered list of its own (a restart at "a)")."""
    if not _instr_like(rest) or not any(t.lastgroup in _NUMBERED for t in _TOKEN_RE.finditer(_instruction_text(rest))):
        return False
    mk = _MARKER.match(next_line)
    return not (mk is not None and mk.group("sub") is not None and mk.group("sub").lower() == "a")


def _marked_instruction(line: str) -> bool:
    """A numbered, lettered or dashed line that starts like an instruction ("1. Bổ sung điểm d …")."""
    mk = _MARKER.match(line)
    return bool(mk and _instr_like(line[mk.end():]))


def _parent_for(stack: list[_Instr], level: int) -> _Instr | None:
    for cand in reversed(stack):
        if cand.level < level:
            return None if cand.has_text else cand
    return None


def _opens_block(rest: str, level: int, next_line: str | None, inherit: str | None) -> _Block | None:
    """The new text an instruction line introduces: on the same line after "như sau:", or on the next lines."""
    if inherit is not None:
        return None
    masked = _mask_quotes(rest)
    nhu_sau = _NHU_SAU.search(masked)
    depth = _quote_depth(rest)
    if depth:
        return _Block(True, depth, level, fresh=False)
    if nhu_sau and masked[nhu_sau.end():].strip(" .;,⟨⟩"):
        return None                 # the new text sits on this line, quotes closed
    if not _INTRO_END.search(masked):
        return None
    if next_line is not None:
        mk = _MARKER.match(next_line)
        nrest = next_line[mk.end():] if mk else next_line
        child_level = 2 if mk and mk.group("sub") else 3 if mk and mk.group("dash") else 1 if mk else level + 1
        nmasked = _mask_quotes(nrest)
        op = _parent_op(_Instr(1, rest, None, None, None, None))
        if child_level > level and (_instr_like(nrest) or _bare_units(nmasked) and op is not None
                                    and (op == "wording" or not nmasked.startswith("⟨"))) and not (
                nmasked.startswith("⟨") and _NHU_SAU.search(masked)):
            return None             # sub-instructions follow
    return _Block(False, 0, level)


_REPEATED_ITEM = re.compile(r"^(\d{1,3})\s*[.)]\s+")


def _outer_instruction(rest: str) -> bool:
    """A line that starts like one of the acting text's own instructions: a verb first ("Sửa đổi khoản 2 Điều 10 …"),
    or units then a passive or older active verb ("Điều 61 được sửa đổi như sau:")."""
    masked = _mask_quotes(rest)
    return bool(_LEAD_VERB.match(masked) or _UNIT_LEAD.match(masked) and (
        _passive(masked[:400]) or _bare_active(masked[:400])))


# An instruction beyond doubt: its verb's object is a unit or words ("Sửa đổi khoản 2 Điều 10", "Thay thế cụm từ …"),
# or it introduces new text ("… như sau:"), or units lead to a passive verb ("Điều 61 được sửa đổi như sau:").
_ONE_VERB = (r"(?i:sửa\s+đổi|sửa\s+lại|bổ\s+sung|bãi\s+bỏ|hủy\s+bỏ|huỷ\s+bỏ|thay\s+thế|đính\s+chính|bỏ|" + _THAY_UNIT + "|"
             + _HUY_UNIT + r")(?!\w)")
_STRONG_LEAD_VERB = re.compile(_LEAD + _ONE_VERB + r"(?:\s*,?\s*(?:(?i:và)\s+)?" + _ONE_VERB + r")*\s+(?:(?i:thêm|lại)\s+)?"
                               r"(?:(?i:các|một\s+số|toàn\s+bộ|tên|nội\s+dung)\s+)?(?:(?i:của|tại)\s+)?(?i:điều\s+\d|khoản\s+\d|"
                               r"điểm\s+[a-zđ]\d?(?!\w)|tiết\s+[\da-zđ]|đoạn|câu|gạch\s+đầu\s+dòng|cụm\s+từ|từ\s*⟨|⟨|phụ\s+lục|"
                               r"chương|mục|phần\s+[IVXLC\d]|điều|khoản|điểm)")


def _strong_instruction(rest: str) -> bool:
    masked = _mask_quotes(rest)
    if _STRONG_LEAD_VERB.match(masked):
        return True
    if _LEAD_VERB.match(masked):
        return bool(_NHU_SAU.search(masked))
    return bool(_UNIT_LEAD.match(masked) and (_passive(masked[:400]) or _bare_active(masked[:400])))


def _hidden_instruction(item: str | None, rest: str, block: _Block, last_item: int | None) -> bool:
    """A line kept inside new text that numbers itself as a later instruction of the acting text and starts like one:
    two or more after the last one read, unless it goes on with the new text's own numbering; or, in new text without
    quotes, the very next number in a form the reader does not take for sure ("2. Xóa bỏ nội dung Điều 9." after
    the new text's "1. …")."""
    if item is None or last_item is None or block.level < 1:
        return False
    step = _int(item) - last_item
    if step == 1:
        return not block.quoted and _unrecognized(rest)
    return step >= 2 and (block.inner is None or _int(item) != block.inner + 1) and _outer_instruction(rest)


def _ends_block(level: int, item: str | None, sub: str | None, rest: str, block: _Block,
                last_item: int | None, last_sub: str | None) -> bool:
    """Whether a line inside new text is the next instruction instead (the quote was never closed, or there was
    none): the expected next number or letter at the block's level or above, starting like an instruction. In new
    text without quotes, the next number may also be an instruction in a form the reader does not know ("6. Xóa
    Điều 4.", then reported), and a number one or two further on that starts like an instruction ("7. Sửa đổi khoản 2
    Điều 10" after item 5: item 6 was missed) goes on with the acting text's items, unless it goes on with the new
    text's own numbering."""
    if rest[:1] in _OPENING + '"':
        return False
    if item is not None:
        if last_item is None or block.level < 1:
            return False
        step = _int(item) - last_item
        if not 1 <= step <= 3 or step > 1 and block.quoted:
            return False
        if block.quoted and _quote_depth(rest, block.depth) < block.depth:
            return False            # it closes the quote: the new text's own last line
        if step == 1 and block.inner is not None and _int(item) == block.inner + 1:
            return _strong_instruction(rest)    # the new text's own next number too: only a sure instruction ends it
        if step == 1:
            return _instr_like(rest) or not block.quoted and _unrecognized(rest)
        return _strong_instruction(rest) or (block.inner is None or _int(item) != block.inner + 1) and (
            _outer_instruction(rest))
    if sub is None and level != 3:
        return False
    if block.quoted and _quote_depth(rest, block.depth) < block.depth:
        return False                # it closes the quote: the new text's own last line
    if not _instr_like(rest):
        return False
    if sub is not None:
        return block.level >= 2 and sub == _next_letter(last_sub)
    if level == 3:
        return block.level >= 3 and not block.quoted
    return False


_EFFECT_REPEAL = re.compile(r"(?<!\w)(?i:bãi\s+bỏ|hủy\s+bỏ|huỷ\s+bỏ)(?!\w)")
# What a repeal inside a sentence must take as its object: the units themselves ("bãi bỏ Điều 5, khoản 2 Điều 7 …",
# "bãi bỏ các quy định tại Điều 5 …"), not a reference after other words ("hủy bỏ hiệu lực giấy … theo quy định tại …").
_REPEAL_OBJECT = re.compile(r"\s+(?:(?i:các|một\s+số|toàn\s+bộ)\s+)?(?:(?i:phần|quy\s+định|nội\s+dung)(?!\w)[^;:]{0,150}?"
                            r"\s(?i:tại|ở)\s+)?(?i:điều|khoản|điểm|chương|mục)\s")
# An expiry inside a condition is not a repeal ("Trường hợp quy định tại khoản 1 Điều 20 … thì … giấy phép hết
# hiệu lực"); words of a cited document's title after the units don't count ("… đối với trường hợp …").
_CONDITIONAL = re.compile(r"(?<!\w)(?i:thì|nếu|khi|trường\s+hợp)(?!\w)")
_CONSEQUENCE = re.compile(r"(?<!\w)(?i:thì|nếu)(?!\w)")
# ... whose subject is a legal object: "Các quy định tại …", "Điều 5 …", "Thông tư số … và Điều 2 …", "Danh mục …".
_EXPIRY_START = re.compile(r"^\s*(?:(?i:kể\s+từ\s+ngày)[^,;]{0,100},\s*)?(?:(?i:các|những|toàn\s+bộ|riêng|một\s+số|từ)\s+)?"
                           r"(?:(?i:quy\s+định|nội\s+dung|văn\s+bản|điều|khoản|điểm|chương|mục|phần|phụ\s+lục|danh\s+mục|"
                           r"mẫu|biểu|" + _TYPE_ALT + r"))(?!\w)")
_EXPIRE = re.compile(r"(?<!\w)(?<!(?i:ngày)\s)(?i:hết\s+hiệu\s+lực|không\s+còn\s+hiệu\s+lực)(?!\w)")
_PERIOD_SPLIT = re.compile(r"(?<=\.)\s+(?=[" + _UPPER + r"])")
_SENTENCE_SPLIT = re.compile(r"(?<=[.;])\s+(?=[" + _UPPER + r"\d])|;\s*")


def _effect_sentences(text: str) -> list[str]:
    """The sentences of an effect article's line, cut at each sentence end and each ";"; the items of one list ended by
    one expiry verb ("Nghị định số A …; Khoản 2 Điều 4 Nghị định số B …; Nghị định số C … hết hiệu lực …") each take
    that verb, with its date, so it reaches every item: an item with no verb of its own that names a numbered document
    or a unit (ADJ-4)."""
    out: list[str] = []
    for sentence in _PERIOD_SPLIT_DIGIT.split(text):
        held: list[str] = []
        for seg in _SEMI_SPLIT.split(sentence):
            ms = _mask_quotes(seg)
            if not (_EFFECT_REPEAL.search(ms) or _EXPIRE.search(ms)) and _LIST_ITEM.match(ms):
                held.append(seg)
                continue
            exp = _EXPIRE.search(ms)
            if held and exp is not None and not _EFFECT_REPEAL.search(ms, 0, exp.start()):
                out.extend(f"{h} {seg[exp.start():]}" for h in held)   # each item with the list's closing verb
            else:
                out.extend(held)
            out.append(seg)
            held = []
        out.extend(held)
    return out


_PERIOD_SPLIT_DIGIT = re.compile(r"(?<=[.])\s+(?=[" + _UPPER + r"\d])")
_SEMI_SPLIT = re.compile(r";\s*")
_LIST_ITEM = re.compile(r"^\s*(?:(?i:toàn\s+bộ|các)\s+)?(?:(?i:" + _TYPE_ALT + r")\s+(?:[^\d;:⟨]{0,90}?\s*)?(?i:số)\s*:?\s*\d"
                        r"|(?i:điều|khoản)\s+\d|(?i:điểm)\s+[a-zđ](?!\w))")


def _effect_repeals(art: _Article) -> list[_Instr]:
    """Repeals inside sentences of an effect article ("… và bãi bỏ Điều 5 Nghị định số …", "Điều 7 Nghị định số
    … hết hiệu lực …"), beyond the lines that start with a verb; a whole document that expires is reported for its
    target ("Quyết định số … hết hiệu lực kể từ …", AO-6)."""
    out: list[_Instr] = []
    for line in [art.heading, *art.lines]:
        mk = _MARKER.match(line)
        rest = line[mk.end():] if mk else line
        if _instr_like(rest) and line is not art.heading:   # its first sentence is a line instruction already
            sentences = [x for later in _PERIOD_SPLIT.split(rest)[1:] for x in _effect_sentences(later)]
        else:
            sentences = _effect_sentences(rest)
        for sentence in sentences:
            ms = _mask_titles(_mask_quotes(sentence))   # (PT, FZ-4: a cited title's "bãi bỏ" is no repeal; same length)
            rep = _EFFECT_REPEAL.search(ms)
            if rep and _REPEAL_OBJECT.match(ms, rep.end()):
                out.append(_Instr(1, sentence[rep.start():], art.number, None, None, None, explicit_only=True,
                                  own_date=_own_date(ms[rep.end():])))
                continue
            exp = _EXPIRE.search(ms)
            first = _TOKEN_RE.search(ms[:exp.start()]) if exp else None
            if (exp and first and _EXPIRY_START.match(ms) and not _CONDITIONAL.search(ms[:first.start()])
                    and not _CONSEQUENCE.search(ms[first.start():exp.start()])):
                out.append(_Instr(1, sentence[:exp.end()], art.number, None, None, None, explicit_only=True,
                                  own_date=_own_date(ms[exp.end():])))
            elif exp and first is None and _DOC_NUM_RE.match(ms.lstrip()) and not _CONDITIONAL.search(ms[:exp.start()]):
                out.append(_Instr(1, sentence[:exp.end()], art.number, None, None, None, explicit_only=True))
    return out


# --- per-instruction effective dates ------------------------------------------------------------------------------
_EFFECT_DATE = re.compile(r"(?i:có\s+hiệu\s+lực(?:\s+thi\s+hành)?|được\s+áp\s+dụng|áp\s+dụng)\s*(?i:kể\s+)?(?i:từ)\s*"
                          r"(?i:ngày)\s*(?P<d>\d{1,2})\s*(?:(?i:tháng)\s*(?P<m>\d{1,2})\s*(?i:năm)\s*(?P<y>\d{4})|"
                          r"[/.\-]\s*(?P<m2>\d{1,2})\s*[/.\-]\s*(?P<y2>\d{4}))")


_FROM_DATE = re.compile(r"(?<!\w)(?i:kể\s+)?(?i:từ)\s+(?i:ngày)\s*(?P<d>\d{1,2})\s*(?:(?i:tháng)\s*(?P<m>\d{1,2})\s*(?i:năm)\s*"
                        r"(?P<y>\d{4})|[/.\-]\s*(?P<m2>\d{1,2})\s*[/.\-]\s*(?P<y2>\d{4}))")


_DATE_VALUE = (r"(?i:ngày)\s*(?P<d>\d{1,2})\s*(?:(?i:tháng)\s*(?P<m>\d{1,2})\s*(?i:năm)\s*(?P<y>\d{4})|[/.\-]\s*"
               r"(?P<m2>\d{1,2})\s*[/.\-]\s*(?P<y2>\d{4}))")
# An instruction's own date, where it writes one: before its verb ("Kể từ ngày 01/7/2031, bãi bỏ …"), right after an
# expiry or repeal verb ("… hết hiệu lực thi hành kể từ ngày …", "Bãi bỏ từ ngày …"), or at its end ("Bãi bỏ khoản 2
# Điều 5 Nghị định số … kể từ ngày 01 tháng 7 năm 2031.").
_LEADING_DATE = re.compile(r"^\s*(?i:kể\s+)?(?i:từ)\s+" + _DATE_VALUE + r"\s*,")
_VERB_DATE = re.compile(r"(?<!\w)(?:(?i:hết|không\s+còn)\s+(?i:hiệu\s+lực)(?:\s+(?i:thi\s+hành))?|(?:(?i:bị|được)\s+)?"
                        r"(?i:bãi\s+bỏ|hủy\s+bỏ|huỷ\s+bỏ))\s*,?\s*(?i:kể\s+)?(?i:từ)\s+" + _DATE_VALUE)
_TRAILING_DATE = re.compile(r"(?<!\w)(?i:kể\s+)?(?i:từ)\s+" + _DATE_VALUE + r"\s*[.;,:]?\s*$")
# ... but not a date of a cited title ("… một số điều có hiệu lực từ ngày … của Luật …") or of the text it changes.
_EFFECT_WORDS = re.compile(r"(?i:có\s+hiệu\s+lực|áp\s+dụng)(?:\s+(?i:thi\s+hành))?\s*$")


def _inline_date(rest: str) -> str | None:
    """The date an instruction line gives its own units when it writes one (see ``_VERB_DATE``); never a date inside
    quotes, new text, a cited title ("… có hiệu lực từ ngày … của Luật …") or the middle of a sentence."""
    masked = _mask_quotes(rest)
    lead = _LEADING_DATE.match(masked)
    if lead and _GUARD_VERB.search(masked, lead.end()):
        return _date_of(lead)
    verb = _VERB_DATE.search(masked)
    if verb:
        return _date_of(verb)
    text = _instruction_text(rest).rstrip()
    trail = _TRAILING_DATE.search(text)
    if trail is None or _EFFECT_WORDS.search(text[:trail.start()]) or not _TOKEN_RE.search(text[:trail.start()]):
        return None
    return _date_of(trail)


def _own_date(after: str) -> str | None:
    """"… hết hiệu lực (thi hành) kể từ ngày 01 tháng 01 năm 2025": the date right after a closing-article repeal."""
    m = _FROM_DATE.match(after.lstrip(" ,") if not after.lstrip().lower().startswith("thi hành") else
                         after.lstrip()[len("thi hành"):].lstrip(" ,"))
    return _date_of(m) if m else None


# The subject of an instruction's own date is the units: "(Riêng) (các) quy định tại khoản 2 Điều 1", "Điều 2 của
# Luật này", after "trừ (trường hợp)".
_DATE_SUBJECT = re.compile(r"^\s*(?:(?i:riêng|đối\s+với)\s+)?(?:(?i:trường\s+hợp)\s+)?(?:(?i:các|những)\s+)?"
                           r"(?:(?i:quy\s+định|nội\s+dung)(?:\s+(?i:sửa\s+đổi,?\s*bổ\s+sung|sửa\s+đổi|bổ\s+sung))?"
                           r"\s+(?i:tại|ở)\s+)?(?:(?i:các|những)\s+)?(?i:điều|khoản|điểm)\s")


def _instruction_dates(effects: list[tuple[str, list[str]]]) -> list[tuple[tuple[str, str | None, str | None], str]]:
    """[((acting article, clause, point), date)] from "Quy định tại khoản 3 Điều 52 của Nghị định này có hiệu lực
    từ ngày …" in the effect articles (units of the acting text only)."""
    found: list[tuple[tuple[str, str | None, str | None], str]] = []
    for _number, body in effects:
        for line in body:
            mk = _MARKER.match(line)
            rest = _mask_quotes(line[mk.end():] if mk else line)
            for m in _EFFECT_DATE.finditer(rest):
                date = _date_of(m)
                if not date:
                    continue
                head = rest[:m.start()]
                low = head.lower()
                start = max((i + len(sep) for sep in (". ", ";", "trừ ") if (i := low.rfind(sep)) >= 0), default=0)
                subject = _mask_parens(head[start:])
                if not _DATE_SUBJECT.match(subject):
                    continue        # "Thẩm quyền … quy định tại Điều 2 …": a part of the units, not their date
                refs = _doc_refs(subject)
                if any(r.target is not None for r in refs):
                    # another document's provisions, unless they say which unit of this text amends them ("Quy định
                    # tại khoản 1 Điều 15 của Thông tư số X (được sửa đổi, bổ sung tại khoản 2 Điều 1 của Thông tư
                    # này) có hiệu lực …": the date of this text's khoản 2 Điều 1, AO-2)
                    here = _AMENDED_HERE.search(head[start:])
                    if here is None:
                        continue
                    subject = here.group("units")
                    refs = _doc_refs(subject)
                    if any(r.target is not None for r in refs):
                        continue
                for u in _parse_units(subject, refs, "amended").units:
                    found.append(((u.art, u.clause, u.point), date))
    return found


_AMENDED_HERE = re.compile(r"\(\s*(?:(?i:đã)\s+)?(?i:được)\s+(?i:sửa\s+đổi(?:\s*,\s*bổ\s+sung)?|bổ\s+sung|thay\s+thế)\s+"
                           r"(?i:tại|bởi|theo)\s+(?P<units>[^()]{1,120}?)\s+(?i:của)\s+(?:(?i:" + _TYPE_ALT + r")|"
                           r"(?i:văn\s+bản))\s+(?i:này)\s*\)")


def _date_for(instr: _Instr, dates: list[tuple[tuple[str, str | None, str | None], str]]) -> str | None:
    for (art, clause, point), date in dates:
        if art == instr.acting_article and clause in (None, instr.item) and point in (None, instr.sub):
            return date
    return None


# --- assembly -----------------------------------------------------------------------------------------------------
@dataclass
class _Acc:
    target: TargetRef
    changes: list[tuple[ParsedChange, _Instr]] = field(default_factory=list)
    items: int = 0
    unparsed: list[tuple[str, _Instr]] = field(default_factory=list)
    seen: set[ParsedChange] = field(default_factory=set)
    renumbered: set[str] = field(default_factory=set)   # articles whose units move to other numbers

    def add(self, change: ParsedChange, instr: _Instr) -> None:
        """A change, once per target (text order): lists and ranges repeated over the text cost their distinct units."""
        if change not in self.seen:
            self.seen.add(change)
            self.changes.append((change, instr))


def _context(instr: _Instr) -> tuple[str | None, str | None, str | None, set[str]]:
    """The (article, clause, point) an instruction's bare clauses and points belong to: its parents' single unit, or the
    article a parent intro names ("Sửa đổi, bổ sung một số khoản của Điều 3 như sau:"), with a clause a nearer parent
    names ("Sửa đổi, bổ sung một số điểm của khoản 7"); and the parents' flags."""
    flags: set[str] = set()
    clause: str | None = None
    if instr.place is not None:         # "2. Điều 12. Tên, bãi bỏ điểm b, khoản 2 …": Điều 12's (AS-9)
        return instr.place, None, None, flags
    p = instr.parent
    while p is not None:
        parsed = _units_of(p)
        flags |= parsed.flags
        units = [u for u in parsed.units if not u.dropped]
        if not units and p.place is not None:
            return p.place, clause, None, flags
        arts = {u.art for u in units}
        if len(arts) > 1:
            return None, None, None, flags
        if arts:
            if clause is not None:
                return next(iter(arts)), clause, None, flags
            clauses = {u.clause for u in units}
            unit_clause = next(iter(clauses)) if len(clauses) == 1 else None
            points = {u.point for u in units}
            point = next(iter(points)) if unit_clause and len(points) == 1 else None
            return next(iter(arts)), unit_clause, point, flags
        named = {c for c, _point, _op in parsed.dangling}
        if clause is None and len(named) == 1 and None not in named:
            clause = next(iter(named))
        p = p.parent
    return None, None, None, flags


# (only units in the list before "của Phụ lục": "tại các điều, khoản và mẫu của Phụ lục" names the document's own
# articles and the annex's forms, and each sub-item decides, ADJ-1)
_ANNEX_SCOPE = re.compile(r"(?<!\w)(?i:điều|khoản|điểm)(?!\w)(?:[\s,.\d]|(?i:điều|khoản|điểm|tiết|mục|các|và|hoặc|số)(?!\w)|"
                          r"[a-zđ](?!\w)){0,60}?(?<!\w)(?i:của|tại|thuộc)\s+(?:(?i:các)\s+)?(?i:phụ\s+lục)(?!\w)")


def _annex_scope(instr: _Instr) -> bool:
    """A parent says its sub-instructions change an annex ("Thay cụm từ tại một số điều, khoản của Phụ lục sau:")."""
    p = instr.parent
    while p is not None:
        if _ANNEX_SCOPE.search(_mask_quotes(p.text)):
            return True
        p = p.parent
    return False


_ARTICLE_PART = re.compile(r"(?<!\w)(?i:(?:tên|tiêu\s+đề)(?:\s+gọi)?(?:\s+của)?\s+điều|đoạn\s+(?:mở\s+)?đầu)(?!\w)")
_QUOTED_NEW_ARTICLE = re.compile(r"^\s*(?i:bổ\s+sung)\s+(?:(?i:thêm)\s+)?(?=⟨)")
_QUOTED_ARTICLE_NO = re.compile(r"[“\"«]\s*(?:Điều|ĐIỀU)\s+(\d{1,3}[a-zđ]?)\s*[.:]")


def _bare_op(instr: _Instr) -> str | None:
    """The operation of an instruction that names no unit: wording for words and names, amended for added or
    removed sentences, paragraphs and content; None without a verb."""
    verb = _VERB_RE.search(instr.active)
    if verb is None:
        return None
    rest = instr.active[verb.end():]
    if _PHRASE_MARK.search(rest) or _verb_op(verb.group("v")) == "wording" or re.match(
            r"\s*(?i:tên|tiêu\s+đề)(?!\w)", rest):
        return "wording"
    return "amended"


def _reason(parsed: _Units, text: str, parent_flags: set[str]) -> str:
    if "foreign" in parsed.flags:
        return "no_target_doc"
    if all(u.dropped for u in parsed.units) and "annex" in parsed.flags:
        return "annex"
    if "self" in parsed.flags or any(u.dropped for u in parsed.units):
        return "self_reference"
    for flag, reason in (("annex", "annex"), ("sec", "section"), ("chap", "chapter")):
        if flag in parsed.flags:
            return reason
    if _WHOLE_RE.search(text):
        return "whole_document"
    if parsed.dangling:
        for flag, reason in (("annex", "annex"), ("sec", "section"), ("chap", "chapter")):
            if flag in parent_flags:
                return reason
        return "ambiguous"
    return "no_unit"


def parse_document(text: str) -> ParseResult:
    """Article-level changes an amending text makes, grouped by target document (in order of first mention)."""
    return _parse(text, sources=False)[0]


def _parse(text: str, sources: bool = True) -> tuple[ParseResult, list[tuple[list[str], list[str]]]]:
    """The result, and (``sources``) per target the instruction texts behind its changes and its unparsed items (for
    inspection only)."""
    if not text or not text.strip():
        return ParseResult(()), []
    lines = logical_lines(text)
    own = _own_number_key(lines)
    instrs, effects, laws = _walk(lines)
    accs: dict[tuple[str, ...], _Acc] = {}

    numbered: list[TargetRef] = []

    def acc_for(target: TargetRef | None) -> _Acc:
        t = _with_number(target, laws) or TargetRef(None, None, None, None)
        if t.title and not t.number and _SHORT_TITLE.match(t.title):    # "Nghị định 54": numbered in the body?
            if not numbered:
                numbered.extend(x for x in _numbered_laws([i.text for i in instrs]) if not x.title)
            t = _with_number(t, numbered) or t
        if t.number and V.docnum_key(t.number) == own:   # the acting text's own number, not a target
            t = TargetRef(None, None, t.doc_type, t.title) if t.title else TargetRef(None, None, None, None)
        key = _target_key(t)
        if key not in accs:
            accs[key] = _Acc(t)
        return accs[key]

    dates = _instruction_dates(effects)
    for instr in instrs:
        if instr.level == 0 and instr.target is not None:
            acc_for(instr.target)
        if instr.children:
            continue                # a parent intro yields nothing itself (its sub-instructions do)
        _assemble(instr, acc_for, instr.own_date or _parent_date(instr) or _date_for(instr, dates))
        instr.units = None          # a leaf's units are read once: memory follows one instruction, not the text
    targets: list[TargetParse] = []
    provenance: list[tuple[list[str], list[str]]] = []
    described: dict[int, str] = {}
    effective_from = _effective_from(effects)

    def describe(instr: _Instr) -> str:
        if id(instr) not in described:
            described[id(instr)] = _describe(instr)
        return described[id(instr)]

    for acc in accs.values():
        if acc.renumbered:              # a repeal in an article whose numbers move may name what now sits there
            acc.changes = [(replace(ch, op="amended") if ch.op == "repealed" and ch.article_no in acc.renumbered else ch,
                            i) for ch, i in acc.changes]
        targets.append(TargetParse(acc.target, tuple(ch for ch, _ in acc.changes), acc.items,
                                   tuple(r for r, _ in acc.unparsed)))
        if sources:
            provenance.append(([describe(i) for _, i in acc.changes], [f"{r}: {describe(i)}" for r, i in acc.unparsed]))
    return ParseResult(tuple(targets), effective_from=effective_from), provenance


# The acting text's own whole-document effect sentence ("Nghị định này có hiệu lực thi hành (kể) từ ngày …"), not its
# exceptions ("…, trừ quy định tại khoản 2 …", "Riêng Điều 5 có hiệu lực từ …": other subjects) (D11).
# ... also in the formula of a council's resolution, after the day it was passed ("Nghị quyết này đã được Hội đồng nhân
# dân tỉnh … khóa …, kỳ họp thứ … thông qua ngày D1 và có hiệu lực từ ngày D2": D2, AS-6); never across a sentence end
# or a part of the document ("riêng", "trừ", "đối với", a unit)
_NOT_PART = r"(?:(?!(?<!\w)(?i:riêng|trừ|đối\s+với|điều|khoản|điểm)(?!\w))[^;:.])"
_SELF_EFFECT = re.compile(r"(?<!\w)(?:(?i:" + _TYPE_ALT + r")|(?i:văn\s+bản))\s+(?i:này)\s+(?:(?:(?i:sẽ)\s+)?|(?i:đã\s+được)"
                          + _NOT_PART + r"{1,300}?(?<!\w)(?i:thông\s+qua)" + _NOT_PART + r"{0,80}?(?<!\w))(?i:có\s+hiệu\s+lực)"
                          r"(?:\s+(?i:thi\s+hành))?")
_EFFECT_ON = re.compile(r"\s*+,?\s*+(?i:kể\s+)?(?i:từ)\s+" + _DATE_VALUE)
# PDF extraction cuts this sentence's syllables too ("có hi ệu lực thi h ành k ể từ ng ày 31 th áng 10 …", AO-2's own
# act): the general repair (logical_lines) leaves "hi ệu" as it is, "hi" being a syllable of its own, and joins "từ
# ng ày" as "từng ày". The sentence's few words are joined again here, for this reading only: the instructions are
# read as before.
_EFFECT_SENTENCE_WORDS = ("hiệu", "lực", "hành", "kể", "từ", "ngày", "tháng", "năm")
_MARKED_VOWEL = re.compile("[" + _MARKED_VOWELS + "]")
_EFFECT_SPLIT = re.compile(r"(?<!\w)(?i:từng ày|" + "|".join(
    re.escape(w[:m.start()]) + " " + re.escape(w[m.start():])
    for w in _EFFECT_SENTENCE_WORDS for m in [_MARKED_VOWEL.search(w)] if m is not None and m.start() > 0) + r")(?!\w)")


def _effect_joined(m: re.Match[str]) -> str:
    """A cut word of the effect sentence joined again; "từng ày" (the general repair's join) read "từ ngày"."""
    s = m.group(0)
    return s[:2] + " " + s[2:].replace(" ", "") if s[:5].lower() == "từng " else s.replace(" ", "")


def _effective_from(effects: list[tuple[str, list[str]]]) -> str | None:
    """The date of the acting text's own whole-document effect sentence in its effect articles, when there is exactly
    one such date; None when a sentence gives a relative date ("từ ngày ký", "sau 45 ngày …") or two disagree."""
    dates: set[str] = set()
    for _number, body in effects:
        for line in body:
            masked = _EFFECT_SPLIT.sub(_effect_joined, _mask_quotes(line))
            for m in _SELF_EFFECT.finditer(masked):
                on = _EFFECT_ON.match(masked, m.end())
                date = _date_of(on) if on else None
                if date is None:
                    return None
                dates.add(date)
    return dates.pop() if len(dates) == 1 else None


def _parent_date(instr: _Instr) -> str | None:
    """The own date of the nearest parent that writes one ("Kể từ ngày 01/7/2031, bãi bỏ các quy định sau:")."""
    p = instr.parent
    while p is not None:
        if p.own_date:
            return p.own_date
        p = p.parent
    return None


def _assemble(instr: _Instr, acc_for: Callable[[TargetRef | None], _Acc], date: str | None) -> None:
    """Turn one leaf instruction into changes (or one reason code) under its target(s); ``date`` is the instruction's
    own effective date when the text gives one. A renumbering note that ends the instruction is one more instruction
    of the same target(s), reported ``renumbered`` (FIX-VERD-1)."""
    touched: dict[int, _Acc] = {}

    def tracked(target: TargetRef | None) -> _Acc:
        acc = acc_for(target)
        touched.setdefault(id(acc), acc)
        return acc

    _assemble_units(instr, tracked, date)
    note, instr.renumber_note = instr.renumber_note, None
    if note is None:
        return
    named = _note_articles(note)
    for acc in touched.values():
        acc.items += 1
        acc.unparsed.append(("renumbered", instr))
        own = {ch.article_no for ch, i in acc.changes if i is instr}
        context = _context(instr)[0]
        acc.renumbered.update(named | own or ({context} if context is not None else set()))


def _note_articles(note: str) -> set[str]:
    """The articles a renumbering note names ("Điều 5 và Điều 6", "các Điều 5, 6", "từ Điều 5 đến Điều 9")."""
    out: set[str] = set()
    for m in _NOTE_ARTICLES.finditer(note):
        nums = re.findall(r"\d+[a-zđ]?|đến", m.group(1).lower())
        for i, n in enumerate(nums):
            if n == "đến" and 0 < i < len(nums) - 1 and nums[i - 1].isdigit() and nums[i + 1].isdigit():
                lo, hi = int(nums[i - 1]), int(nums[i + 1])
                if 0 <= hi - lo <= _NOTE_RANGE:
                    out.update(str(k) for k in range(lo, hi + 1))
            elif n != "đến":
                out.add(n)
    return out


def _assemble_units(instr: _Instr, acc_for: Callable[[TargetRef | None], _Acc], date: str | None) -> None:
    """:func:`_assemble` for the instruction's own units."""
    if _RENUMBER.search(_instruction_text(_mask_parens(instr.text))):
        parsed = _units_of(instr)
        named = _inherited_target(instr)[0]
        acc = acc_for(instr.target if named is not None and _same_law(named, instr.target) else named or instr.target)
        acc.items += 1
        acc.unparsed.append(("renumbered", instr))
        arts = {u.art for u in parsed.units if not u.dropped} or {_context(instr)[0]} - {None}
        acc.renumbered.update(a for a in arts if a)
        return
    if instr.unrecognized:          # the target in context learns that one of its instructions was not read
        named = _inherited_target(instr)[0]
        acc = acc_for(instr.target if named is not None and _same_law(named, instr.target) else named or instr.target)
        acc.items += 1
        acc.unparsed.append(("unrecognized", instr))
        return
    parsed = _units_of(instr)
    ctx_art, ctx_clause, ctx_point, parent_flags = _context(instr)
    kept: list[_Unit] = [u for u in parsed.units if not u.dropped]
    for clause, point, op in parsed.dangling:
        if ctx_art is not None:
            op, narrowed = _op_of(op)
            kept.append(_Unit(ctx_art, clause if clause is not None else ctx_clause if point else None, point, op, 0,
                              narrowed=narrowed))
    if parsed.unread_tail and ctx_art is not None and parsed.unread_tail in ("repealed", "added", _NARROWED):
        # lower units the reader could not read, under the parent's article: that article changes in part (D12)
        kept.append(_Unit(ctx_art, None, None, "amended", 0, narrowed=parsed.unread_tail != "added"))
    if not kept and not parsed.dangling and not parsed.flags and ctx_art is not None and not _WHOLE_RE.search(
            instr.active) and not any(_TOKEN_RE.finditer(instr.active)):
        bare = _bare_op(instr)
        if bare is not None and _ARTICLE_PART.search(instr.active):
            kept.append(_Unit(ctx_art, None, None, bare, 0))   # "tên Điều", "đoạn mở đầu": the article's
        elif bare is not None:      # names no unit: its parent's ("Thay thế cụm từ “X” bằng “Y”.")
            kept.append(_Unit(ctx_art, ctx_clause, ctx_point, bare, 0))
    if not kept and not parsed.flags:
        added = _QUOTED_NEW_ARTICLE.match(_mask_quotes(instr.text))
        new_no = _QUOTED_ARTICLE_NO.match(instr.text, added.end()) if added else None
        if new_no:                  # "Bổ sung “Điều 9a. Tên” như sau:": the new article's number is quoted
            kept.append(_Unit(new_no.group(1), None, None, "added", 0))
    if kept and _annex_scope(instr):
        kept = []
        parsed.flags.add("annex")
    named, named_attached = _inherited_target(instr)
    if named is not None and _same_law(named, instr.target):
        named = instr.target
    if named is None and instr.target is None:
        others = {_target_key(r.target): r.target for r in _doc_refs(instr.active)
                  if r.target is not None and not r.history}
        if len(others) == 1:
            named = next(iter(others.values()))
    fallback = named or instr.target
    fallback_attached = named_attached if named is not None else instr.attached
    if not kept and not parsed.dangling and _whole_document(instr):
        # a whole document repealed or replaced: no change of its units, but it is reported for each document it names
        # (so a target the metadata keeps in force is never read as partly amended in silence, AO-6)
        # (a document listed under a narrowed repeal, "Bãi bỏ các nội dung liên quan đến … tại:", loses parts that no
        # unit names)
        reason = "no_unit" if instr.inherit_narrowed else "whole_document"
        whole: list[TargetRef | None] = [*_whole_targets(instr)] or [named or instr.target]
        for whole_target in whole:
            acc = acc_for(whole_target)
            acc.unparsed.append((reason, instr))
            acc.items += 1
        return
    if instr.explicit_only:
        kept = [u for u in kept if u.explicit or named is not None]
        if not kept and parsed.dangling and (owner := next(
                (r.target for r in _doc_refs(instr.active) if r.target is not None and not r.history
                 and r.start >= parsed.dangling_end), None)) is not None:
            # lower units no article takes, before the document named after them ("Khoản 2, khoản 3 Mục II Phần B
            # Thông tư số X … hướng dẫn … quy định tại Điều 18 …": X's sections, which the reader does not read):
            # reported for that document, never in silence and never another document's (FIX4-BUILD-2)
            acc = acc_for(owner)
            acc.items += 1
            acc.unparsed.append((_reason(parsed, instr.text, parent_flags), instr))
            return
        if not kept:
            if fallback is not None:    # "Chương VII của Nghị định số … hết hiệu lực": reported (ADJ-3)
                _object_reasons(instr, parsed, fallback, acc_for)
            return                  # not an amendment of another document
    if not kept:
        acc = acc_for(fallback)
        acc.items += 1
        reason = _reason(parsed, instr.text, parent_flags)
        acc.unparsed.append((reason if fallback is not None or reason != "no_unit" else "no_target_doc", instr))
        return
    groups: dict[tuple[str, ...], tuple[TargetRef | None, list[tuple[_Unit, bool]]]] = {}
    for u in kept:
        t = u.target if u.explicit else fallback
        if t is not None and _same_law(t, instr.target):
            t = instr.target
        group = groups.setdefault(_target_key(t) if t else ("none",), (t, []))
        group[1].append((u, u.attached if u.explicit else fallback_attached))
    for target, units in groups.values():
        acc = acc_for(target)
        acc.items += 1
        if target is None:
            acc.unparsed.append(("no_target_doc", instr))
            continue
        known = [(u, attached) for u, attached in units if u.op != "?"]
        if not known:
            acc.unparsed.append(("unknown_verb", instr))
            continue
        for u, attached in known:  # a regulation's unit keeps its own number, flagged (the reader decides, see above)
            # a clause numbered 1 "added" to an article that already exists is its first clause rewritten or extended,
            # never a new unit the reader can confirm (D12, FZ-13: "Bổ sung khoản 1 Điều 16 như sau:")
            op = "amended" if u.op == "added" and u.clause == "1" and u.point is None else u.op
            acc.add(ParsedChange(u.art, u.clause, u.point, op, instr.acting_article, date, attached, u.narrowed),
                    instr)
    if fallback is not None or groups:
        _object_reasons(instr, parsed, fallback or next(iter(groups.values()))[0], acc_for)


def _object_reasons(instr: _Instr, parsed: _Units, fallback: TargetRef | None,
                    acc_for: Callable[[TargetRef | None], _Acc]) -> None:
    """A chapter or section the verb names as an object of its own ("Bãi bỏ Chương III và Điều 40 Thông tư số …",
    "Chương II, Chương III và Điều 17 Chương V của Nghị định số … hết hiệu lực") holds articles the reader does not
    know: each records its reason ("chapter", "section") for its document (the one named right after it, else the
    instruction's), even when the units beside it are read, so the pair is never "parsed" (ADJ-3)."""
    done: set[tuple[str, tuple[str, ...]]] = set()
    refs = [r for r in _doc_refs(instr.active) if r.target is not None and not r.history] if parsed.objects else []
    for kind, end in parsed.objects:
        target = next((r.target for r in refs if r.start >= end), None) or fallback
        if target is None:
            continue
        reason = "chapter" if kind == "chap" else "section"
        key = (reason, _target_key(target))
        if key in done:
            continue
        done.add(key)
        acc = acc_for(target)
        acc.items += 1
        acc.unparsed.append((reason, instr))


_ITEM_BEFORE = re.compile(r"(?:[;,:]|(?<!\w)(?:và|hoặc)(?!\w))\s*+(?:(?i:các|toàn\s+bộ)\s+)?$")


def _whole_targets(instr: _Instr) -> list[TargetRef]:
    """The documents a whole-document repeal or replacement names: the first after its verb and the next ones of its
    list ("…, Thông tư số …; Thông tư số …"), not the documents their titles name."""
    text = _passive_to_active(_self_replacement(_mask_parens(_instruction_text(instr.text[instr.cut:]))))
    verb = None if instr.inherit_op is not None else _VERB_RE.search(text)   # (a listed document: its parent's verb)
    start = verb.end() if verb is not None else 0
    out: list[TargetRef] = []
    prev = None
    titled = False                  # the last document was named in a title ("… hướng dẫn Nghị định số A và …")
    for r in _doc_refs(text):
        if r.start < start or r.target is None:
            continue
        if r.history:
            break                   # "… đã được sửa đổi, bổ sung theo Luật số …, Luật số …": the documents named next
                                    # are its history, not the list's
        between = text[prev:r.start] if prev is not None else ""
        item = prev is None or bool(_ITEM_BEFORE.search(between)) and (not titled or ";" in between)
        if item:
            out.append(r.target)
        titled = not item
        prev = r.end
    return out


_WHOLE_GAP = re.compile(r"^\s*(?:(?i:toàn\s+bộ)\s+)?(?:(?i:các)\s+)?(?:(?i:văn\s+bản)\s+)?(?:(?i:sau)\s*:?\s*)?$")


def _whole_document(instr: _Instr) -> bool:
    """"Bãi bỏ (toàn bộ) Thông tư số …", "Thông tư này thay thế Quyết định số …", or a bare document under "Bãi bỏ
    toàn bộ các văn bản sau:"."""
    refs = [r for r in _doc_refs(instr.active) if r.target is not None and not r.history]
    if not refs:
        return False
    if instr.inherit_op is not None and not instr.active[:refs[0].start].strip():
        return True
    verb = _VERB_RE.search(instr.active)
    return verb is not None and verb.end() <= refs[0].start and bool(
        _WHOLE_GAP.match(instr.active[verb.end():refs[0].start]))


def _describe(instr: _Instr) -> str:
    chain = []
    p: _Instr | None = instr
    while p is not None:
        chain.append(p.text)
        p = p.parent
    return f"[Điều {instr.acting_article}] " + " ⟫ ".join(reversed(chain))
