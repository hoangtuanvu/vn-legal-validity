"""One way for every command to find and load the index, and to report failures.

Pack lookup (the core's ``ValidityIndex.load``): ``--pack`` (a path or a name), else ``$VN_LEGAL_VALIDITY_PACK``,
else the newest local pack. Services (``serve``, ``mcp``) pass ``explicit=True``: they never pick a pack on their
own. Failures print ``vn-legal-validity <command>: <why>`` and the command exits 2.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
from typing import Any

PACK_ENV = "VN_LEGAL_VALIDITY_PACK"


class IndexUnavailable(Exception):
    """No pack could be found or loaded, or this build has no core."""


def add_pack_arguments(parser: argparse.ArgumentParser, *, profile: bool = True) -> None:
    parser.add_argument("--pack", default=None,
                        help=f"pack path or name (default: ${PACK_ENV}, else the newest local pack)")
    if profile:
        parser.add_argument("--profile", default=None,
                            help="vileon, vileon+vbpl, or with an adopter's metadata vileon+vbpl+metadata / "
                                 "vileon+metadata (default: the pack's default profile)")


def add_pack_argument(parser: argparse.ArgumentParser) -> None:
    """``--pack`` only (the commands that always use the pack's default profile)."""
    add_pack_arguments(parser, profile=False)


def load_index(pack: str | None = None, profile: str | None = None, *, explicit: bool = False) -> Any:
    """The ValidityIndex, or IndexUnavailable with the reason. ``explicit``: --pack or $VN_LEGAL_VALIDITY_PACK only."""
    if explicit and not (pack or os.environ.get(PACK_ENV)):
        raise IndexUnavailable(f"no pack: pass --pack or set {PACK_ENV} (a service never picks a pack on its own)")
    try:
        from vn_legal_validity.index import ValidityIndex
        from vn_legal_validity.pack import PackError
    except ModuleNotFoundError as e:
        if (e.name or "").startswith("vn_legal_validity"):
            raise IndexUnavailable("the core (vn_legal_validity.index) is not in this build") from None
        raise
    try:
        return ValidityIndex.load(pack, profile=profile)
    except PackError as e:
        raise IndexUnavailable(str(e)) from None


def fail(name: str, message: str) -> int:
    print(f"vn-legal-validity {name}: {message}", file=sys.stderr)
    return 2


def load_or_report(args: argparse.Namespace, name: str, *, explicit: bool = False) -> Any | None:
    """The index for ``--pack`` / ``--profile``, or None after printing why it cannot be loaded."""
    try:
        return load_index(getattr(args, "pack", None), getattr(args, "profile", None), explicit=explicit)
    except IndexUnavailable as e:
        fail(name, str(e))
        return None


def _plain(obj: Any) -> Any:
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {k: _plain(v) for k, v in dataclasses.asdict(obj).items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(x) for x in obj]
    if isinstance(obj, dict):
        return {str(k): _plain(v) for k, v in obj.items()}
    return obj


def dump(obj: Any) -> str:
    """JSON for command output: dataclasses as objects, Vietnamese kept readable."""
    return json.dumps(_plain(obj), ensure_ascii=False, indent=1, default=str)
