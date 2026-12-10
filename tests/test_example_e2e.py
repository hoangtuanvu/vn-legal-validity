"""examples/agent_e2e.py runs offline and shows the badge, the caught citation and the single repair turn."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("langchain")

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "agent_e2e.py"


def _example():
    spec = importlib.util.spec_from_file_location("agent_e2e", EXAMPLE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_example_runs_with_the_fake_index(capsys) -> None:
    assert _example().main(["--check"]) == 0
    out = capsys.readouterr().out
    assert "Bộ luật Lao động 10/2012/QH13 [Hiệu lực tại 2026-12-09: hết hiệu lực" in out
    assert "== Repair turn sent by the middleware ==" in out and '"ok": true' in out


def test_example_runs_with_deep_agents(capsys) -> None:
    pytest.importorskip("deepagents")
    assert _example().main(["--check", "--deep"]) == 0
    assert '"after_repair": true' in capsys.readouterr().out
