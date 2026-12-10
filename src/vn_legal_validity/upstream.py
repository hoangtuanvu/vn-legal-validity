"""Is upstream newer than a pack? (docs/updates.md, E1)

For each source a pack records, the newest upstream state and whether a rebuild is due:

- ViLeOn: the release tags of https://github.com/tmquan/ViLeOn (``git ls-remote``; an annotated tag counts by the
  commit it points to); a rebuild is due when a release is newer than the pack's ViLeOn version. ``HEAD`` is shown,
  not used: the repository also changes for its website and docs.
- vbpl.vn: the Hugging Face dataset's latest revision (its API, no token); a rebuild is due when it is not the
  revision the pack was built from.
- An adopter's metadata is the adopter's own: not checked.

Requests carry nothing about the user or the pack beyond the public names above.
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

VILEON_GIT = "https://github.com/tmquan/ViLeOn.git"
HF_API = "https://huggingface.co/api/datasets/{dataset}/revision/{revision}"
VBPL_DATASET = "th1nhng0/vietnamese-legal-documents"
TIMEOUT = 20
_TAG = re.compile(r"^refs/tags/v?(\d+(?:\.\d+)*)$")


class UpstreamError(Exception):
    """An upstream could not be reached or answered something unexpected."""


def git_refs(url: str = VILEON_GIT, timeout: int = 30) -> dict[str, str]:
    """``ref -> commit`` of a public git repository (``git ls-remote``); an annotated tag maps to its commit."""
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


def hf_revision(dataset: str = VBPL_DATASET, revision: str = "main", timeout: int = TIMEOUT) -> dict[str, Any]:
    """The commit a Hugging Face dataset's ``revision`` points to now: ``{"sha", "last_modified"}``."""
    from vn_legal_validity import __version__

    url = HF_API.format(dataset=dataset, revision=revision)
    req = urllib.request.Request(url, headers={"User-Agent": f"vn-legal-validity/{__version__}",
                                               "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read(1 << 20))
    except urllib.error.HTTPError as e:
        raise UpstreamError(f"GET {url}: HTTP {e.code}") from None
    except (urllib.error.URLError, OSError, json.JSONDecodeError) as e:
        raise UpstreamError(f"GET {url}: {getattr(e, 'reason', e)}") from None
    sha = data.get("sha") if isinstance(data, dict) else None
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise UpstreamError(f"GET {url}: no commit sha in the answer")
    return {"sha": sha, "last_modified": data.get("lastModified")}


def check(manifest: dict[str, Any], *, git: Callable[[str], dict[str, str]] | None = None,
          hf: Callable[..., dict[str, Any]] | None = None) -> dict[str, Any]:
    """For each source of the pack: what it was built from, the newest upstream state, ``rebuild_due``; and
    ``unreachable`` (sources that could not be checked)."""
    git = git or git_refs
    hf = hf or hf_revision
    report: list[dict[str, Any]] = []
    for s in manifest.get("sources", []):
        name = s.get("name")
        if name == "vileon":
            current = {"version": s.get("version"), "commit": s.get("commit")}
            try:
                refs = git(VILEON_GIT)
            except UpstreamError as e:
                report.append({"name": name, "current": current, "latest": None, "rebuild_due": False,
                               "error": str(e)})
                continue
            rel = latest_release(refs)
            latest: dict[str, str | None] = {"tag": None, "version": None, "commit": None, **(rel or {}),
                                             "head": refs.get("HEAD")}
            due = bool(rel and current["version"] and version_tuple(rel["version"]) > version_tuple(current["version"]))
            report.append({"name": name, "current": current, "latest": latest, "rebuild_due": due, "error": None})
        elif name == "vbpl":
            dataset = s.get("dataset") or VBPL_DATASET
            current = {"dataset": dataset, "revision": s.get("revision")}
            try:
                info = hf(dataset, "main")
            except UpstreamError as e:
                report.append({"name": name, "current": current, "latest": None, "rebuild_due": False,
                               "error": str(e)})
                continue
            rev = (current["revision"] or "").lower()
            due = not rev or rev == "unknown" or not info["sha"].lower().startswith(rev)
            report.append({"name": name, "current": current,
                           "latest": {"revision": info["sha"], "last_modified": info.get("last_modified")},
                           "rebuild_due": due, "error": None})
        else:
            report.append({"name": name, "current": None, "latest": None, "rebuild_due": False,
                           "error": None, "note": "not checked: the adopter's own data"})
    return {"pack": manifest.get("name"), "checked_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
            "sources": report, "rebuild_due": any(r["rebuild_due"] for r in report),
            "unreachable": [r["name"] for r in report if r.get("error")]}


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
            lines.append(f"  vbpl: built from {(cur.get('revision') or 'unknown')[:12]}; latest "
                         f"{(lat.get('revision') or '-')[:12]} ({lat.get('last_modified') or '-'}): {state}")
    lines.append("rebuild due: " + ("yes" if report["rebuild_due"] else "no")
                 + (f"; could not check: {', '.join(report['unreachable'])}" if report["unreachable"] else ""))
    return "\n".join(lines) + "\n"
