"""Fail when a tracked file holds something shaped like a real key (GitLab tokens
included). The shapes are long enough that test fakes never match. A match prints the file and line, never the value.
"""

from __future__ import annotations

import re
import subprocess
import sys

SHAPES = {
    "NVIDIA API key": re.compile(r"nvapi-[A-Za-z0-9_-]{40,}"),
    "Hugging Face token": re.compile(r"\bhf_[A-Za-z0-9]{30,}\b"),
    "GitLab token": re.compile(r"\bgl(?:pat|dt|cbt|ptt|rt)-[A-Za-z0-9_-]{20,}"),
    "private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
}
SKIP_SUFFIXES = (".png", ".jpg", ".ico", ".parquet", ".lock")


def main() -> int:
    files = subprocess.run(["git", "ls-files", "-z"], capture_output=True, check=True).stdout.decode().split("\0")
    files = [f for f in files if f]
    hits = 0
    for name in files:
        if name.endswith(SKIP_SUFFIXES) or name == "ci/secret_scan.py":
            continue
        try:
            with open(name, encoding="utf-8") as fh:
                lines = fh.readlines()
        except (UnicodeDecodeError, FileNotFoundError, IsADirectoryError):
            continue
        for number, line in enumerate(lines, 1):
            for what, shape in SHAPES.items():
                if shape.search(line):
                    print(f"{name}:{number}: looks like a {what} (value not shown)")
                    hits += 1
    print(f"secret scan: {len(files)} tracked files, {hits} key-shaped strings")
    return 1 if hits else 0


if __name__ == "__main__":
    sys.exit(main())
