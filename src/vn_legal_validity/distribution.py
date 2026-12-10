"""Publish and pull data packs (docs/release.md): a pack travels as a deterministic tar.gz, the archive's sha256
and the pack's manifest, on a GitLab generic package registry or any server with the same layout (`pack archive`
writes it to a folder: for a static host such as a GitHub release, or for an offline copy):

    <base>/<pack name>/<pack name>.tar.gz
    <base>/<pack name>/<pack name>.tar.gz.sha256
    <base>/<pack name>/manifest.json

Standard library only. A token comes from the environment (``VN_LEGAL_VALIDITY_PACK_TOKEN`` or ``VN_LEGAL_VALIDITY_GITLAB_TOKEN``, else GitLab CI's
``CI_JOB_TOKEN``), goes only into a request header to the registry's own origin, and is never printed, logged,
stored or sent along a redirect to another host.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import shutil
import tarfile
import tempfile
import urllib.error
import urllib.request
import uuid
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote, urlsplit

from vn_legal_validity import pack as _pack
from vn_legal_validity._site import DEFAULT_PACK_URL
from vn_legal_validity.pack import FORMAT_VERSION_METADATA, PackError, format_problem, read_manifest, verify

DEFAULT_BASE = DEFAULT_PACK_URL      # this build's default registry (_site.py); empty: --url or the env var
BASE_ENV = "VN_LEGAL_VALIDITY_PACK_URL"
TOKEN_ENV = "VN_LEGAL_VALIDITY_GITLAB_TOKEN"
PACK_TOKEN_ENV = "VN_LEGAL_VALIDITY_PACK_TOKEN"   # the name the Helm init container sets
MAX_ARCHIVE_BYTES = 2 * 1024**3
MAX_SMALL_BYTES = 1024**2          # manifest.json and the .sha256 file
TIMEOUT = 60
_AUTH_HEADERS = ("Private-token", "Job-token", "Authorization")   # as urllib stores them (str.capitalize)


class DistributionError(PackError):
    """A pack could not be published or pulled; the message never contains a token."""


def default_base() -> str:
    base = os.environ.get(BASE_ENV) or DEFAULT_BASE
    if not base:
        raise DistributionError(f"no pack registry: pass --url or set {BASE_ENV}")
    return base


def archive_name(name: str) -> str:
    return f"{name}.tar.gz"


def quote_name(name: str) -> str:
    return quote(name, safe="")


def file_url(base: str, name: str, file: str) -> str:
    return f"{base.rstrip('/')}/{quote_name(name)}/{quote(file, safe='')}"


def _auth() -> dict[str, str]:
    for env in (PACK_TOKEN_ENV, TOKEN_ENV):
        if token := os.environ.get(env):
            return {"PRIVATE-TOKEN": token}
    if token := os.environ.get("CI_JOB_TOKEN"):
        return {"JOB-TOKEN": token}
    return {}


class _SameOriginAuth(urllib.request.HTTPRedirectHandler):
    """Follow redirects (registries hand downloads to object storage), dropping credentials across origins."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and urlsplit(newurl).netloc != urlsplit(req.full_url).netloc:
            for h in _AUTH_HEADERS:
                new.remove_header(h)
        return new


_OPENER = urllib.request.build_opener(_SameOriginAuth())


def _where(url: str) -> str:
    u = urlsplit(url)
    return f"{u.scheme}://{u.netloc}{u.path}"


def _open(req: urllib.request.Request) -> Any:
    try:
        return _OPENER.open(req, timeout=TIMEOUT)
    except urllib.error.HTTPError as e:
        raise DistributionError(f"{req.get_method()} {_where(req.full_url)}: HTTP {e.code}") from None
    except (urllib.error.URLError, OSError) as e:
        reason = getattr(e, "reason", e)
        if isinstance(reason, (BrokenPipeError, ConnectionResetError)):
            reason = ("the registry closed the connection before the request was sent (usually a rejected token, "
                      "or a size limit)")
        raise DistributionError(f"{req.get_method()} {_where(req.full_url)}: {reason}") from None


