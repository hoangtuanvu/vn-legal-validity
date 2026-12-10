"""Release checks (stdlib): ``version [TAG]`` and ``dist DIR``.

- version: the package version (src/vn_legal_validity/__init__.py) has a CHANGELOG section; with a tag, the tag is
  ``v<version>``.
- dist: the wheel and sdist carry that version, and the wheel holds the package's modules and the vendored code.
"""

from __future__ import annotations

import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def package_version() -> str:
    text = (ROOT / "src/vn_legal_validity/__init__.py").read_text(encoding="utf-8")
    m = re.search(r'^__version__ = "([^"]+)"', text, re.M)
    if not m:
        raise SystemExit("no __version__ in src/vn_legal_validity/__init__.py")
    return m.group(1)


def check_version(tag: str | None) -> list[str]:
    v, problems = package_version(), []
    if f"## {v} " not in (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"):
        problems.append(f"CHANGELOG.md has no section '## {v} (…)'")
    if tag and tag != f"v{v}":
        problems.append(f"tag {tag} does not match the package version {v} (expected v{v})")
    return problems


def check_dist(folder: Path) -> list[str]:
    v, problems = package_version(), []
    wheels = sorted(folder.glob("vn_legal_validity-*.whl"))
    sdists = sorted(folder.glob("vn_legal_validity-*.tar.gz"))
    if len(wheels) != 1 or len(sdists) != 1:
        return [f"expected one wheel and one sdist in {folder}, found {[p.name for p in wheels + sdists]}"]
    if f"-{v}-" not in wheels[0].name or not sdists[0].name.endswith(f"-{v}.tar.gz"):
        problems.append(f"{wheels[0].name} / {sdists[0].name} do not carry version {v}")
    names = set(zipfile.ZipFile(wheels[0]).namelist())
    for need in ("vn_legal_validity/index.py", "vn_legal_validity/distribution.py", "vn_legal_validity/commands/doctor.py",
                 "vn_legal_validity/vendor/vnlegal_text.py", "vn_legal_validity/adapters/server.py"):
        if need not in names:
            problems.append(f"{wheels[0].name} lacks {need}")
    if any(n.startswith(("tests/", "examples/")) for n in names):
        problems.append(f"{wheels[0].name} ships tests or examples")
    return problems


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("version", "dist"):
        print(__doc__, file=sys.stderr)
        return 2
    problems = check_version(argv[1] if len(argv) > 1 else None) if argv[0] == "version" \
        else check_dist(Path(argv[1] if len(argv) > 1 else "dist"))
    for p in problems:
        print(f"release check: {p}", file=sys.stderr)
    print(f"release check {argv[0]}: {'ok' if not problems else 'FAILED'} (version {package_version()})")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
