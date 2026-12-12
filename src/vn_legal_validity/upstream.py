"""Is upstream newer than a pack? (docs/updates.md, E1)

For each source a pack records, the newest upstream state and whether a rebuild is due:

- ViLeOn: the release tags of https://github.com/tmquan/ViLeOn (``git ls-remote``; an annotated tag counts by the
  commit it points to); a rebuild is due when a release is newer than the pack's ViLeOn version. ``HEAD`` is shown,
  not used: the repository also changes for its website and docs.
- vbpl.vn: the Hugging Face dataset's latest revision (its API, no token); a rebuild is due when it is not the
  revision the pack was built from. A recorded revision too short to pin a commit (under 7 hexadecimal characters,
  or a name such as ``main``) never reads as up to date.
- The texts dataset of a pack built with ``--texts`` (tmquan/thuvienphapluat-vn-vbpl, the article-level data): its
  latest revision and that revision's documents shards (the tree API: names and sha256); a rebuild is due only when a
  shard differs from the ones the pack was built from (``sources[texts].inputs``), so a commit that touches the
  dataset's card or other files is not a 2.8 GB rebuild. The report keeps the shards of that revision
  (``latest.shards``: path -> sha256), which `ci/fetch_inputs.py` downloads and checks.
- An adopter's metadata is the adopter's own: not checked.

``HF_ENDPOINT`` points the Hugging Face API at a mirror and ``VN_LEGAL_VALIDITY_VILEON_GIT`` the ViLeOn repository at
a copy. Requests carry nothing about the user or the pack beyond the public names above.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any
from urllib.parse import urljoin, urlsplit

VILEON_GIT = "https://github.com/tmquan/ViLeOn.git"
VILEON_GIT_ENV = "VN_LEGAL_VALIDITY_VILEON_GIT"
HF_ENDPOINT = "https://huggingface.co"
HF_ENDPOINT_ENV = "HF_ENDPOINT"                          # the Hugging Face tools' own name for a mirror
HF_API = "https://huggingface.co/api/datasets/{dataset}/revision/{revision}"
HF_TREE = "/api/datasets/{dataset}/tree/{revision}{path}"
VBPL_DATASET = "th1nhng0/vietnamese-legal-documents"
TEXTS_DATASET = "tmquan/thuvienphapluat-vn-vbpl"      # article_events.TEXTS_DATASET (not imported: no polars here)
HF_SOURCES = {"vbpl": VBPL_DATASET, "texts": TEXTS_DATASET}   # source name -> its default dataset
TIMEOUT = 20
MAX_TREE_PAGES = 20
_TAG = re.compile(r"^refs/tags/v?(\d+(?:\.\d+)*)$")
_PINNED = re.compile(r"[0-9a-f]{7,40}")              # a recorded revision that names one commit (a prefix of 7+)
_SHA = re.compile(r"[0-9a-f]{40}")
_DATASET = re.compile(r"[\w.-]+/[\w.-]+")
_SHARD = re.compile(r"(?:data/)?(documents-(\d{5})-of-(\d{5})\.parquet)")    # article_events.SHARD_GLOB's names
_SHA256 = re.compile(r"[0-9a-f]{64}")
_NEXT = re.compile(r'<([^>]+)>\s*;\s*rel="?next"?')


class UpstreamError(Exception):
    """An upstream could not be reached or answered something unexpected."""


def vileon_git() -> str:
    """ViLeOn's repository: $VN_LEGAL_VALIDITY_VILEON_GIT (a copy or a mirror), else GitHub's."""
    return os.environ.get(VILEON_GIT_ENV) or VILEON_GIT


def hf_endpoint() -> str:
    """The Hugging Face API's base: $HF_ENDPOINT (a mirror), else huggingface.co."""
    return (os.environ.get(HF_ENDPOINT_ENV) or HF_ENDPOINT).rstrip("/")


def git_refs(url: str | None = None, timeout: int = 30) -> dict[str, str]:
    """``ref -> commit`` of a public git repository (``git ls-remote``; default :func:`vileon_git`); an annotated
    tag maps to its commit."""
    url = url or vileon_git()
    try:
        out = subprocess.run(["git", "ls-remote", url], capture_output=True, text=True, timeout=timeout, check=True,
                             env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}).stdout
    except FileNotFoundError:
        raise UpstreamError("git is not installed") from None
    except subprocess.TimeoutExpired:
        raise UpstreamError(f"git ls-remote {url}: no answer within {timeout} s") from None
    except subprocess.CalledProcessError as e:
        raise UpstreamError(f"git ls-remote {url}: exit {e.returncode}: {(e.stderr or '').strip()[:200]}") from None
    refs: dict[str, str] = {}
    for line in out.splitlines():
        sha, _, ref = line.partition("\t")
        if not ref:
            continue
        if ref.endswith("^{}"):
            refs[ref[:-3]] = sha.strip()          # the peeled commit of an annotated tag wins
        else:
            refs.setdefault(ref, sha.strip())
    return refs


