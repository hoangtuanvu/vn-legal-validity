"""The accuracy audit kit (docs/accuracy-audit.md).

``sample_sheet`` draws a stratified, seeded sample of the pack's verdicts on a date for a human reviewer, who looks
each document up in the official record (vbpl.vn) and writes a verdict; ``score_sheet`` turns the filled sheet into
precision per state with Wilson 95% intervals and the gate for ``ended`` and ``in_force``. No network.
"""

from __future__ import annotations

import csv
import math
import random
from collections import defaultdict
from pathlib import Path
from typing import Any

from vn_legal_validity.dates import as_date

SHEET_COLUMNS = ("id", "number", "type", "issuer", "title", "our_state", "start", "end", "successors", "sources",
                 "lookup_hint", "verdict", "note", "on", "stratum")
# share of the sample per state: the gated states get most rows, every other state some
STATE_SHARES = {"in_force": 0.35, "ended": 0.35, "conflict": 0.10, "unknown": 0.08, "suspended": 0.04,
                "forthcoming": 0.04, "not_issued": 0.04}
GATED = ("ended", "in_force")
GATE = 0.95
MIN_JUDGED = 30
VERDICTS = {"correct": "correct", "đúng": "correct", "dung": "correct", "yes": "correct", "y": "correct",
            "1": "correct", "true": "correct", "wrong": "wrong", "sai": "wrong", "no": "wrong", "n": "wrong",
            "0": "wrong", "false": "wrong", "unclear": "unclear", "không rõ": "unclear", "khong ro": "unclear",
            "?": "unclear"}
STRATA_KEYS = ("state", "source", "scope")


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float | None, float | None]:
    """Wilson score interval for k successes in n trials (95% by default)."""
    if n == 0:
        return None, None
    p = k / n
    d = 1 + z * z / n
    c = p + z * z / (2 * n)
    m = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (c - m) / d, (c + m) / d


def _source_kind(idx: Any, d: Any) -> str:
    parts = [name for name, has in (("vileon", d.v), ("vbpl", d.b), ("metadata", d.doc_id in idx._meta)) if has]
    return "+".join(parts) or "none"


def _allocate(sizes: dict[tuple, int], n: int, keys: tuple[str, ...]) -> dict[tuple, int]:
    """Rows per stratum: by state share when "state" is a key (then by size within the state), else by size;
    never more than a stratum has; leftover rows go to the strata furthest below their target."""
    if "state" in keys:
        si = keys.index("state")
        per_state: dict[str, int] = defaultdict(int)
        for s, size in sizes.items():
            per_state[s[si]] += size
        shares = {st: STATE_SHARES.get(st, 0.02) for st in per_state}
        total = sum(shares.values())
        weight = {s: shares[s[si]] / total * size / per_state[s[si]] for s, size in sizes.items()}
    else:
        total = sum(sizes.values())
        weight = {s: size / total for s, size in sizes.items()}
    target = {s: w * n for s, w in weight.items()}
    alloc = {s: min(sizes[s], int(target[s])) for s in sizes}
    left = n - sum(alloc.values())
    while left > 0:
        open_ = [s for s in sizes if alloc[s] < sizes[s]]
        if not open_:
            break
        best = max(open_, key=lambda s: (target[s] - alloc[s], weight[s], s))
        alloc[best] += 1
        left -= 1
    return alloc


def sample_sheet(idx: Any, *, n: int = 200, on: str | None = None, stratify: tuple[str, ...] = STRATA_KEYS,
                 seed: int = 0) -> list[dict[str, str]]:
    """A stratified, seeded sample of the index's verdicts on ``on`` (default today), one row per document."""
    on = as_date(on)
    keys = tuple(k for k in stratify if k in STRATA_KEYS) or ("state",)
    strata: dict[tuple, list[str]] = defaultdict(list)
    states: dict[str, str] = {}
    for doc_id, d in idx.docs.items():
        st = idx.doc_state(doc_id, on)
        states[doc_id] = st
        values = {"state": st, "source": _source_kind(idx, d), "scope": d.scope or "-"}
        strata[tuple(values[k] for k in keys)].append(doc_id)
    alloc = _allocate({s: len(ids) for s, ids in strata.items()}, n, keys)
    rng = random.Random(seed)
    rows = []
    for s in sorted(strata):
        for doc_id in sorted(rng.sample(sorted(strata[s]), alloc[s])):
            rows.append(_row(idx, doc_id, states[doc_id], on, "|".join(s)))
    return rows


