"""The gate, `pack diff` and auto-promotion on the article level (PACK-2, PACK-3, PACK-12): bounds on the article
events removed and the amending pairs no longer parsed, rows counted by the builder's key, the coverage delta, and a
gate that reports instead of crashing. Synthetic packs only (tests/synth_texts.py)."""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import polars as pl
import pytest

from tests.synth_texts import write_group_inputs, write_texts
from tests.test_article_events_pack import ON, _build, _restamp, fake_parse
from vn_legal_validity.cli import main
from vn_legal_validity.pack import (
    activation_gate,
    auto_promotion_problems,
    diff_markdown,
    diff_packs,
    gate_packs,
    gate_text,
    read_table,
)


@pytest.fixture(scope="module")
def art(tmp_path_factory) -> Path:
    inputs = write_group_inputs(tmp_path_factory.mktemp("gate-art-inputs"))
    return _build(inputs, tmp_path_factory.mktemp("gate-art"), texts_dir=write_texts(tmp_path_factory.mktemp("t")),
                  parse=fake_parse)


@pytest.fixture(scope="module")
def lossy(art, tmp_path_factory) -> Path:
    """``art`` with all but one article event gone and no parsed pair left."""
    dest = tmp_path_factory.mktemp("lossy") / art.name
    shutil.copytree(art, dest)
    read_table(dest, "article_events").head(1).write_parquet(dest / "article_events.parquet")
    parses = read_table(dest, "amendment_parses")
    parses.with_columns(pl.when(pl.col("status") == "parsed").then(pl.lit("no_text")).otherwise(pl.col("status"))
                        .alias("status")).write_parquet(dest / "amendment_parses.parquet")
    _restamp(dest)
    return dest


def _check(g: dict, name: str) -> dict:
    return next(c for c in g["checks"] if c["check"] == name)


def test_a_rebuild_from_the_same_inputs_changes_no_article_event(art) -> None:
    g = gate_packs(art, art, on=ON)
    assert g["passed"]
    assert _check(g, "article events removed")["detail"].startswith("0 of the current pack's 15 (0.00%; at most 5%")
    assert _check(g, "parsed pairs lost")["passed"]
    a, p = g["diff"]["article_events"], g["diff"]["amendment_parses"]
    assert (a["old"], a["new"], a["added"], a["removed"]) == (15, 15, 0, 0)
    assert p["parsed_old"] == p["parsed_new"] and p["parsed_lost"] == p["parsed_gained"] == 0
    text = gate_text(g)
    assert "  article events: 15 → 15 (+0 / -0)" in text and "amending pairs known article by article" in text
    assert auto_promotion_problems(g, name=g["new"]) == []


def test_the_bounds_can_be_set_on_the_command_line(art, lossy, capsys) -> None:
    assert main(["pack", "gate", str(art), str(lossy), "--on", ON]) == 1
    out = capsys.readouterr().out
    assert "FAIL  article events removed: 14 of the current pack's 15" in out and "FAIL  parsed pairs lost" in out
    assert "  article events: 15 → 1 (+0 / -14)" in out
    assert main(["pack", "gate", str(art), str(lossy), "--on", ON, "--max-article-removed-share", "1",
                 "--max-parsed-lost-share", "1"]) == 0
    capsys.readouterr()


def test_the_diff_review_shows_the_coverage_change(art, lossy) -> None:
    d = diff_packs(art, lossy, on=ON)
    md = diff_markdown(d)
    assert "- Article events: 15 → 1 (+0 / -14); removed:" in md
    p = d["amendment_parses"]
    assert f"- Amending pairs known article by article (parsed): {p['parsed_old']} → 0 (+0 / -{p['parsed_old']})" \
           in md
    assert p["statuses_new"].get("parsed") is None and p["old"] == p["new"]


def test_an_overlay_is_held_to_the_article_bounds_only_once_its_change_counts(art, lossy) -> None:
    first = activation_gate(art, lossy, enforce_change=False, on=ON)
    assert first["passed"] and _check(first, "article events removed")["enforced"] is False
    assert not activation_gate(art, lossy, enforce_change=True, on=ON)["passed"]


def test_auto_promotion_needs_a_person_for_the_first_article_level_and_for_an_old_report(art) -> None:
    g = gate_packs(art, art, on=ON)
    appears = copy.deepcopy(g)
    appears["diff"]["article_events"].update(old=0, removed=0)
    assert any(p.startswith("the article level appears (15 article events") for p in
               auto_promotion_problems(appears, name=g["new"]))
    old = copy.deepcopy(g)
    del old["diff"]["amendment_parses"]                    # a report by a version that did not count them
    assert any("does not count the amending pairs parsed" in p for p in auto_promotion_problems(old, name=g["new"]))
    lost = copy.deepcopy(g)
    lost["diff"]["amendment_parses"].update(parsed_lost=1)
    assert any(p.startswith("parsed pairs lost 1 of") for p in auto_promotion_problems(lost, name=g["new"]))
    assert auto_promotion_problems(lost, name=g["new"], max_parsed_lost_share=1.0) == []


def test_a_current_pack_that_no_longer_loads_is_reported_not_a_crash(art, tmp_path) -> None:
    broken = tmp_path / "broken" / art.name
    shutil.copytree(art, broken)
    (broken / "documents.parquet").write_bytes(b"not parquet")
    g = gate_packs(broken, art, on=ON)
    assert not g["passed"] and g["diff"] is None
    assert _check(g, "compared")["detail"].startswith("the packs could not be compared:")
    assert "could not be compared" in gate_text(g)
    assert auto_promotion_problems(g, name=g["new"])          # never promoted


def test_a_gate_report_written_as_json_keeps_the_article_counts(art, tmp_path) -> None:
    out = tmp_path / "gate.json"
    assert main(["pack", "gate", str(art), str(art), "--on", ON, "--out", str(out), "--json"]) == 0
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["diff"]["article_events"]["old"] == 15 and "parsed_lost" in report["diff"]["amendment_parses"]
