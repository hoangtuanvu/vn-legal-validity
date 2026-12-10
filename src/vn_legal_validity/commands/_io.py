"""Reading customer files (JSONL, JSON, CSV/TSV, Parquet) and writing command output."""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from typing import Any


def today() -> str:
    """Vietnam's date (vn_legal_validity.dates.today)."""
    from vn_legal_validity.dates import today as vn_today

    return vn_today()


def _jsonl(lines: list[str], source: str) -> list[dict[str, Any]]:
    rows = []
    for n, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as e:
            raise ValueError(f"{source}, line {n}: not JSON ({e.msg})") from None
        if not isinstance(row, dict):
            raise ValueError(f"{source}, line {n}: not a JSON object")
        rows.append(row)
    return rows


def read_rows(path: str) -> list[dict[str, Any]]:
    """Rows of a .jsonl/.ndjson/.json, .csv/.tsv or .parquet file; '-' reads JSONL from stdin."""
    if path == "-":
        return _jsonl(sys.stdin.read().splitlines(), "stdin")
    p = Path(path)
    suffix = p.suffix.lower()
    if suffix in (".jsonl", ".ndjson"):
        return _jsonl(p.read_text(encoding="utf-8").splitlines(), path)
    if suffix == ".json":
        text = p.read_text(encoding="utf-8")
        if text.lstrip().startswith("["):
            data = json.loads(text)
            if not all(isinstance(r, dict) for r in data):
                raise ValueError(f"{path}: a JSON list of objects is expected")
            return data
        return _jsonl(text.splitlines(), path)
    if suffix in (".csv", ".tsv"):
        with p.open(encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f, delimiter="\t" if suffix == ".tsv" else ","))
    if suffix == ".parquet":
        import polars as pl

        return pl.read_parquet(p).to_dicts()
    raise ValueError(f"{path}: unknown format (use .jsonl, .json, .csv, .tsv or .parquet)")


def write_output(text: str, out: str | None) -> None:
    if out:
        Path(out).write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
    else:
        sys.stdout.write(text if text.endswith("\n") else text + "\n")


def ratio(a: int, b: int) -> str:
    return f"{a} / {b} = {100 * a / b:.1f}%" if b else f"{a} / 0"
