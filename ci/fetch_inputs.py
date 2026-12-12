#!/usr/bin/env python3
"""Fetch the inputs of a scheduled pack rebuild (`ci/run.sh refresh`, docs/updates.md). Standard library only.

- ViLeOn's built KG: a .tar.gz at --kg-url ($VILEON_KG_URL) holding documents/changes/articles(/sources).parquet and,
  ideally, release.json ({"version", "as_of", "commit"}). Only those files are taken, flat; anything else in the
  archive is ignored, and a path that leaves the folder fails. A token in $VILEON_KG_TOKEN goes as a PRIVATE-TOKEN
  header to that URL's origin only, never printed: a redirect to another origin (scheme, host and port) or to plain
  http drops it (object storage that a registry hands the download to needs none).
- vbpl.vn: metadata.parquet and relationships.parquet of the dataset at the revision `pack upstream` reported
  (Hugging Face, public; --hf-base, $VBPL_HF_BASE or $HF_ENDPOINT for a mirror).
- The texts dataset, when the pack in use was built with it (its upstream report names the texts source: a Layer-2
  pack, whose rebuild must keep the article level): every documents shard of the revision `pack upstream` pinned
  (``latest.revision``, a full commit sha, and ``latest.shards``, path -> sha256 from the tree API), each checked
  against its sha256 before it is used, into <out>/texts/<revision>/. --texts-cache ($TEXTS_CACHE_DIR) keeps shards by
  their sha256 between runs: a shard already there (checked again) is not downloaded.

Writes <out>/kg/, <out>/vbpl/, <out>/build.env (VBPL_REVISION, VBPL_AS_OF, VBPL_DATASET, TEXTS_REVISION (empty when
the pack has no texts source), TEXTS_DATASET: validated values, safe to source) and <out>/fetched.json (each file's
URL without its query and sha256).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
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
HF_BASE = "https://huggingface.co"
SHA = re.compile(r"[0-9a-f]{40}")
SHA256 = re.compile(r"[0-9a-f]{64}")
DATASET = re.compile(r"[\w.-]+/[\w.-]+")
SHARD = re.compile(r"(?:data/)?(documents-(\d{5})-of-(\d{5})\.parquet)")     # what `pack build --texts` reads


class FetchError(Exception):
    pass


def _where(url: str) -> str:
    u = urlsplit(url)
    return f"{u.scheme}://{u.netloc}{u.path}"


AUTH_HEADERS = ("Private-token", "Job-token", "Authorization")      # as urllib stores them (str.capitalize)
_DEFAULT_PORTS = {"http": 80, "https": 443}


def _origin(url: str) -> tuple[str, str, int | None] | None:
    u = urlsplit(url)
    try:
        port = u.port
    except ValueError:
        return None
    scheme = u.scheme.lower()
    return scheme, (u.hostname or "").lower(), port if port is not None else _DEFAULT_PORTS.get(scheme)


def keeps_credentials(old_url: str, new_url: str) -> bool:
    """Whether a redirect may carry the request's token: the same origin (scheme, host and port) and https (RP-8)."""
    old, new = _origin(old_url), _origin(new_url)
    return old is not None and old == new and new[0] == "https"


