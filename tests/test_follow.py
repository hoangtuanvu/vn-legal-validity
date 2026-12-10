"""serve --follow-channel (E7): a single-instance service follows a registry channel; a failed update keeps the pack
being served. A local registry, no network."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from tests.test_distribution import TOKEN, Registry
from vn_legal_validity import distribution as D
from vn_legal_validity import service as S
from vn_legal_validity.cli import main
from vn_legal_validity.index import ValidityIndex
from vn_legal_validity.pack import build_pack


@pytest.fixture
def registry():
    r = Registry()
    yield r
    r.close()


@pytest.fixture
def token(monkeypatch) -> str:
    monkeypatch.setenv(D.TOKEN_ENV, TOKEN)
    monkeypatch.delenv("CI_JOB_TOKEN", raising=False)
    return TOKEN


def _pack(inputs, tmp_path: Path, name: str) -> Path:
    kg, vb = inputs
    return build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", out_dir=tmp_path / "built", name=name,
                      count_on="2026-12-09")


@pytest.mark.parametrize(("text", "seconds"), [("6h", 21600), ("30m", 1800), ("90s", 90), ("3600", 3600), ("1d", 86400)])
def test_intervals(text, seconds) -> None:
    assert S.parse_interval(text) == seconds


@pytest.mark.parametrize("text", ["5s", "59", "abc", "", "-1h"])
def test_bad_intervals(text) -> None:
    with pytest.raises(S.ConfigError):
        S.parse_interval(text)


def test_follow_a_channel_and_keep_the_pack_on_failure(inputs, registry, token, tmp_path) -> None:
    a, b, c = (_pack(inputs, tmp_path, n) for n in ("pack-a", "pack-b", "pack-c"))
    D.publish(a, base=registry.base, channel="stable")
    holder = S.holder_for(ValidityIndex.load(a), str(a), None)
    f = S.ChannelFollower(holder, "stable", interval=3600, base=registry.base, packs_dir=tmp_path / "installed")
    assert f.check_once() == {"ok": True, "changed": False, "pack": "pack-a"}
    D.publish(b, base=registry.base, channel="latest")
    D.promote("pack-b", "stable", base=registry.base)
    r = f.check_once()
    assert r == {"ok": True, "changed": True, "pack": "pack-b", "previous": "pack-a"} and holder.name == "pack-b"
    assert (tmp_path / "installed" / "pack-b" / "manifest.json").is_file()
    # a broken update: the archive of pack-c is corrupted after publishing
    D.publish(c, base=registry.base, channel="stable")
    registry.files[registry.path("pack-c", "pack-c.tar.gz")] = b"not a tar.gz"
    r = f.check_once()
    assert r["ok"] is False and holder.name == "pack-b" and holder.ready
    assert f.checks == {"unchanged": 1, "updated": 1, "error": 1} and "sha256" in f.last_error
    text = S.Metrics("rest").render(holder)
    assert 'vn_legal_validity_pack_follow_checks_total{channel="stable",result="error"} 1' in text
    assert "vn_legal_validity_pack_follow_last_check_timestamp_seconds" in text


def test_start_and_stop_the_thread(inputs, registry, token, tmp_path) -> None:
    a = _pack(inputs, tmp_path, "pack-a")
    D.publish(a, base=registry.base, channel="stable")
    holder = S.holder_for(ValidityIndex.load(a), str(a), None)
    args = type("Args", (), {"follow_channel": "stable", "check_every": "1h", "registry_url": registry.base,
                             "follow_packs_dir": tmp_path / "installed"})()
    f = S.start_follower(holder, args)
    assert f is not None and holder.follow is f
    for _ in range(500):          # the first check runs at start
        if f.last_check is not None:
            break
        time.sleep(0.02)
    f.stop()
    assert f.checks["unchanged"] == 1
    assert S.start_follower(holder, type("Args", (), {"follow_channel": None})()) is None


def test_serve_refuses_a_bad_follow_option(fused_pack, capsys) -> None:
    assert main(["serve", "--pack", str(fused_pack), "--follow-channel", "stable", "--check-every", "5s"]) == 2
    assert "--check-every '5s': at least 60 seconds" in capsys.readouterr().err
    assert main(["serve", "--pack", str(fused_pack), "--follow-channel", "Stable!"]) == 2
