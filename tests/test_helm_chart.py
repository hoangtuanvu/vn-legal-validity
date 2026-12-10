"""The Helm chart renders for each deployment shape and refuses the wrong ones (skips without the helm binary)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

CHART = Path(__file__).resolve().parents[1] / "deploy" / "helm" / "vn-legal-validity"
HELM = shutil.which("helm")
pytestmark = pytest.mark.skipif(HELM is None, reason="helm is not installed")

PULL = ["--set", "pack.existingClaim=", "--set", "pack.pull.enabled=true", "--set", "pack.pull.url=https://packs.example",
        "--set", "pack.pull.manifestSha256=" + "a" * 64, "--set", "pack.pull.tokenSecret.name=pack-token"]
FULL = ["--set", "mcp.enabled=true", "--set", "auth.existingSecret=vv-tokens", "--set", "auth.adminSecret=vv-admin",
        "--set", "autoscaling.enabled=true", "--set", "networkPolicy.enabled=true", "--set", "serviceMonitor.enabled=true",
        "--set", "image.digest=sha256:" + "b" * 64, "--set", "rest.docs=false"]


def _template(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([HELM, "template", "vv", str(CHART), *args], capture_output=True, text=True, check=False)


def test_lint() -> None:
    out = subprocess.run([HELM, "lint", str(CHART)], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stdout + out.stderr


def test_default_uses_the_pvc_and_the_probes() -> None:
    out = _template()
    assert out.returncode == 0, out.stderr
    y = out.stdout
    assert "claimName: vn-legal-validity-pack" in y and "path: /readyz" in y and "path: /livez" in y
    assert "runAsUser" not in y and "fsGroup" not in y and "kind: PodDisruptionBudget" in y
    assert "VN_LEGAL_VALIDITY_API_TOKENS_FILE" not in y and "kind: HorizontalPodAutoscaler" not in y
    assert 'command: ["sleep", "5"]' in y and "--log-format" in y


def test_pull_mode_pins_the_manifest() -> None:
    out = _template(*PULL)
    assert out.returncode == 0, out.stderr
    y = out.stdout
    assert "vn-legal-validity pack pull" in y and "sha256sum -c -" in y and "VN_LEGAL_VALIDITY_PACK_TOKEN" in y
    assert "emptyDir:" in y and "claimName" not in y


def test_everything_on() -> None:
    out = _template(*FULL)
    assert out.returncode == 0, out.stderr
    y = out.stdout
    for kind in ("HorizontalPodAutoscaler", "NetworkPolicy", "ServiceMonitor", "PodDisruptionBudget"):
        assert f"kind: {kind}" in y, kind
    assert "@sha256:" + "b" * 64 in y and "VN_LEGAL_VALIDITY_API_TOKENS_FILE" in y and "VN_LEGAL_VALIDITY_ADMIN_TOKEN" in y
    assert "secretName: vv-tokens" in y and "--no-docs" in y and "- mcp" in y and "replicas:" not in y


@pytest.mark.parametrize("args", [["--set", "pack.pull.enabled=true", "--set", "pack.pull.url=https://x",
                                   "--set", "pack.pull.manifestSha256=" + "a" * 64],     # PVC and pull together
                                  ["--set", "pack.existingClaim=", "--set", "pack.pull.enabled=true",
                                   "--set", "pack.pull.url=https://x"]])                  # pull without the pin
def test_wrong_pack_settings_are_refused(args: list[str]) -> None:
    assert _template(*args).returncode != 0


REFRESH = ["--set", "refresh.enabled=true", "--set", "refresh.metadataClaim=exports", "--set", "pack.name=current",
           "--set", "pack.watch=true", "--set", "mcp.enabled=true"]


def test_no_refresh_and_no_watch_by_default() -> None:
    y = _template().stdout
    assert "kind: CronJob" not in y and "--watch" not in y


def test_refresh_overlays_on_a_schedule_and_the_pods_follow_current() -> None:
    out = _template(*REFRESH, "--set", "refresh.timeZone=Asia/Ho_Chi_Minh", "--set", "refresh.keep=3")
    assert out.returncode == 0, out.stderr
    y = out.stdout
    cron = y[y.index("kind: CronJob"):]
    for line in ("- overlay", '- "vileon-2.0.0+vbpl-8977887"', '- "/exports/status.csv"', "- --activate", '- "3"',
                 'timeZone: "Asia/Ho_Chi_Minh"', "concurrencyPolicy: Forbid", "backoffLimit: 0", "claimName: exports"):
        assert line in cron, line
    assert "readOnly: true" in cron[cron.index("name: exports"):]       # the export is only read
    assert y.count("- --watch") == 2 and y.count('value: "/packs/current"') == 2      # rest and mcp


def test_refresh_needs_the_shared_volume_and_an_export() -> None:
    assert _template(*REFRESH, *PULL).returncode != 0
    out = _template("--set", "refresh.enabled=true")
    assert out.returncode != 0 and "refresh.metadataClaim" in out.stderr
