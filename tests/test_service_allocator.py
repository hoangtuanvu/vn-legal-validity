"""The services and doctor set polars' allocator options before polars loads (vn_legal_validity._allocator).

Each case runs in a fresh interpreter: the option counts only when it is in the environment as polars loads."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from vn_legal_validity import _allocator

PROBE = ("import json, os, sys; {imports}; from vn_legal_validity import _allocator as a; "
         "print(json.dumps([a.STATE, os.environ.get(a.ENV), 'polars' in sys.modules, a.tuned()]))")


def _probe(imports: str, env_value: str | None = None) -> list:
    env = {k: v for k, v in os.environ.items() if k != _allocator.ENV}
    if env_value is not None:
        env[_allocator.ENV] = env_value
    out = subprocess.run([sys.executable, "-c", PROBE.format(imports=imports)], capture_output=True, text=True,
                         env=env, check=True)
    return json.loads(out.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize("module", ["vn_legal_validity.commands.serve", "vn_legal_validity.commands.mcp",
                                    "vn_legal_validity.commands.doctor", "vn_legal_validity.service"])
def test_a_service_or_doctor_sets_the_option_before_polars_loads(module) -> None:
    """polars puts its own defaults first and the environment's value after them: the last value of an option wins."""
    state, value, polars_loaded, tuned = _probe(f"import {module}")
    assert state == "tuned" and value.endswith("," + _allocator.CONF) and polars_loaded and tuned


def test_the_environment_s_own_value_wins() -> None:
    state, value, _, tuned = _probe("import vn_legal_validity.commands.serve", "narenas:2")
    assert state == "operator" and value.endswith(",narenas:2") and not tuned
    state, value, _, tuned = _probe("import vn_legal_validity.commands.serve", "dirty_decay_ms:0")
    assert state == "operator" and value.endswith(",dirty_decay_ms:0") and tuned


def test_after_polars_it_changes_nothing() -> None:
    """Too late to matter, so not even child processes see it: polars' own defaults stay."""
    state, value, _, tuned = _probe("import polars; import vn_legal_validity.service")
    assert state == "late" and _allocator.CONF not in value and not tuned


def test_the_library_leaves_the_environment_alone() -> None:
    """An adopter's own process (the library, or a command module imported without the CLI) keeps polars' options."""
    state, value, _, tuned = _probe("import vn_legal_validity.index; import vn_legal_validity.commands.check")
    assert state == "late" and _allocator.CONF not in value and not tuned


@pytest.mark.parametrize(("value", "gives_back"), [(None, False), ("dirty_decay_ms:0", True),
                                                   ("muzzy_decay_ms:0, dirty_decay_ms:0", True),
                                                   ("dirty_decay_ms:500,muzzy_decay_ms:1000,dirty_decay_ms:0", True),
                                                   ("dirty_decay_ms:0,dirty_decay_ms:500", False),
                                                   ("dirty_decay_ms:10000", False), ("narenas:2", False), ("", False),
                                                   ("dirty_decay_ms", False)])
def test_which_values_give_memory_back(value, gives_back) -> None:
    assert _allocator.gives_back(value) is gives_back


# FIX-MEM-1 fixed: cli.py imports vn_legal_validity._allocator before any command module.
def test_every_command_of_the_cli_sets_the_option_before_polars_loads() -> None:
    """A one-shot command loads the whole pack too: `selftest` in a container with 18 CPUs needed 544-576 MiB
    without it and 384 MiB with it (the memory ladders). The fix: import vn_legal_validity._allocator in cli.py first."""
    state, value, _, tuned = _probe("import vn_legal_validity.cli; import vn_legal_validity.commands.selftest")
    assert state == "tuned" and tuned