class _SameOriginAuth(urllib.request.HTTPRedirectHandler):
    """Follow redirects (a registry hands downloads to object storage), dropping the token on any redirect that leaves
    the origin or goes to plain http: urllib's own handler copies every header along."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and not keeps_credentials(req.full_url, new.full_url):
            for h in AUTH_HEADERS:
                new.remove_header(h)
        return new


_OPENER = urllib.request.build_opener(_SameOriginAuth())


def download(url: str, dest: Path, headers: dict[str, str] | None = None, max_bytes: int = MAX_BYTES) -> str:
    """Stream ``url`` to ``dest``; its sha256. ``headers`` (a token) never follow a redirect to another origin or to
    plain http."""
    req = urllib.request.Request(url, headers={"User-Agent": "vn-legal-validity-ci", **(headers or {})})
    h, n = hashlib.sha256(), 0
    try:
        with _OPENER.open(req, timeout=TIMEOUT) as resp, open(dest, "wb") as f:
            while chunk := resp.read(1 << 20):
                n += len(chunk)
                if n > max_bytes:
                    raise FetchError(f"{_where(url)}: larger than {max_bytes:,} bytes")
                h.update(chunk)
                f.write(chunk)
    except (OSError, ValueError) as e:      # urllib errors are OSErrors; the message never holds a header
        raise FetchError(f"GET {_where(url)}: {getattr(e, 'reason', e)}") from None
    return h.hexdigest()


def fetch_kg(url: str, out: Path, max_bytes: int = MAX_BYTES) -> dict[str, str]:
    """The KG archive's known files, flat in ``out``; ``{file: sha256}`` of what was extracted. What it extracts is
    bounded by ``max_bytes`` in all, counted from each member's size before it is written and streamed to disk (a
    small archive that unpacks to much more never fills the disk or the memory: D15)."""
    token = os.environ.get("VILEON_KG_TOKEN")
    headers = {"PRIVATE-TOKEN": token} if token else None
    out.mkdir(parents=True, exist_ok=True)
    got: dict[str, str] = {}
    total = 0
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
                total += max(m.size, 0)
                if total > max_bytes:
                    raise FetchError(f"the KG archive unpacks to more than {max_bytes:,} bytes")
                src = tar.extractfile(m)
                if src is None:
                    continue
                h = hashlib.sha256()
                with src, open(out / parts[-1], "wb") as f:
                    while block := src.read(1 << 20):
                        h.update(block)
                        f.write(block)
                got[parts[-1]] = h.hexdigest()
    missing = KG_REQUIRED - set(got)
    if missing:
        raise FetchError(f"the KG archive lacks {sorted(missing)}")
    return got


def fetch_vbpl(dataset: str, revision: str, out: Path, base: str) -> dict[str, str]:
    out.mkdir(parents=True, exist_ok=True)
    return {f: download(f"{base.rstrip('/')}/datasets/{dataset}/resolve/{revision}/data/{f}", out / f)
            for f in VBPL_FILES}


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def texts_plan(report: dict) -> tuple[str, str, dict[str, str]] | None:
    """(dataset, revision, {path: sha256}) of the texts to fetch, from the upstream report; None when the pack has
    no texts source. FetchError when the report's texts entry is not one to fetch from safely: no pinned commit, a
    shard name of another form, a sha256 that is not one, or an incomplete set of shards."""
    texts = next((s for s in report.get("sources", []) if s.get("name") == "texts"), None)
    if texts is None:
        return None
    latest, current = texts.get("latest") or {}, texts.get("current") or {}
    revision, dataset, shards = latest.get("revision"), current.get("dataset"), latest.get("shards")
    if not SHA.fullmatch(str(revision or "")) or not DATASET.fullmatch(str(dataset or "")):
        raise FetchError("the upstream report's texts revision or dataset is malformed (the pack in use has article-"
                         "level data, so its rebuild needs the texts at a pinned revision: rerun `pack upstream` "
                         "with this version)")
    if not isinstance(shards, dict) or not shards:
        raise FetchError("the upstream report lists no texts shards (rerun `pack upstream` with this version)")
    parts = []
    for path, sha in shards.items():
        m = SHARD.fullmatch(str(path))
        if m is None or not SHA256.fullmatch(str(sha)):
            raise FetchError("the upstream report's texts shards are malformed")
        parts.append(m)
    totals = {int(m.group(3)) for m in parts}
    names = [m.group(1) for m in parts]
    if len(totals) != 1 or {int(m.group(2)) for m in parts} != set(range(next(iter(totals)))) \
            or len(set(names)) != len(names):
        raise FetchError(f"the upstream report's texts shards are an incomplete set ({len(shards)})")
    return dataset, revision, dict(shards)


def fetch_texts(dataset: str, revision: str, shards: dict[str, str], out: Path, base: str,
                cache: Path | None = None) -> dict[str, dict[str, str | bool]]:
    """Every shard into ``out`` (flat, by its file name), each checked against its sha256; with ``cache``, a shard
    the cache holds under its sha256 (checked again) is linked or copied instead of downloaded, and a downloaded one
    is kept there. ``{name: {"sha256", "cached"}}``."""
    out.mkdir(parents=True, exist_ok=True)
    if cache is not None:
        cache.mkdir(parents=True, exist_ok=True)
    got: dict[str, dict[str, str | bool]] = {}
    for path, sha in sorted(shards.items()):
        name = path.rsplit("/", 1)[-1]
        dest = out / name
        kept = cache / f"{sha}.parquet" if cache is not None else None
        if kept is not None and kept.is_file():
            if sha256_of(kept) == sha:
                _place(kept, dest)
                got[name] = {"sha256": sha, "cached": True}
                continue
            kept.unlink()                               # a damaged cache entry: fetched again below
        url = f"{base.rstrip('/')}/datasets/{dataset}/resolve/{revision}/{path}"
        target = kept if kept is not None else dest
        tmp = target.with_name(f".{target.name}.part")
        digest = download(url, tmp)
        if digest != sha:
            tmp.unlink(missing_ok=True)
            raise FetchError(f"{_where(url)}: sha256 {digest[:12]}… differs from the tree's {sha[:12]}… (a changed or "
                             "incomplete download)")
        tmp.replace(target)
        if kept is not None:
            _place(kept, dest)
        got[name] = {"sha256": sha, "cached": False}
    return got


def _place(src: Path, dest: Path) -> None:
    """``src`` at ``dest``: a hard link when the two share a file system (no second copy of 2.8 GB), else a copy."""
    dest.unlink(missing_ok=True)
    try:
        os.link(src, dest)
    except OSError:
        shutil.copyfile(src, dest)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--upstream", type=Path, required=True, help="`pack upstream --json` report")
    ap.add_argument("--kg-url", default=os.environ.get("VILEON_KG_URL"), help="ViLeOn KG archive ($VILEON_KG_URL)")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--hf-base", default=os.environ.get("VBPL_HF_BASE") or os.environ.get("HF_ENDPOINT") or HF_BASE,
                    help="Hugging Face, or a mirror with its layout ($VBPL_HF_BASE, else $HF_ENDPOINT)")
    ap.add_argument("--texts-cache", type=Path, default=os.environ.get("TEXTS_CACHE_DIR") or None,
                    help="keep the texts shards here by their sha256 between runs ($TEXTS_CACHE_DIR)")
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
        if not SHA.fullmatch(revision or "") or not DATASET.fullmatch(dataset or "") \
                or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", as_of):
            raise FetchError("the upstream report's vbpl revision, dataset or date is malformed")
        texts = texts_plan(report)                     # checked before anything is downloaded
        fetched: dict = {"kg": {"url": _where(args.kg_url), "files": fetch_kg(args.kg_url, args.out / "kg")},
                         "vbpl": {"dataset": dataset, "revision": revision,
                                  "files": fetch_vbpl(dataset, revision, args.out / "vbpl", args.hf_base)}}
        if texts is not None:
            t_dataset, t_revision, shards = texts
            files = fetch_texts(t_dataset, t_revision, shards, args.out / "texts" / t_revision, args.hf_base,
                                args.texts_cache)
            fetched["texts"] = {"dataset": t_dataset, "revision": t_revision, "files": files,
                                "downloaded": sum(1 for f in files.values() if not f["cached"])}
    except (FetchError, OSError, json.JSONDecodeError, KeyError, TypeError, AttributeError) as e:
        print(f"fetch_inputs: {e}", file=sys.stderr)
        return 1
    t_rev, t_ds = (texts[1], texts[0]) if texts is not None else ("", "")
    (args.out / "build.env").write_text(f"VBPL_REVISION={revision}\nVBPL_AS_OF={as_of}\nVBPL_DATASET={dataset}\n"
                                        f"TEXTS_REVISION={t_rev}\nTEXTS_DATASET={t_ds}\n", encoding="utf-8")
    (args.out / "fetched.json").write_text(json.dumps(fetched, indent=1), encoding="utf-8")
    print(f"fetched ViLeOn KG ({len(fetched['kg']['files']) - 1} files) and vbpl {revision[:12]}"
          + (f" and the texts {t_rev[:12]} ({len(fetched['texts']['files'])} shards, "
             f"{fetched['texts']['downloaded']} downloaded)" if texts is not None else "") + f" into {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
