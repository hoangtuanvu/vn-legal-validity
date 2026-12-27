"""Packs built once per session from the synthetic inputs (tests/synth.py)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.synth import write_inputs
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import build_pack


@pytest.fixture(autouse=True)
def _no_local_pack_cache(monkeypatch, tmp_path_factory) -> None:
    """Tests never see the developer's packs: an empty packs dir. A test that wants a real pack names it by path
    ($VN_LEGAL_VALIDITY_PACK), which does not depend on the packs dir."""
    monkeypatch.setenv("VN_LEGAL_VALIDITY_PACKS", str(tmp_path_factory.mktemp("no-local-packs")))
    monkeypatch.setenv("VN_LEGAL_VALIDITY_VIEWS_CACHE", str(tmp_path_factory.mktemp("no-views-cache")))   # never ~/.cache


@pytest.fixture(scope="session")
def inputs(tmp_path_factory) -> tuple[Path, Path]:
    return write_inputs(tmp_path_factory.mktemp("inputs"))


@pytest.fixture(scope="session")
def fused_pack(inputs, tmp_path_factory) -> Path:
    kg, vb = inputs
    return build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", out_dir=tmp_path_factory.mktemp("packs"),
                      count_on="2026-12-09")


@pytest.fixture(scope="session")
def vileon_pack(inputs, tmp_path_factory) -> Path:
    kg, _ = inputs
    return build_pack(vileon_dir=kg, out_dir=tmp_path_factory.mktemp("packs-v"), count_on="2026-12-09")


@pytest.fixture(scope="session")
def idx_v(fused_pack) -> ValidityIndex:
    return ValidityIndex.load(fused_pack, profile="vileon")


@pytest.fixture(scope="session")
def idx_f(fused_pack) -> ValidityIndex:
    return ValidityIndex.load(fused_pack, profile="vileon+vbpl")