def _row(idx: Any, doc_id: str, state: str, on: str, stratum: str) -> dict[str, str]:
    d = idx.docs[doc_id]
    current = idx.current_successors(doc_id, on)
    direct = [s for s, _, hops in idx.successor_tuples(doc_id) if hops == 1]
    succ = [idx.docs[s].label for s in (current or direct) if s in idx.docs]
    # the D9 note (a vbpl.vn "Bãi bỏ" link that made the state a conflict) names its relationship among the sources
    # (FIX4-DOCLEVEL-1); an index without D9 (profile vileon, another index) lists them as before
    note = idx._judged(d, on)[1] if getattr(idx, "fused", False) and hasattr(idx, "_judged") else None
    sources = "; ".join(f"{s.source}:{s.field}={s.value}" + (f"@{s.as_of}" if s.as_of else "")
                        for s in (idx._sources(d, note) if note is not None else idx._sources(d)))
    number = d.number or ""
    # The facts the state, the end and the sources are decided on: in the fused profiles, those of the act when the
    # act is stored as several documents (docs/design.md §11.7), so the start agrees with them.
    facts = idx._facts(d) if hasattr(idx, "_facts") else d
    return {"id": doc_id, "number": number, "type": d.doc_type or "", "issuer": d.issuer or "", "title": d.title or "",
            "our_state": state, "start": idx._effective(facts) or idx._issue(facts) or "",
            "end": idx.end_date(doc_id) or "",
            "successors": "; ".join(succ), "sources": sources,
            "lookup_hint": f"tra cứu trên vbpl.vn: {number}" if number else f"tra cứu trên vbpl.vn: {d.title}",
            "verdict": "", "note": "", "on": on, "stratum": stratum}


def write_sheet(rows: list[dict[str, str]], path: Path) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as f:     # BOM: spreadsheet apps read the Vietnamese
        w = csv.DictWriter(f, fieldnames=SHEET_COLUMNS)
        w.writeheader()
        w.writerows(rows)


def score_sheet(path: str | Path, *, threshold: float = GATE, min_judged: int = MIN_JUDGED) -> dict[str, Any]:
    """Precision per state (correct / (correct + wrong); blank and unclear rows left out) with Wilson 95% intervals,
    and the gate: ``ended`` and ``in_force`` each need ``min_judged`` judged rows and precision ≥ ``threshold``."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if rows and not {"our_state", "verdict"} <= set(rows[0]):
        raise ValueError(f"{path}: needs the columns our_state and verdict (an audit-pack sample sheet)")
    counts: dict[str, dict[str, int]] = defaultdict(lambda: {"correct": 0, "wrong": 0, "unclear": 0, "blank": 0})
    errors = []
    for i, r in enumerate(rows, 1):
        raw = (r.get("verdict") or "").strip()
        if not raw:
            counts[r["our_state"]]["blank"] += 1
            continue
        v = VERDICTS.get(raw.lower())
        if v is None:
            errors.append(f"row {i}: verdict {raw!r} (use correct/đúng, wrong/sai or unclear/không rõ)")
            continue
        counts[r["our_state"]][v] += 1
    if errors:
        raise ValueError(f"{path}: " + "; ".join(errors[:10]))
    states: dict[str, dict[str, Any]] = {}
    for st, c in sorted(counts.items()):
        judged = c["correct"] + c["wrong"]
        lo, hi = wilson(c["correct"], judged)
        states[st] = {**c, "judged": judged, "precision": c["correct"] / judged if judged else None,
                      "ci95": [lo, hi]}
    gate: dict[str, dict[str, Any]] = {}
    for st in GATED:
        got = states.get(st)
        judged = int(got["judged"]) if got else 0
        precision: float | None = got["precision"] if got else None
        if judged < min_judged or precision is None:
            gate[st] = {"pass": False, "reason": f"{judged} judged rows; the gate needs at least {min_judged}"}
        else:
            ok = precision >= threshold
            gate[st] = {"pass": ok, "reason": f"precision {precision:.1%} {'≥' if ok else '<'} {threshold:.0%}"}
    return {"sheet": str(path), "rows": len(rows), "states": states, "gate": gate, "threshold": threshold,
            "min_judged": min_judged, "passed": all(g["pass"] for g in gate.values())}


def score_markdown(s: dict[str, Any]) -> str:
    lines = [f"# Accuracy audit: {s['sheet']}", "", f"{s['rows']} rows; gate: precision ≥ {s['threshold']:.0%} with at "
             f"least {s['min_judged']} judged rows for {', '.join(GATED)}: **{'PASS' if s['passed'] else 'NOT PASSED'}**",
             "", "| State | Judged | Correct | Wrong | Unclear | Blank | Precision | 95% interval |",
             "|---|---|---|---|---|---|---|---|"]
    for st, x in s["states"].items():
        p = f"{x['precision']:.1%}" if x["precision"] is not None else "–"
        ci = f"{x['ci95'][0]:.1%}–{x['ci95'][1]:.1%}" if x["ci95"][0] is not None else "–"
        lines.append(f"| {st} | {x['judged']} | {x['correct']} | {x['wrong']} | {x['unclear']} | {x['blank']} | {p} | {ci} |")
    lines += [""] + [f"- {st}: {'pass' if g['pass'] else 'not passed'} ({g['reason']})" for st, g in s["gate"].items()]
    return "\n".join(lines) + "\n"