def _get_small(url: str) -> bytes | None:
    """The body of a small file, or None when the registry has no such file (HTTP 404)."""
    req = urllib.request.Request(url, headers=_auth())
    try:
        resp = _OPENER.open(req, timeout=TIMEOUT)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise DistributionError(f"GET {_where(url)}: HTTP {e.code}") from None
    except (urllib.error.URLError, OSError) as e:
        if isinstance(getattr(e, "reason", e), FileNotFoundError):   # a file:// folder without that file
            return None
        raise DistributionError(f"GET {_where(url)}: {getattr(e, 'reason', e)}") from None
    with resp:
        body = resp.read(MAX_SMALL_BYTES + 1)
    if len(body) > MAX_SMALL_BYTES:
        raise DistributionError(f"GET {_where(url)}: larger than {MAX_SMALL_BYTES:,} bytes")
    return body


def _download(url: str, dest: Path, max_bytes: int) -> str:
    """Stream ``url`` to ``dest``; the sha256 of what was written."""
    h, n = hashlib.sha256(), 0
    with _open(urllib.request.Request(url, headers=_auth())) as resp, open(dest, "wb") as f:
        while chunk := resp.read(1 << 20):
            n += len(chunk)
            if n > max_bytes:
                raise DistributionError(f"GET {_where(url)}: larger than {max_bytes:,} bytes")
            h.update(chunk)
            f.write(chunk)
    return h.hexdigest()


def _put(url: str, path: Path) -> None:
    size = path.stat().st_size
    with open(path, "rb") as f:
        req = urllib.request.Request(url, data=f, method="PUT", headers={
            **_auth(), "Content-Length": str(size), "Content-Type": "application/octet-stream"})
        with _open(req) as resp:
            resp.read()


# ----------------------------------------------------------------------------------------------------- archive
def _pack_files(pack_dir: Path, manifest: dict[str, Any]) -> list[str]:
    return ["manifest.json", *sorted(manifest.get("files") or {})]


