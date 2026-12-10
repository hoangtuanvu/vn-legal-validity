#!/usr/bin/env python3
"""Fetch the inputs of a scheduled pack rebuild (`ci/run.sh refresh`, docs/updates.md). Standard library only.

- ViLeOn's built KG: a .tar.gz at --kg-url ($VILEON_KG_URL) holding documents/changes/articles(/sources).parquet and,
  ideally, release.json ({"version", "as_of", "commit"}). Only those files are taken, flat; anything else in the
  archive is ignored, and a path that leaves the folder fails. A token in $VILEON_KG_TOKEN goes as a PRIVATE-TOKEN
  header to that URL's host only, never printed.
- vbpl.vn: metadata.parquet and relationships.parquet of the dataset at the revision `pack upstream` reported
  (Hugging Face, public; --hf-base or $VBPL_HF_BASE for a mirror).

Writes <out>/kg/, <out>/vbpl/, <out>/build.env (VBPL_REVISION, VBPL_AS_OF, VBPL_DATASET: validated values, safe to
source) and <out>/fetched.json (each file's URL without its query and sha256).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

KG_FILES = {"documents.parquet", "changes.parquet", "articles.parquet", "sources.parquet", "release.json"}
KG_REQUIRED = {"documents.parquet", "changes.parquet", "articles.parquet"}
VBPL_FILES = ("metadata.parquet", "relationships.parquet")
MAX_BYTES = 2 * 1024**3
TIMEOUT = 120


class FetchError(Exception):
    pass


def _where(url: str) -> str:
    u = urlsplit(url)
    return f"{u.scheme}://{u.netloc}{u.path}"


def download(url: str, dest: Path, headers: dict[str, str] | None = None, max_bytes: int = MAX_BYTES) -> str:
    """Stream ``url`` to ``dest``; its sha256."""
    req = urllib.request.Request(url, headers={"User-Agent": "vn-legal-validity-ci", **(headers or {})})
    h, n = hashlib.sha256(), 0
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp, open(dest, "wb") as f:
            while chunk := resp.read(1 << 20):
                n += len(chunk)
                if n > max_bytes:
                    raise FetchError(f"{_where(url)}: larger than {max_bytes:,} bytes")
                h.update(chunk)
                f.write(chunk)
    except (OSError, ValueError) as e:      # urllib errors are OSErrors; the message never holds a header
        raise FetchError(f"GET {_where(url)}: {getattr(e, 'reason', e)}") from None
    return h.hexdigest()


def fetch_kg(url: str, out: Path) -> dict[str, str]:
    """The KG archive's known files, flat in ``out``; ``{file: sha256}`` of what was extracted."""
    token = os.environ.get("VILEON_KG_TOKEN")
    headers = {"PRIVATE-TOKEN": token} if token else None
    out.mkdir(parents=True, exist_ok=True)
    got: dict[str, str] = {}
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / "kg.tar.gz"
        got["archive"] = download(url, archive, headers)
        with tarfile.open(archive, "r:*") as tar:
            for m in tar:
                parts = PurePosixPath(m.name).parts
                if m.name.startswith("/") or ".." in parts:
                    raise FetchError(f"unsafe path in the KG archive: {m.name!r}")
                if not m.isfile() or not parts or parts[-1] not in KG_FILES:
                    continue
                if parts[-1] in got:
                    raise FetchError(f"the KG archive holds {parts[-1]} twice")
                src = tar.extractfile(m)
                if src is None:
                    continue
                data = src.read()
                (out / parts[-1]).write_bytes(data)
                got[parts[-1]] = hashlib.sha256(data).hexdigest()
    missing = KG_REQUIRED - set(got)
    if missing:
        raise FetchError(f"the KG archive lacks {sorted(missing)}")
    return got


def fetch_vbpl(dataset: str, revision: str, out: Path, base: str) -> dict[str, str]:
    out.mkdir(parents=True, exist_ok=True)
    return {f: download(f"{base.rstrip('/')}/datasets/{dataset}/resolve/{revision}/data/{f}", out / f)
            for f in VBPL_FILES}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--upstream", type=Path, required=True, help="`pack upstream --json` report")
    ap.add_argument("--kg-url", default=os.environ.get("VILEON_KG_URL"), help="ViLeOn KG archive ($VILEON_KG_URL)")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--hf-base", default=os.environ.get("VBPL_HF_BASE", "https://huggingface.co"))
    args = ap.parse_args(argv)
    try:
        if not args.kg_url:
            raise FetchError("no --kg-url / $VILEON_KG_URL (an artifact of ViLeOn's built KG: docs/updates.md)")
        report = json.loads(args.upstream.read_text(encoding="utf-8"))
        vbpl = next((s for s in report.get("sources", []) if s.get("name") == "vbpl"), None)
        if not vbpl or not vbpl.get("latest"):
            raise FetchError("the upstream report has no vbpl revision")
        revision = vbpl["latest"]["revision"]
        dataset = vbpl["current"]["dataset"]
        as_of = (vbpl["latest"].get("last_modified") or "")[:10]
        if not re.fullmatch(r"[0-9a-f]{40}", revision or "") or not re.fullmatch(r"[\w.-]+/[\w.-]+", dataset or "") \
                or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", as_of):
            raise FetchError("the upstream report's vbpl revision, dataset or date is malformed")
        fetched = {"kg": {"url": _where(args.kg_url), "files": fetch_kg(args.kg_url, args.out / "kg")},
                   "vbpl": {"dataset": dataset, "revision": revision,
                            "files": fetch_vbpl(dataset, revision, args.out / "vbpl", args.hf_base)}}
    except (FetchError, OSError, json.JSONDecodeError, KeyError) as e:
        print(f"fetch_inputs: {e}", file=sys.stderr)
        return 1
    (args.out / "build.env").write_text(f"VBPL_REVISION={revision}\nVBPL_AS_OF={as_of}\nVBPL_DATASET={dataset}\n",
                                        encoding="utf-8")
    (args.out / "fetched.json").write_text(json.dumps(fetched, indent=1), encoding="utf-8")
    print(f"fetched ViLeOn KG ({len(fetched['kg']['files']) - 1} files) and vbpl {revision[:12]} into {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
