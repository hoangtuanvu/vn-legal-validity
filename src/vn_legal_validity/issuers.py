"""Issuer names (cơ quan ban hành): normalised keys and whether two names name the same body.

``issuer_key``/``same_issuer`` serve the resolver's issuer-aware lookups (``ValidityIndex.resolve(..., issuer=)``).
``same_body`` serves the join of an adopter's metadata to a pack's documents (docs/metadata-source.md): local
documents (a province's Quyết định, a council's Nghị quyết) share numbers across provinces, so a row joins a document
only when their issuers do not name two different bodies.
"""

from __future__ import annotations

import re
from functools import lru_cache

from vn_legal_validity.vendor import vnlegal_text as V

_SHORT = (("uy ban nhan dan", "ubnd"), ("hoi dong nhan dan", "hdnd"), ("thanh pho", "tp"))


def issuer_key(s: str | None) -> str:
    """Lower case, no diacritics or punctuation, "Ủy ban nhân dân" → "ubnd", "Hội đồng nhân dân" → "hdnd", "thành
    phố" → "tp"."""
    k = " ".join(re.sub(r"[^\w\s]", " ", V.strip_diacritics(V.nfc(s or "")).lower()).split())
    for long, short in _SHORT:
        k = k.replace(long, short)
    return k


def same_issuer(a: str, b: str) -> bool:
    """Two normalised issuer names name the same body when one is a whole-word phrase of the other: "an giang" names
    "ubnd tinh an giang"; "ubnd tinh a" names no province (never a prefix of a word, which would be a guess)."""
    if not a or not b:
        return False
    a2, b2 = f" {a} ", f" {b} "
    return a2 in b2 or b2 in a2


# --------------------------------------------------------------------------- bodies, for the metadata join
_LEVELS = ("tinh", "tp")                     # tỉnh, thành phố: a level word, not part of the place's name
_AFTER_COUNCIL = re.compile(r"\b(ubnd|hdnd) (tinh|tp) ")
_LEADING = re.compile(r"^(tinh|tp) ")
_GENERIC = {"ubnd", "hdnd", "chu tich ubnd", "tm ubnd", "tm hdnd"}
_ALIASES = (                                 # common spellings of the same place (whole words)
    ("tphcm", "tp ho chi minh"), ("hcm", "ho chi minh"), ("daklak", "dak lak"), ("dac lac", "dak lak"),
    ("dac lak", "dak lak"), ("dak lac", "dak lak"), ("daknong", "dak nong"), ("dac nong", "dak nong"),
    ("kontum", "kon tum"), ("bac can", "bac kan"),
)


def _aliased(k: str) -> str:
    for short, full in _ALIASES:
        k = re.sub(rf"\b{short}\b", full, k)
    return k


@lru_cache(maxsize=65536)
def bodies(name: str | None) -> tuple[tuple[str | None, str], ...]:
    """The bodies an issuer field names, one per part (joint documents list several, separated by "," or ";"): each
    a level ("tinh", "tp" or None) and a key without that level word, so "UBND An Giang", "UBND tỉnh An Giang" and
    "Ủy ban nhân dân tỉnh An Giang" give the same key. A part that names no body ("UBND", "UBND tỉnh") is left out;
    an empty result means the field names none."""
    out: list[tuple[str | None, str]] = []
    for part in re.split(r"[,;]", name or ""):
        k = _aliased(issuer_key(part))
        level = None
        m = _AFTER_COUNCIL.search(k + " ")
        if m:
            level = m.group(2)
            k = _AFTER_COUNCIL.sub(lambda x: x.group(1) + " ", k + " ", count=1).strip()
        m = _LEADING.match(k + " ")
        if m:
            level = level or m.group(1)
            k = k[m.end():].strip()
        if k and k not in _GENERIC and k not in _LEVELS:
            out.append((level, k))
    return tuple(out)


def same_body(a: str | None, b: str | None) -> bool | None:
    """Whether two issuer fields name the same body: None when either names none (missing, or only "UBND"); False
    when no part of one names a part of the other (whole words, after the level words are set aside); a level on
    both sides that differs ("tỉnh Hưng Yên" against "thành phố Hưng Yên": a province and a city) is two bodies."""
    pa, pb = bodies(a), bodies(b)
    if not pa or not pb:
        return None
    for la, ka in pa:
        for lb, kb in pb:
            if la and lb and la != lb:
                continue
            if same_issuer(ka, kb):
                return True
    return False


def is_local_issuer(name: str | None) -> bool:
    """A province's or a council's body: "UBND …", "HĐND …", "Chủ tịch UBND …"."""
    return any(re.search(r"\b(ubnd|hdnd)\b", k) for _, k in bodies(name)) or bool(
        re.search(r"\b(ubnd|hdnd)\b", issuer_key(name)))


def is_local_number(key: str | None) -> bool:
    """A number key whose type names a local body (…/QĐ-UBND, …/NQ-HĐND, …/QĐ-CTUBND)."""
    if not key:
        return False
    k = key.upper()
    return "UBND" in k or "HDND" in k


def is_local_scope(scope: str | None) -> bool:
    """vbpl.vn's "phạm vi": "Địa phương", or a province's name; not "Trung ương" or "Toàn quốc"."""
    k = issuer_key(scope)
    return bool(k) and k not in ("trung uong", "toan quoc")