def make_archive(pack_dir: Path, out_dir: Path) -> tuple[Path, str]:
    """A deterministic tar.gz of the pack (the manifest and the files it lists, under ``<name>/``) and its sha256."""
    pack_dir = Path(pack_dir)
    m = read_manifest(pack_dir)
    name = m["name"]
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / archive_name(name)
    with open(out, "wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as gz, \
            tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for rel in _pack_files(pack_dir, m):
            data = (pack_dir / rel).read_bytes()
            info = tarfile.TarInfo(f"{name}/{rel}")
            info.size, info.mode, info.mtime = len(data), 0o644, 0
            info.uid = info.gid = 0
            info.uname = info.gname = ""
            tar.addfile(info, io.BytesIO(data))
    h = hashlib.sha256()
    with open(out, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return out, h.hexdigest()


def _safe_extract(archive: Path, dest: Path, name: str) -> None:
    """Extract a flat pack ``<name>/<file>``: no absolute path, ``..``, sub-folder, link or device."""
    dest.mkdir(parents=True)
    with tarfile.open(archive, "r:gz") as tar:
        for member in tar:
            parts = PurePosixPath(member.name).parts
            if member.name.startswith("/") or ".." in parts or not parts or parts[0] != name:
                raise DistributionError(f"unsafe path in the archive: {member.name!r}")
            if len(parts) == 1 and member.isdir():
                continue
            if not member.isfile():
                raise DistributionError(f"unsupported member in the archive (a link, a device or a folder): "
                                        f"{member.name!r}")
            if len(parts) != 2 or parts[1] in ("", "."):
                raise DistributionError(f"unsafe path in the archive: {member.name!r}")
            target = dest / parts[1]
            if target.exists():
                raise DistributionError(f"duplicate member in the archive: {member.name!r}")
            src = tar.extractfile(member)
            assert src is not None
            with src, open(target, "wb") as f:
                shutil.copyfileobj(src, f)


# ---------------------------------------------------------------------------------------------------- channels
# A channel ("latest", "stable") names the pack to use now. The registry keeps one small index, the only file that
# ever changes: <base>/channels/index.json. Packs stay immutable; publishing to a channel writes the index last,
# and promoting a pack to another channel (a person's decision) rewrites only the index.
INDEX_NAME = "channels"
INDEX_FILE = "index.json"
HISTORY_KEPT = 200


def _check_channel(channel: str) -> None:
    import re

    if not re.fullmatch(r"[a-z][a-z0-9-]{0,31}", channel or ""):
        raise DistributionError(f"channel {channel!r}: lowercase letters, digits and '-' (e.g. latest, stable)")


def index_url(base: str | None = None) -> str:
    return file_url(base or default_base(), INDEX_NAME, INDEX_FILE)


def read_index(base: str | None = None) -> dict[str, Any]:
    """The registry's channel index (empty when there is none yet)."""
    body = _get_small(index_url(base))
    if body is None:
        return {"format": 1, "packs": [], "channels": {}, "history": []}
    try:
        idx = json.loads(body)
    except json.JSONDecodeError as e:
        raise DistributionError(f"{_where(index_url(base))}: not valid JSON ({e})") from None
    if not isinstance(idx, dict) or not isinstance(idx.get("packs"), list) or not isinstance(idx.get("channels"), dict):
        raise DistributionError(f"{_where(index_url(base))}: not a channel index")
    idx.setdefault("history", [])
    return idx


def _write_index(base: str, idx: dict[str, Any]) -> None:
    import datetime as dt

    idx["updated_at"] = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
    for e in idx["packs"]:
        e["channels"] = sorted(c for c, n in idx["channels"].items() if n == e["name"])
    idx["history"] = idx["history"][-HISTORY_KEPT:]
    with tempfile.TemporaryDirectory() as tmp:
        f = Path(tmp) / INDEX_FILE
        f.write_text(json.dumps(idx, ensure_ascii=False, indent=1), encoding="utf-8")
        _put(index_url(base), f)


def _set_channel(idx: dict[str, Any], channel: str, name: str, by: str) -> str | None:
    import datetime as dt

    previous = idx["channels"].get(channel)
    idx["channels"][channel] = name
    idx["history"].append({"at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"), "channel": channel,
                           "name": name, "previous": previous, "by": by})
    return previous


def _index_entry(pack_dir: Path, m: dict[str, Any], gate: dict[str, Any] | None) -> dict[str, Any]:
    import datetime as dt

    sources = [{k: s.get(k) for k in ("name", "version", "revision", "commit", "as_of") if s.get(k)}
               for s in m.get("sources", [])]
    gate_summary = None if gate is None else {
        "passed": bool(gate.get("passed")), "on": gate.get("on"),
        "failed": [c["check"] for c in gate.get("checks", []) if not c.get("passed")]}
    return {"name": m["name"], "manifest_sha256": _pack.sha256_file(pack_dir / "manifest.json"),
            "format_version": m.get("format_version"), "published_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
            "snapshots": m.get("snapshots", {}), "sources": sources, "gate": gate_summary}


def promote(name: str | None, channel: str, *, base: str | None = None, from_channel: str | None = None,
            by: str = "promote") -> dict[str, Any]:
    """Point ``channel`` at a published pack (``name``, or the pack ``from_channel`` points to): a person's step,
    e.g. latest -> stable after review. The published manifest must still match the index."""
    base = base or default_base()
    _check_channel(channel)
    idx = read_index(base)
    if from_channel:
        _check_channel(from_channel)
        name = idx["channels"].get(from_channel)
        if not name:
            raise DistributionError(f"no pack on channel {from_channel!r}")
    if not name:
        raise DistributionError("name a pack, or --from-channel")
    entry = next((e for e in idx["packs"] if e["name"] == name), None)
    if entry is None:
        raise DistributionError(f"{name}: not in the channel index (publish it with --channel first)")
    body = _get_small(file_url(base, name, "manifest.json"))
    if body is None or hashlib.sha256(body).hexdigest() != entry["manifest_sha256"]:
        raise DistributionError(f"{name}: the published manifest no longer matches the channel index")
    previous = _set_channel(idx, channel, name, by)
    _write_index(base, idx)
    return {"channel": channel, "name": name, "previous": previous}


def pull_channel(channel: str, *, base: str | None = None, packs_dir: str | Path | None = None,
                 force: bool = False) -> Path:
    """Pull the pack ``channel`` points to (verified as :func:`pull` does) and check its manifest against the
    index."""
    base = base or default_base()
    _check_channel(channel)
    idx = read_index(base)
    name = idx["channels"].get(channel)
    if not name:
        raise DistributionError(f"no pack on channel {channel!r} at {_where(index_url(base))}")
    entry = next((e for e in idx["packs"] if e["name"] == name), None)
    if entry is None:
        raise DistributionError(f"channel {channel!r} names {name}, which the index does not list")
    path = pull(name, base=base, packs_dir=packs_dir, force=force)
    if _pack.sha256_file(path / "manifest.json") != entry["manifest_sha256"]:
        raise DistributionError(f"{name}: the installed manifest differs from the channel index")
    return path


# ----------------------------------------------------------------------------------------------------- publish
def publish(pack_dir: str | Path, *, base: str | None = None, channel: str | None = None,
            gate: dict[str, Any] | None = None) -> list[str]:
    """Upload a verified pack; the URLs of the archive, its sha256 and the manifest (and the channel index when
    ``channel`` is given: written last). Packs are immutable. ``gate``: a `pack gate` report; a failed one is
    refused for a channel."""
    pack_dir = Path(pack_dir)
    base = base or default_base()
    m = read_manifest(pack_dir)
    name = m["name"]
    if name == INDEX_NAME:
        raise DistributionError(f"a pack cannot be called {INDEX_NAME!r} (the registry keeps the channel index there)")
    idx = None
    if channel is not None:
        _check_channel(channel)
        if gate is not None and not gate.get("passed"):
            failed = ", ".join(c["check"] for c in gate.get("checks", []) if not c.get("passed"))
            raise DistributionError(f"{name}: the gate failed ({failed}); review it, fix the inputs, or publish "
                                    "without a channel")
        idx = read_index(base)
    _check_publishable(pack_dir, m)
    urls = [file_url(base, name, archive_name(name)), file_url(base, name, archive_name(name) + ".sha256"),
            file_url(base, name, "manifest.json")]
    if _get_small(urls[1]) is not None:
        raise DistributionError(f"{name}: already published at {_where(urls[0])}; a published pack never changes, "
                                "so build it under a new name")
    with tempfile.TemporaryDirectory() as tmp:
        archive, digest = make_archive(pack_dir, Path(tmp))
        sha = Path(tmp) / (archive.name + ".sha256")
        sha.write_text(f"{digest}  {archive.name}\n", encoding="utf-8")
        # The manifest first: it is small, so a rejected token fails here with its HTTP status instead of in the
        # middle of the archive. The sha256 last: its presence marks a complete publish (checked above).
        _put(urls[2], pack_dir / "manifest.json")
        _put(urls[0], archive)
        _put(urls[1], sha)
    if idx is not None and channel is not None:
        idx["packs"] = [e for e in idx["packs"] if e["name"] != name] + [_index_entry(pack_dir, m, gate)]
        _set_channel(idx, channel, name, "publish")
        _write_index(base, idx)
        urls.append(index_url(base))
    return urls


def _check_publishable(pack_dir: Path, m: dict[str, Any]) -> None:
    """Refuse a pack that must stay with its builder: one with evidence sentences or an adopter's own metadata, one
    built with blocking drift, or one whose files differ from its manifest."""
    name = m["name"]
    if m.get("evidence_included"):
        raise DistributionError(f"{name}: built with --evidence (sentences quoted from document text); such a pack "
                                "is never published (NOTICE.md)")
    if m.get("format_version") == FORMAT_VERSION_METADATA:
        raise DistributionError(f"{name}: holds an adopter's own validity metadata (pack build --metadata); such a "
                                "pack stays with that adopter and is never published")
    if blocking := (m.get("drift") or {}).get("blocking"):
        more = f" (and {len(blocking) - 3} more)" if len(blocking) > 3 else ""
        raise DistributionError(f"{name}: built with blocking drift (inputs that changed in ways a person must review "
                                f"first; `pack gate` lists them): " + "; ".join(blocking[:3]) + more)
    if problems := verify(pack_dir):
        raise DistributionError(f"{name}: " + "; ".join(problems))


def write_release(pack_dir: str | Path, out_dir: str | Path) -> list[Path]:
    """Write the three files `publish` uploads (the archive, its sha256, the manifest) to ``out_dir/<name>/``
    instead, for a static host (a GitHub release, an object store) or an offline copy: ``pull <name> --url <its
    address>`` installs the pack from there (``file://`` for a folder). Refuses what `publish` refuses; a release
    folder that exists is never overwritten."""
    pack_dir = Path(pack_dir)
    m = read_manifest(pack_dir)
    name = m["name"]
    if name == INDEX_NAME:
        raise DistributionError(f"a pack cannot be called {INDEX_NAME!r} (the registry keeps the channel index there)")
    _check_publishable(pack_dir, m)
    out_dir = Path(out_dir)
    dest = out_dir / name
    if dest.exists():
        raise DistributionError(f"{dest} exists: a released pack never changes, so build under a new name")
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=".release-", dir=out_dir))
    try:
        archive, digest = make_archive(pack_dir, tmp)
        (tmp / (archive.name + ".sha256")).write_text(f"{digest}  {archive.name}\n", encoding="utf-8")
        shutil.copyfile(pack_dir / "manifest.json", tmp / "manifest.json")
        tmp.rename(dest)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return [dest / archive_name(name), dest / (archive_name(name) + ".sha256"), dest / "manifest.json"]


