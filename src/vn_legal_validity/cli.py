"""vn-legal-validity command line. Each subcommand is a module in vn_legal_validity.commands with
``add_arguments(parser)`` and ``run(args) -> int``, imported only when that command runs."""

from __future__ import annotations

import argparse
import importlib
import sys
from collections.abc import Sequence

# Before any command imports polars: a one-shot command loads the whole pack too, so polars' allocator is told to give
# freed memory back at once, as the services do (an operator's _RJEM_MALLOC_CONF wins). `selftest` in a Linux container
# with 18 CPUs: 544-576 MiB without it, 384 MiB with it (FIX-MEM-1).
from vn_legal_validity import _allocator  # noqa: F401  (imported for its effect)

COMMANDS: dict[str, tuple[str, str]] = {
    "pack": ("vn_legal_validity.commands.pack", "build a data pack from ViLeOn (and vbpl.vn) tables, or show one"),
    "selftest": ("vn_legal_validity.commands.selftest", "load the pack, check its checksums and answer known questions"),
    "doctor": ("vn_legal_validity.commands.doctor", "is this install ready: version, extras, the pack, data age, memory"),
    "state": ("vn_legal_validity.commands.lookup", "a document's validity on a date"),
    "resolve": ("vn_legal_validity.commands.lookup", "resolve a written reference to a document"),
    "check": ("vn_legal_validity.commands.check", "check the citations of an answer"),
    "audit": ("vn_legal_validity.commands.audit", "check every answer of a JSONL answer bank or log"),
    "audit-pack": ("vn_legal_validity.commands.audit_pack", "the accuracy audit: a stratified sheet for a reviewer, and its score"),
    "coverage": ("vn_legal_validity.commands.coverage", "how much of a document list the pack can resolve and date"),
    "changes": ("vn_legal_validity.commands.changes", "change events effective in a date range"),
    "serve": ("vn_legal_validity.commands.serve", "REST service (extra: server)"),
    "mcp": ("vn_legal_validity.commands.mcp", "MCP server (extra: mcp)"),
}


def _usage() -> str:
    width = max(map(len, COMMANDS))
    lines = ["usage: vn-legal-validity <command> [options]", "", "commands:"]
    lines += [f"  {name.ljust(width)}  {help_}" for name, (_, help_) in COMMANDS.items()]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(_usage())
        return 0 if args else 2
    name = args[0]
    if name not in COMMANDS:
        print(f"vn-legal-validity: unknown command {name!r}\n\n{_usage()}", file=sys.stderr)
        return 2
    module_name, help_ = COMMANDS[name]
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as e:
        print(f"vn-legal-validity {name}: not available ({e.name} is missing)", file=sys.stderr)
        return 2
    parser = argparse.ArgumentParser(prog=f"vn-legal-validity {name}", description=help_)
    module.add_arguments(parser, name)
    return int(module.run(parser.parse_args(args[1:]), name) or 0)


if __name__ == "__main__":
    sys.exit(main())
