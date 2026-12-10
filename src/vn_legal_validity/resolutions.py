"""Every Resolution in one of four outcomes, for monitoring: a crawler or a mapping change shows up as a drop in the
share of references that resolve (vn_legal_validity_resolutions_total, the middleware report's ``resolution``).

- ``resolved``: a document was identified, by any method (number, number+type, number+issuer, number+date, title,
  name+year, name+version_on_date, doc_id, ...).
- ``ambiguous``: several documents fit (number_ambiguous, title_ambiguous, or any unresolved reference that lists
  candidates): usually a local number without its issuer.
- ``no_reference``: nothing that reads as a reference (no_number, no_number_no_name, empty).
- ``not_found``: a reference the pack does not hold (number_not_in_kg, number_not_in_pack, name_not_in_kg,
  ...+year_not_found, ...+no_version_on_date) and any other unresolved method.
"""

from __future__ import annotations

from collections.abc import Iterable

from vn_legal_validity.types import Resolution

OUTCOMES = ("resolved", "ambiguous", "not_found", "no_reference")
NO_REFERENCE = frozenset({"no_number", "no_number_no_name", "empty"})


def outcome(resolution: Resolution) -> str:
    if resolution.doc_id:
        return "resolved"
    method = resolution.method or ""
    if "ambiguous" in method or resolution.candidates:
        return "ambiguous"
    if method in NO_REFERENCE:
        return "no_reference"
    return "not_found"


def count(resolutions: Iterable[Resolution]) -> dict[str, int]:
    """Counts by outcome, every outcome present (zeros included)."""
    out = dict.fromkeys(OUTCOMES, 0)
    for r in resolutions:
        out[outcome(r)] += 1
    return out
