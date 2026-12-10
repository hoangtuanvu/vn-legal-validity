"""Channels (E5): publish --channel keeps a registry index written last; promote moves a channel (a person's step);
pull --channel takes the pack a channel points to and checks it against the index. A local registry, no network."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from tests.test_distribution import TOKEN, Registry
from vn_legal_validity import distribution as D
from vn_legal_validity.cli import main
from vn_legal_validity.pack import build_pack, read_manifest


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
    return build_pack(vileon_dir=kg, vbpl_dir=vb, vbpl_revision="synthetic0", out_dir=tmp_path / "packs", name=name,
                      count_on="2026-12-09")


def _index(registry) -> dict:
    return json.loads(registry.files[registry.path(D.INDEX_NAME, D.INDEX_FILE)])


def test_publish_to_a_channel_writes_the_index_last(inputs, registry, token, tmp_path) -> None:
    a = _pack(inputs, tmp_path, "pack-a")
    urls = D.publish(a, base=registry.base, channel="latest")
    puts = [p for m, p, _ in registry.requests if m == "PUT"]
    assert puts[-1] == registry.path(D.INDEX_NAME, D.INDEX_FILE) and urls[-1] == D.index_url(registry.base)
    idx = _index(registry)
    assert idx["channels"] == {"latest": "pack-a"}
    entry = idx["packs"][0]
    assert entry["name"] == "pack-a" and entry["channels"] == ["latest"]
    assert entry["manifest_sha256"] == hashlib.sha256((a / "manifest.json").read_bytes()).hexdigest()
    assert idx["history"][-1]["by"] == "publish"


def test_promote_and_pull_by_channel(inputs, registry, token, tmp_path) -> None:
    a, b = _pack(inputs, tmp_path, "pack-a"), _pack(inputs, tmp_path, "pack-b")
    D.publish(a, base=registry.base, channel="latest")
    D.promote("pack-a", "stable", base=registry.base)
    D.publish(b, base=registry.base, channel="latest")
    idx = _index(registry)
    assert idx["channels"] == {"latest": "pack-b", "stable": "pack-a"}
    got = D.pull_channel("stable", base=registry.base, packs_dir=tmp_path / "installed")
    assert got.name == "pack-a" and read_manifest(got)["name"] == "pack-a"
    r = D.promote(None, "stable", base=registry.base, from_channel="latest")
    assert r == {"channel": "stable", "name": "pack-b", "previous": "pack-a"}
    assert D.pull_channel("stable", base=registry.base, packs_dir=tmp_path / "installed").name == "pack-b"
    assert [h["by"] for h in _index(registry)["history"]] == ["publish", "promote", "publish", "promote"]


def test_a_changed_manifest_breaks_promotion_and_pull(inputs, registry, token, tmp_path) -> None:
    a = _pack(inputs, tmp_path, "pack-a")
    D.publish(a, base=registry.base, channel="latest")
    registry.files[registry.path("pack-a", "manifest.json")] = b'{"name": "pack-a", "format_version": 1}'
    with pytest.raises(D.DistributionError, match="no longer matches"):
        D.promote("pack-a", "stable", base=registry.base)
    with pytest.raises(D.DistributionError):
        D.pull_channel("latest", base=registry.base, packs_dir=tmp_path / "installed")


def test_a_failed_gate_is_refused_for_a_channel(inputs, registry, token, tmp_path) -> None:
    a = _pack(inputs, tmp_path, "pack-a")
    gate = {"passed": False, "checks": [{"check": "state flips", "passed": False}]}
    with pytest.raises(D.DistributionError, match="the gate failed .state flips."):
        D.publish(a, base=registry.base, channel="latest", gate=gate)
    assert not [x for x in registry.requests if x[0] == "PUT"]


def test_bad_channels_and_unknown_packs(inputs, registry, token, tmp_path) -> None:
    with pytest.raises(D.DistributionError, match="lowercase"):
        D.promote("x", "Stable!", base=registry.base)
    with pytest.raises(D.DistributionError, match="not in the channel index"):
        D.promote("never-published", "stable", base=registry.base)
    with pytest.raises(D.DistributionError, match="no pack on channel 'stable'"):
        D.pull_channel("stable", base=registry.base, packs_dir=tmp_path / "installed")


def test_cli_publish_promote_channels_pull(inputs, registry, token, tmp_path, capsys) -> None:
    a = _pack(inputs, tmp_path, "pack-a")
    report = tmp_path / "gate.json"
    report.write_text(json.dumps({"passed": True, "on": "2026-12-09", "checks": [{"check": "format", "passed": True}]}),
                      encoding="utf-8")
    assert main(["pack", "publish", str(a), "--url", registry.base, "--channel", "latest",
                 "--gate-report", str(report)]) == 0
    assert main(["pack", "promote", "--channel", "stable", "--from-channel", "latest", "--url", registry.base]) == 0
    assert "stable: (none) -> pack-a" in capsys.readouterr().out
    assert main(["pack", "channels", "--url", registry.base]) == 0
    out = capsys.readouterr().out
    assert "latest: pack-a" in out and "stable: pack-a" in out and "gate passed" in out
    assert main(["pack", "pull", "--channel", "stable", "--url", registry.base, "--packs-dir",
                 str(tmp_path / "installed")]) == 0
    assert capsys.readouterr().out.strip().endswith("pack-a")
    assert main(["pack", "pull", "--url", registry.base]) == 2
    assert _index(registry)["packs"][0]["gate"] == {"passed": True, "on": "2026-12-09", "failed": []}