# -------------------------------------------------------------------------------------------------------- pull
def pull(name: str, *, base: str | None = None, packs_dir: str | Path | None = None, force: bool = False,
         max_bytes: int = MAX_ARCHIVE_BYTES) -> Path:
    """Download pack ``name``, verify the archive's sha256 and every file's checksum, install it atomically.
    An installed copy that matches is kept as is (nothing downloaded); a different one needs ``force``."""
    base = base or default_base()
    root = Path(packs_dir) if packs_dir else _default_packs_dir()
    manifest_bytes = _get_small(file_url(base, name, "manifest.json"))
    if manifest_bytes is None:
        raise DistributionError(f"{name}: not found at {_where(file_url(base, name, ''))}")
    try:
        manifest = json.loads(manifest_bytes)
    except json.JSONDecodeError as e:
        raise DistributionError(f"{name}: the published manifest is not valid JSON ({e})") from None
    if manifest.get("name") != name:
        raise DistributionError(f"{name}: the published manifest names {manifest.get('name')!r}")
    if problem := format_problem(manifest):
        raise DistributionError(f"{name}: {problem}")
    final = root / name
    if final.exists() and not force:
        same = (final / "manifest.json").is_file() and (final / "manifest.json").read_bytes() == manifest_bytes
        if same and not verify(final):
            return final
        raise DistributionError(f"{final} exists and differs from the published pack: pass --force to replace it")
    sha_text = _get_small(file_url(base, name, archive_name(name) + ".sha256"))
    if sha_text is None:
        raise DistributionError(f"{name}: no {archive_name(name)}.sha256 at the registry")
    expected = sha_text.decode("utf-8", "replace").split()[0].lower() if sha_text.split() else ""
    if len(expected) != 64 or any(c not in "0123456789abcdef" for c in expected):
        raise DistributionError(f"{name}: the published sha256 is not a sha256")
    root.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix=f".pull-{uuid.uuid4().hex[:8]}-", dir=root))
    try:
        archive = tmp / "pack.tar.gz"
        got = _download(file_url(base, name, archive_name(name)), archive, max_bytes)
        if got != expected:
            raise DistributionError(f"{name}: the archive's sha256 is {got}, the registry says {expected}")
        staged = tmp / "pack"
        _safe_extract(archive, staged, name)
        if not (staged / "manifest.json").is_file() or (staged / "manifest.json").read_bytes() != manifest_bytes:
            raise DistributionError(f"{name}: the archive's manifest differs from the published manifest")
        expected_files = set(_pack_files(staged, manifest))
        found = {p.name for p in staged.iterdir()}
        if found != expected_files:
            raise DistributionError(f"{name}: the archive holds {sorted(found ^ expected_files)} unlike the manifest")
        if problems := verify(staged):
            raise DistributionError(f"{name}: " + "; ".join(problems))
        if final.exists():
            old = root / f".old-{uuid.uuid4().hex[:8]}-{name}"
            final.rename(old)
            staged.rename(final)
            shutil.rmtree(old, ignore_errors=True)
        else:
            staged.rename(final)
        return final
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _default_packs_dir() -> Path:
    return _pack.packs_dir()
