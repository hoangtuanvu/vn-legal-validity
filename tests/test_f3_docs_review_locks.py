"""The docs review: claims of the 0.4.0 docs found true, locked against the code they describe.

Each test quotes what README.md, CHANGELOG.md, NOTICE.md or docs/ say and checks the code still does it, so a change of
either side shows. Synthetic world only (tests/synth_articles.py); no pack, no real text.
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from tests.synth_articles import ON, world_index
from vn_legal_validity import article_events as AE
from vn_legal_validity import citations, footprint
from vn_legal_validity import index as I
from vn_legal_validity.cli import main
from vn_legal_validity.pack import ARTICLE_KEY
from vn_legal_validity.types import CAUTION_FLAGS, STALE_FLAGS

ROOT = Path(__file__).resolve().parents[1]
A = "Nghị định 801/2019/NĐ-CP"
C = "Nghị định 803/2024/NĐ-CP"
EV_C = ("C803", "A801", "amended", "2025-01-01")
OK_C = ("C803", "A801", "parsed")


def _doc(rel: str) -> str:
    return " ".join((ROOT / rel).read_text(encoding="utf-8").split())        # one line: phrases may wrap


# ------------------------------------------------------------------------------- the memory figures the docs give
LAYER1 = footprint.PackSize(14.56, 169_632, 0)
LAYER2_BASE = footprint.PackSize(15.25, 169_632, 82_595)        # the pack the 2026-12-11 floors were measured with
LAYER2_FINAL = footprint.PackSize(15.34, 169_634, 94_318)       # the final 2026-12 build the docs now describe


def test_the_documented_memory_floors_are_footprints() -> None:
    readme, changelog = _doc("README.md"), _doc("CHANGELOG.md")
    n1, n2 = footprint.needs(LAYER1), footprint.needs(LAYER2_BASE)
    assert "memory limit 416 MiB" in readme and n1["minimum_limit_mib"] == 416
    assert "request 512 MiB" in readme and n1["serve_limit_mib"] == 512
    assert "a hot reload needs ≥ 640 MiB" in readme and n1["reload_limit_mib"] == 640
    assert "the reload guard asks ~688" in readme and footprint.needs(LAYER2_FINAL)["reload_limit_mib"] == 688
    assert n2["reload_limit_mib"] == 682                       # the measured pack's, as the floors were taken
    assert "minimum 416 MiB, serve 512, hot reload 640, recommended 1,024 for 169,632 documents" in changelog
    assert n1["recommended_limit_mib"] == 1024
    # "+25 MiB per 100,000 article events (+50 for a reload), +160 / +224 MiB when polars keeps its default options"
    assert "+25 MiB per 100,000 article events (+50 for a reload), +160 / +224 MiB" in changelog
    per = footprint.needs(footprint.PackSize(14.56, 169_632, 100_000))
    assert (per["minimum_limit_mib"] - n1["minimum_limit_mib"], per["reload_limit_mib"] - n1["reload_limit_mib"]) == (25, 50)
    untuned = footprint.needs(LAYER1, tuned=False)
    assert (untuned["minimum_limit_mib"] - 416, untuned["reload_limit_mib"] - 640) == (160, 224)


# --------------------------------------------------------------------------- flags and variables the docs name
def _help(argv: list[str], capsys) -> str:
    with pytest.raises(SystemExit) as e:
        main([*argv, "--help"])
    assert e.value.code == 0
    return " ".join(capsys.readouterr().out.split())


def test_the_flags_the_0_4_docs_name_exist_with_their_documented_defaults(capsys) -> None:
    build = _help(["pack", "build"], capsys)
    assert "--texts DIR" in build and "--texts-revision REV" in build
    gate = _help(["pack", "gate"], capsys)          # docs/updates.md: the gate's article bounds are 5%
    assert "--max-article-removed-share" in gate and "--max-parsed-lost-share" in gate and gate.count("(default 0.05)") >= 3
    promote = _help(["pack", "promote"], capsys)    # ... and the auto policy's 0.5%
    assert promote.count("(default 0.005)") >= 2
    assert "--no-load" in _help(["doctor"], capsys)             # docs/requirements.md §5
    assert "--json" in _help(["state"], capsys)                  # CHANGELOG: state --json gives "article"


def test_the_variables_the_changelog_names_are_read_where_it_says() -> None:
    def has(rel: str, *names: str) -> bool:
        text = (ROOT / rel).read_text(encoding="utf-8")
        return all(n in text for n in names)

    assert has("ci/run.sh", "AUTO_MAX_ARTICLE_REMOVED_SHARE:-0.005", "AUTO_MAX_PARSED_LOST_SHARE:-0.005",
               "TEXTS_CACHE_DIR")
    assert has("ci/fetch_inputs.py", "TEXTS_CACHE_DIR", "HF_ENDPOINT")
    upstream = next((ROOT / "src").glob("*/upstream.py")).relative_to(ROOT).as_posix()
    assert has(upstream, "HF_ENDPOINT", "_VILEON_GIT")


# ------------------------------------------------------------------------------- names and bounds the docs state
def test_the_bounds_and_signatures_the_docs_state() -> None:
    assert (citations.MAX_RANGE, citations.MAX_SHARED) == (50, 150)      # "50 units per law reference", "150 shared"
    assert I.MAX_ACTS_NAMED == 5                                         # "naming the five latest amending acts"
    assert I.ATTACHED_OWN_MAX == 5                                       # "a change to Điều 1-5 of a regulation …"
    kw = inspect.Parameter.KEYWORD_ONLY
    sig = inspect.signature(I.ValidityIndex.article_state).parameters
    assert [p for p in ("clause", "point", "on") if sig[p].kind is not kw] == []
    sig = inspect.signature(citations.answer_citations).parameters
    assert sig["fused"].kind is kw and sig["changed"].kind is kw         # "keyword-only fused and changed"
    # docs/updates.md: pack diff keys article events by "acting and affected document, unit, operation, date, acting
    # article, attached"
    assert ARTICLE_KEY == ("acting_doc_id", "affected_doc_id", "article_no", "clause", "point", "op", "effective_date",
                           "acting_article_no", "attached")
    assert frozenset({"ended", "not_issued", "suspended"}) == STALE_FLAGS          # "STALE_FLAGS … is unchanged"
    assert frozenset({"article_amended", "article_unverified"}) == CAUTION_FLAGS


def test_the_texts_licence_wording_and_the_publishing_status_agree_across_docs_and_manifest() -> None:
    lic = AE.TEXTS_LICENCE
    assert "CC BY 4.0" in lic and "© thuvienphapluat.vn" in lic and "never their text" in lic
    for rel in ("README.md", "NOTICE.md", "CHANGELOG.md"):
        text = _doc(rel)
        assert "CC BY 4.0" in text and "© thuvienphapluat.vn" in text, rel
    # the owner published the first pack with these files on 2026-12-12: the docs say so, and none says otherwise
    pub = "vileon-2.0.0+vbpl-8977887+art-705ade5"
    assert f"The pack `{pub}` holds these files and is published (below)." in _doc("NOTICE.md")
    assert f"The pack `{pub}` is published" in _doc("CHANGELOG.md")
    assert "**The pack with the article files is published**" in _doc("README.md")
    for rel in ("README.md", "NOTICE.md", "CHANGELOG.md", "docs/design.md", "docs/release.md"):
        assert "none is published" not in _doc(rel), rel
        assert "No pack with the article files is published" not in _doc(rel), rel


# --------------------------------------------------------- the README's two layers, on the synthetic world
def test_layer_1_a_partly_changed_law_stays_in_force_and_its_cited_article_is_a_caution(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_C], changes=None, parses=None)       # no article files: Layer 1
    report = idx.check_answer(f"Theo Điều 6 {A}, mức phạt là mẫu.", ON)
    (c,) = [c for c in report.citations if c.article]
    assert c.validity.state == "in_force" and c.validity.partial                  # the law is not treated as ended
    assert c.flag == "article_unverified" and C in (c.suggestion or "")          # a caution naming the amending act
    assert report.ok and len(report.cautions) == 1 and not report.stale          # `check` exits 0 on it


def test_layer_2_names_the_repealed_article_and_keeps_the_law_in_force(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_C], parses=[OK_C],
                      changes=[("C803", "A801", "6", None, None, "repealed", "2025-01-01", "52")])
    report = idx.check_answer(f"Theo Điều 6 {A} và Điều 7 {A}, mức phạt là mẫu.", ON)
    by_article = {c.article: c for c in report.citations if c.article}
    assert by_article["6"].flag == "article_repealed" and by_article["6"].validity.state == "in_force"
    assert by_article["7"].flag == "ok"                                           # the parsed act left Điều 7 alone
    assert not report.ok and [c.article for c in report.stale] == ["6"]


def test_only_a_number_above_the_lists_highest_article_is_phantom(fused_pack) -> None:
    """README Layer 1 says 'an article the law's article list does not have, in a law no act had amended by then, is
    phantom_article'; the rule (design §11.2 rule 5, D2) reads a number missing from the middle of the list as listed.
    DOC-1 proposes the README say so; this locks the rule it would describe."""
    law = "Luật Mẫu Tổ chức 811/2017/QH14"                     # L811: never amended in the world
    idx = world_index(fused_pack, changes=None, parses=None, articles={"L811": ["1", "2", "4", "5"]})
    flags = {c.article: c.flag for c in idx.check_answer(f"Theo Điều 3 {law} và Điều 9 {law}, quy định mẫu.", ON)
             .citations if c.article}
    assert flags == {"3": "ok", "9": "phantom_article"}


def test_profile_vileon_gives_no_article_verdict(fused_pack) -> None:
    idx = world_index(fused_pack, events=[EV_C], parses=[OK_C], profile="vileon",
                      changes=[("C803", "A801", "6", None, None, "repealed", "2025-01-01", "52")])
    flags = {c.flag for c in idx.check_answer(f"Theo Điều 6 {A}, mức phạt là mẫu.", ON).citations}
    assert not flags & {"article_repealed", "article_amended", "article_unverified"}
    with pytest.raises(ValueError):
        idx.article_state("A801", "6", on=ON)