def version_tuple(text: str | None) -> tuple[int, ...]:
    """``"v2.0"`` and ``"2.0.0"`` are the same version: (2, 0, 0)."""
    parts = [int(x) for x in re.findall(r"\d+", text or "")]
    return tuple((parts + [0, 0, 0])[:max(3, len(parts))])


def latest_release(refs: dict[str, str]) -> dict[str, str] | None:
    """The newest release tag (``vX.Y[.Z]`` or ``X.Y[.Z]``) and its commit, or None."""
    tags = [(version_tuple(m.group(1)), ref.removeprefix("refs/tags/"), refs.get(ref + "^{}", sha))
            for ref, sha in refs.items() if (m := _TAG.match(ref))]
    if not tags:
        return None
    version, tag, sha = max(tags)
    return {"tag": tag, "version": ".".join(map(str, version)), "commit": sha}


def _get_json(url: str, timeout: int) -> tuple[Any, str | None]:
    """The JSON body of ``url`` and the next page's address (a ``Link: <…>; rel="next"`` header), or UpstreamError."""
    from vn_legal_validity import __version__

    req = urllib.request.Request(url, headers={"User-Agent": f"vn-legal-validity/{__version__}",
                                               "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read(1 << 22))
            headers = getattr(resp, "headers", None)
            link = (headers.get("Link") if headers is not None else None) or ""
    except urllib.error.HTTPError as e:
        raise UpstreamError(f"GET {url}: HTTP {e.code}") from None
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as e:
        raise UpstreamError(f"GET {url}: {getattr(e, 'reason', e)}") from None
    nxt = _NEXT.search(link)
    return data, (nxt.group(1) if nxt else None)


def hf_revision(dataset: str = VBPL_DATASET, revision: str = "main", timeout: int = TIMEOUT) -> dict[str, Any]:
    """The commit a Hugging Face dataset's ``revision`` points to now: ``{"sha", "last_modified"}``."""
    url = f"{hf_endpoint()}/api/datasets/{dataset}/revision/{revision}"
    data, _ = _get_json(url, timeout)
    sha = data.get("sha") if isinstance(data, dict) else None
    if not isinstance(sha, str) or not _SHA.fullmatch(sha):
        raise UpstreamError(f"GET {url}: no commit sha in the answer")
    return {"sha": sha, "last_modified": data.get("lastModified")}


def on_endpoint(url: str, endpoint: str | None = None) -> bool:
    """Whether ``url`` is on the Hugging Face endpoint (:func:`hf_endpoint`): its scheme, host and port, under its
    path. A tree page's ``next`` link is followed only then (RP-10, D15: never another host, never ``file://``)."""
    base = urlsplit(endpoint or hf_endpoint())
    u = urlsplit(url)
    try:
        same = (u.scheme.lower(), (u.hostname or "").lower(), u.port) == \
            (base.scheme.lower(), (base.hostname or "").lower(), base.port)
    except ValueError:              # a port that is not a number
        return False
    root = base.path.rstrip("/") + "/"
    return same and u.scheme.lower() in ("http", "https") and (u.path + "/").startswith(root)


def hf_tree(dataset: str, revision: str, path: str = "", timeout: int = TIMEOUT) -> list[dict[str, Any]]:
    """The entries of a folder of a Hugging Face dataset at ``revision`` (its tree API, every page): ``type``,
    ``path``, ``size`` and, for a file stored in LFS, ``lfs.oid`` (the file's sha256). A next page outside the
    endpoint (another host or scheme, ``file://``) is an UpstreamError, never followed."""
    url: str | None = f"{hf_endpoint()}{HF_TREE.format(dataset=dataset, revision=revision, path=f'/{path}' if path else '')}"
    entries: list[dict[str, Any]] = []
    for _ in range(MAX_TREE_PAGES):
        if url is None:
            return entries
        data, nxt = _get_json(url, timeout)
        if not isinstance(data, list) or not all(isinstance(e, dict) for e in data):
            raise UpstreamError(f"the tree of {dataset}@{revision[:12]}: not a list of entries")
        entries += data
        if nxt is not None:
            nxt = urljoin(url, nxt)              # a relative link names a page of the same endpoint
            if not on_endpoint(nxt):
                raise UpstreamError(f"the tree of {dataset}@{revision[:12]}: a next page outside {hf_endpoint()}")
        url = nxt
    raise UpstreamError(f"the tree of {dataset}@{revision[:12]}: more than {MAX_TREE_PAGES} pages")


def texts_shards(dataset: str, revision: str, tree: Callable[..., list[dict[str, Any]]] | None = None
                 ) -> dict[str, str]:
    """The documents shards of the texts dataset at ``revision``: ``{path: sha256}`` (at the top, or in ``data/``,
    as `pack build --texts` reads them). UpstreamError when there are none, when a shard is not in LFS (no sha256 to
    check a download against), or when the set is incomplete (``documents-NNNNN-of-MMMMM``: every N below M)."""
    tree = tree or hf_tree

    def entries_of(path: str = "") -> list[dict[str, Any]]:
        got = tree(dataset, revision, path) if path else tree(dataset, revision)
        if not isinstance(got, list) or not all(isinstance(e, dict) for e in got):
            raise UpstreamError(f"the tree of {dataset}@{revision[:12]}: not a list of entries")
        return got

    def shards(entries: list[dict[str, Any]]) -> dict[str, str]:
        out = {}
        for e in entries:
            path = e.get("path")
            if e.get("type") == "file" and isinstance(path, str) and _SHARD.fullmatch(path):
                lfs = e.get("lfs")             # a mirror's answer may hold anything here (RP-11): no crash
                oid = lfs.get("oid") if isinstance(lfs, dict) else None
                if not isinstance(oid, str) or not _SHA256.fullmatch(oid):
                    raise UpstreamError(f"{dataset}@{revision[:12]}: {path} has no sha256 (not stored in LFS)")
                out[path] = oid
        return out

    top = entries_of()
    found = shards(top)
    if not found and any(e.get("type") == "directory" and e.get("path") == "data" for e in top):
        found = shards(entries_of("data"))
    if not found:
        raise UpstreamError(f"{dataset}@{revision[:12]}: no documents-*.parquet shards")
    parts = [_SHARD.fullmatch(p) for p in found]
    totals = {int(m.group(3)) for m in parts if m}
    indexes = {int(m.group(2)) for m in parts if m}
    if len(totals) != 1 or indexes != set(range(totals.pop())):
        raise UpstreamError(f"{dataset}@{revision[:12]}: an incomplete set of shards ({len(found)})")
    return dict(sorted(found.items()))


def _pinned(revision: str | None, sha: str) -> bool:
    """Whether a recorded ``revision`` names the upstream commit ``sha``: the full sha or a prefix of at least 7
    hexadecimal characters (a shorter or symbolic one, such as "7" or "main", pins nothing)."""
    rev = (revision or "").strip().lower()
    return bool(_PINNED.fullmatch(rev)) and sha.lower().startswith(rev)


def check(manifest: dict[str, Any], *, git: Callable[[str], dict[str, str]] | None = None,
          hf: Callable[..., dict[str, Any]] | None = None,
          tree: Callable[..., list[dict[str, Any]]] | None = None) -> dict[str, Any]:
    """For each source of the pack: what it was built from, the newest upstream state, ``rebuild_due``; and
    ``unreachable`` (sources that could not be checked). ``git``, ``hf`` and ``tree`` replace the fetchers
    (:func:`git_refs`, :func:`hf_revision`, :func:`hf_tree`)."""
    git = git or git_refs
    hf = hf or hf_revision
    report: list[dict[str, Any]] = []
    for s in manifest.get("sources", []):
        name = s.get("name")
        if name == "vileon":
            current = {"version": s.get("version"), "commit": s.get("commit")}
            try:
                refs = git(vileon_git())
            except UpstreamError as e:
                report.append({"name": name, "current": current, "latest": None, "rebuild_due": False,
                               "error": str(e)})
                continue
            rel = latest_release(refs)
            latest: dict[str, str | None] = {"tag": None, "version": None, "commit": None, **(rel or {}),
                                             "head": refs.get("HEAD")}
            due = bool(rel and current["version"] and version_tuple(rel["version"]) > version_tuple(current["version"]))
            report.append({"name": name, "current": current, "latest": latest, "rebuild_due": due, "error": None})
        elif name in HF_SOURCES:
            dataset = s.get("dataset") or HF_SOURCES[name]
            current = {"dataset": dataset, "revision": s.get("revision")}
            try:
                info = hf(dataset, "main")
                if not isinstance(info, dict) or not isinstance(info.get("sha"), str) or not _SHA.fullmatch(info["sha"]):
                    raise UpstreamError(f"{dataset}: no commit sha in the answer")
                entry = _texts_entry(s, dataset, info, tree) if name == "texts" else None
            except UpstreamError as e:
                report.append({"name": name, "current": current, "latest": None, "rebuild_due": False,
                               "error": str(e)})
                continue
            except (AttributeError, KeyError, TypeError, ValueError) as e:     # an answer of an unexpected shape
                report.append({"name": name, "current": current, "latest": None, "rebuild_due": False,
                               "error": f"{dataset}: an answer of an unexpected shape ({type(e).__name__})"})
                continue
            if entry is not None:
                report.append({"name": name, "current": {**current, "shards": len(s.get("inputs") or {})}, **entry,
                               "error": None})
                continue
            report.append({"name": name, "current": current,
                           "latest": {"revision": info["sha"], "last_modified": info.get("last_modified")},
                           "rebuild_due": not _pinned(current["revision"], info["sha"]), "error": None})
        else:
            report.append({"name": name, "current": None, "latest": None, "rebuild_due": False,
                           "error": None, "note": "not checked: the adopter's own data"})
    return {"pack": manifest.get("name"), "checked_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
            "sources": report, "rebuild_due": any(r["rebuild_due"] for r in report),
            "unreachable": [r["name"] for r in report if r.get("error")]}


def _texts_entry(source: dict[str, Any], dataset: str, info: dict[str, Any],
                 tree: Callable[..., list[dict[str, Any]]] | None) -> dict[str, Any]:
    """The texts dataset's ``latest`` (its revision, that revision's shards) and ``rebuild_due``: due only when a
    documents shard differs from the pack's (by name and sha256); the revision alone decides nothing, since the
    dataset also changes for its card and other files."""
    shards = texts_shards(dataset, info["sha"], tree)
    inputs = source.get("inputs")
    recorded: dict[str, Any] = inputs if isinstance(inputs, dict) else {}
    now = {p.rsplit("/", 1)[-1]: sha for p, sha in shards.items()}
    changed = sorted(set(now.items()) ^ {(str(k), str(v).lower()) for k, v in recorded.items()})
    changed_names = len({n for n, _ in changed})
    # a pack that does not record its shards: the revision is all there is to compare
    due = changed_names > 0 if recorded else not _pinned(source.get("revision"), info["sha"])
    return {"latest": {"revision": info["sha"], "last_modified": info.get("last_modified"), "shards": shards,
                       "changed_shards": changed_names if recorded else None},
            "rebuild_due": due}


def text(report: dict[str, Any]) -> str:
    """The report for a terminal."""
    lines = [f"pack {report['pack']} (checked {report['checked_at']})"]
    for r in report["sources"]:
        if r.get("note"):
            lines.append(f"  {r['name']}: {r['note']}")
            continue
        state = "unreachable: " + r["error"] if r.get("error") else ("REBUILD DUE" if r["rebuild_due"] else "up to date")
        if r["name"] == "vileon":
            cur, lat = r["current"], r["latest"] or {}
            latest = f"{lat.get('tag')} ({(lat.get('commit') or '')[:7]})" if lat.get("tag") else "no release tag"
            lines.append(f"  vileon: built from {cur.get('version')}"
                         + (f" ({cur['commit'][:7]})" if cur.get("commit") else "")
                         + f"; latest release {latest}; HEAD {(lat.get('head') or '-')[:7]}: {state}")
        else:
            cur, lat = r["current"], r["latest"] or {}
            shards = ""
            if isinstance(lat.get("shards"), dict):
                changed = lat.get("changed_shards")
                shards = f"; {len(lat['shards'])} shards" + (
                    "" if changed is None else ", none changed" if changed == 0 else f", {changed} changed")
            lines.append(f"  {r['name']}: built from {(cur.get('revision') or 'unknown')[:12]}; latest "
                         f"{(lat.get('revision') or '-')[:12]} ({lat.get('last_modified') or '-'}){shards}: {state}")
    lines.append("rebuild due: " + ("yes" if report["rebuild_due"] else "no")
                 + (f"; could not check: {', '.join(report['unreachable'])}" if report["unreachable"] else ""))
    return "\n".join(lines) + "\n"
