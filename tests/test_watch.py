"""serve --watch: a service started with `--pack current` follows the link when `pack overlay --activate` or `pack
activate` moves it; a pack that fails to load keeps the previous one serving. Synthetic packs, no network."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from tests.test_metadata_source import _write
from tests.test_overlay import _rows
from vn_legal_validity import service as S
from vn_legal_validity.cli import main
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import CURRENT, activate, overlay_pack


@pytest.fixture
def packs(fused_pack, tmp_path, monkeypatch) -> Path:
    d = tmp_path / "packs"
    d.mkdir()
    shutil.copytree(fused_pack, d / fused_pack.name)
    monkeypatch.setenv("VN_LEGAL_VALIDITY_PACKS", str(d))
    return d


def _two_overlays(packs: Path, tmp_path: Path) -> tuple[Path, Path]:
    base = packs / next(p.name for p in packs.iterdir())
    a = overlay_pack(base, _write(_rows(), tmp_path / "a.csv"), metadata_as_of="2026-12-01")
    b = overlay_pack(base, _write(_rows(), tmp_path / "b.csv"), metadata_as_of="2026-12-02")
    return a, b


def test_the_service_follows_the_link(packs, tmp_path) -> None:
    a, b = _two_overlays(packs, tmp_path)
    activate(a)
    holder = S.holder_for(ValidityIndex.load(CURRENT), CURRENT, None)
    w = S.PackWatcher(holder, interval=3600)
    assert w.check_once() == {"ok": True, "changed": False} and holder.name == a.name
    activate(b)
    r = w.check_once()
    assert r == {"ok": True, "changed": True, "pack": b.name, "previous": a.name} and holder.name == b.name
    assert w.check_once()["changed"] is False
    assert w.checks == {"unchanged": 2, "reloaded": 1, "failed": 0, "error": 0} and w.last_check is not None


def test_a_pack_that_does_not_load_keeps_the_previous_one_and_is_not_retried(packs, tmp_path) -> None:
    a, b = _two_overlays(packs, tmp_path)
    activate(a)
    holder = S.holder_for(ValidityIndex.load(CURRENT), CURRENT, None)
    w = S.PackWatcher(holder, interval=3600)
    activate(b)
    with open(b / "documents.parquet", "ab") as f:      # damaged after activation: the checksums refuse it
        f.write(b"x")
    r = w.check_once()
    assert not r["ok"] and "checksum" in r["error"] and holder.name == a.name and holder.reloads["error"] == 1
    assert w.check_once() == {"ok": True, "changed": False} and holder.reloads["error"] == 1    # not retried
    activate(a)
    assert w.check_once() == {"ok": True, "changed": False} and holder.name == a.name           # back to the loaded one
    assert w.checks["failed"] == 1


def test_a_link_that_points_nowhere_is_an_error_not_a_crash(packs, tmp_path) -> None:
    a, _ = _two_overlays(packs, tmp_path)
    activate(a)
    holder = S.holder_for(ValidityIndex.load(CURRENT), CURRENT, None)
    w = S.PackWatcher(holder, interval=3600)
    (packs / CURRENT).unlink()
    r = w.check_once()
    assert not r["ok"] and w.checks["error"] == 1 and holder.name == a.name


def test_metrics_show_the_watch(packs, tmp_path) -> None:
    a, _ = _two_overlays(packs, tmp_path)
    activate(a)
    holder = S.holder_for(ValidityIndex.load(CURRENT), CURRENT, None)
    w = S.PackWatcher(holder, interval=3600)
    w.check_once()
    text = S.Metrics("rest").render(holder)
    assert 'vn_legal_validity_pack_watch_checks_total{result="unchanged"} 1' in text
    assert "vn_legal_validity_pack_watch_last_check_timestamp_seconds" in text


def test_options(packs, tmp_path, capsys) -> None:
    a, _ = _two_overlays(packs, tmp_path)
    activate(a)
    holder = S.holder_for(ValidityIndex.load(CURRENT), CURRENT, None)
    args = type("Args", (), {"watch": True, "follow_channel": None, "check_every": None})()
    w = S.start_updates(holder, args)
    assert isinstance(w, S.PackWatcher) and holder.watch is w and w.interval == 60
    w.stop()
    both = type("Args", (), {"watch": True, "follow_channel": "stable", "check_every": None})()
    with pytest.raises(S.ConfigError, match="pick one"):
        S.start_updates(holder, both)
    assert S.start_updates(holder, type("Args", (), {"watch": False, "follow_channel": None})()) is None
    assert main(["serve", "--pack", CURRENT, "--watch", "--follow-channel", "stable"]) == 2
    assert "pick one" in capsys.readouterr().err
    assert main(["serve", "--pack", CURRENT, "--watch", "--check-every", "10s"]) == 2
    assert "at least 60 seconds" in capsys.readouterr().err
