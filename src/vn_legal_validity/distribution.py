"""Publish and pull data packs (docs/release.md): a pack travels as a deterministic tar.gz, the archive's sha256
and the pack's manifest, on a GitLab generic package registry or any server with the same layout (`pack archive`
writes it to a folder: for a static host such as a GitHub release, or for an offline copy):

    <base>/<pack name>/<pack name>.tar.gz
    <base>/<pack name>/<pack name>.tar.gz.sha256
    <base>/<pack name>/manifest.json

Standard library only. A token comes from the environment (``VN_LEGAL_VALIDITY_PACK_TOKEN`` or ``VN_LEGAL_VALIDITY_GITLAB_TOKEN``, else GitLab CI's
``CI_JOB_TOKEN``), goes only into a request header to the registry's own origin, and is never printed, logged,
stored or sent along a redirect to another origin (scheme, host and port) or to plain http (D15).
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import re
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


_DEFAULT_PORTS = {"http": 80, "https": 443}


def _origin(url: str) -> tuple[str, str, int | None] | None:
    """(scheme, host, port) of a URL, the port filled in for http and https (None when the port is not a number)."""
    u = urlsplit(url)
    try:
        port = u.port
    except ValueError:
        return None
    scheme = u.scheme.lower()
    return scheme, (u.hostname or "").lower(), port if port is not None else _DEFAULT_PORTS.get(scheme)


def keeps_credentials(old_url: str, new_url: str) -> bool:
    """Whether a redirect from ``old_url`` to ``new_url`` may carry the request's credentials: the same origin
    (scheme, host and port) and https. Plain http never carries a token, not even on the same host: it would travel
    in clear text on the path (RP-9, D15)."""
    old, new = _origin(old_url), _origin(new_url)
    return old is not None and old == new and new[0] == "https"


class _SameOriginAuth(urllib.request.HTTPRedirectHandler):
    """Follow redirects (registries hand downloads to object storage), dropping credentials on any redirect that
    leaves the origin or goes to plain http (:func:`keeps_credentials`)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and not keeps_credentials(req.full_url, new.full_url):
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


def _safe_extract(archive: Path, dest: Path, name: str, *, max_bytes: int = MAX_ARCHIVE_BYTES,
                  expected: frozenset[str] | None = None) -> None:
    """Extract a flat pack ``<name>/<file>``: no absolute path, ``..``, sub-folder, link or device; with
    ``expected`` (the files the published manifest names), nothing else; and never more than ``max_bytes`` in all:
    each member's size is counted before it is written, so a small archive that unpacks to much more is refused
    before it fills the disk (RP-13, D15)."""
    dest.mkdir(parents=True)
    total = 0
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
            if expected is not None and parts[1] not in expected:
                raise DistributionError(f"the archive holds a file the published manifest does not name: "
                                        f"{member.name!r}")
            target = dest / parts[1]
            if target.exists():
                raise DistributionError(f"duplicate member in the archive: {member.name!r}")
            total += max(member.size, 0)
            if total > max_bytes:
                raise DistributionError(f"the archive unpacks to more than {max_bytes:,} bytes")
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
    built with blocking drift, one whose files differ from its manifest, and the text guard: a pack may carry only
    its own files (FILES, and the two article-level files together or neither), the columns of its contract, no
    text in the columns kept empty (events.evidence, articles.heading) whatever the manifest's flag says, no
    metadata text in a parquet footer or schema, a manifest whose stats.articles holds codes and numbers only, and
    article-level files holding only ids, numbers, codes and dates (article_events.publish_problems)."""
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
    listed = list(m.get("files") or {})
    if problems := listing_problems(listed):
        raise DistributionError(f"{name}: " + "; ".join(problems) + " (a pack travels with its own files only; such "
                                "a pack is never published)")
    problems = []
    article_files = [f for f in _pack.OPTIONAL_FILES if f in listed]
    if article_files:
        from vn_legal_validity.article_events import publish_problems

        problems += publish_problems(pack_dir, article_files)
    if _pack.LINKS_FILE in listed:          # the document links (D9): pack document ids and a relationship's name only
        problems += _pack.link_problems(pack_dir)
    problems += base_file_problems(pack_dir)
    problems += [p for f in listed for p in parquet_metadata_problems(pack_dir / f, f)]
    problems += article_stats_problems(m)
    if problems:
        more = f" (and {len(problems) - 5} more)" if len(problems) > 5 else ""
        raise DistributionError(f"{name}: a published pack holds the documents' metadata and, in its article-level "
                                "files, only ids, numbers, codes and dates: never text from the documents' bodies "
                                "(NOTICE.md); such a pack is never published: " + "; ".join(problems[:5]) + more)


# ------------------------------------------------------------------------------------------ the text guard
# The columns of the base files (pack.build_pack writes exactly these; an adopter's metadata columns are refused
# above, with their format). A column outside them could carry anything, so it never travels.
BASE_COLUMNS: dict[str, tuple[str, ...]] = {
    "documents.parquet": _pack.DOC_COLUMNS,
    "events.parquet": _pack.EVENT_COLUMNS,
    "articles.parquet": ("article_id", "doc_id", "article_no", "segment", "heading", "position"),
}
# Columns that would hold text quoted from the documents' bodies and that a published pack keeps empty: ViLeOn's
# evidence sentences (only with --evidence, refused above) and article headings (always null since 0.3).
EMPTY_COLUMNS = (("events.parquet", "evidence"), ("articles.parquet", "heading"))
FOOTER_KEYS = frozenset({"ARROW:schema"})     # what polars and pyarrow write; nothing else travels in a footer
_STATS_KEY = re.compile(r"[a-z][a-z0-9_]{0,39}")
_STATS_CODE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,39}")     # a code, a method, a shard name (article_events.FORMS)
_DOC_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,63}")        # a pack doc id ("vbpl:" and a UUID included)
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")         # an exception's class
MAX_SCHEMA_ENTRIES = 100_000      # vector entries the schema reader walks in all (a pack's schema has a few dozen)


def listing_problems(listed: list[str]) -> list[str]:
    """Why a manifest's file list is not a pack's (empty when it is): every base file, both article-level files or
    neither, the document links or not, and nothing else (a texts shard or a note listed by hand would travel whole)."""
    problems = []
    if other := sorted(set(listed) - set(_pack.FILES) - set(_pack.OPTIONAL_FILES) - {_pack.LINKS_FILE}):
        problems.append(f"the manifest lists file(s) that are not pack files: {', '.join(other)}")
    if missing := [f for f in _pack.FILES if f not in listed]:
        problems.append(f"the manifest does not list {', '.join(missing)}")
    articles = [f for f in _pack.OPTIONAL_FILES if f in listed]
    if len(articles) == 1:
        problems.append(f"the manifest lists {articles[0]} without the other article-level file: the two come "
                        "together (no fused profile loads one alone)")
    return problems


def base_file_problems(pack_dir: Path) -> list[str]:
    """Columns outside the base files' contract, and text in the columns a published pack keeps empty. Messages name
    files, columns and counts, never a value."""
    import polars as pl

    problems = []
    for f, allowed in BASE_COLUMNS.items():
        try:
            schema = pl.read_parquet_schema(pack_dir / f)
        except (pl.exceptions.PolarsError, OSError) as e:
            problems.append(f"{f}: cannot be read ({type(e).__name__})")
            continue
        if outside := [c for c in schema if c not in allowed]:
            problems.append(f"{f}: column(s) outside the pack's contract: {', '.join(outside)}")
        for file, column in EMPTY_COLUMNS:
            if file == f and column in schema:
                col = pl.read_parquet(pack_dir / f, columns=[column])[column]
                if filled := col.len() - col.null_count():
                    problems.append(f"{f}: {filled:,} value(s) in {column}, which a published pack keeps empty (text "
                                    "quoted from the documents)")
    return problems


def article_stats_problems(m: dict[str, Any]) -> list[str]:
    """The manifest's ``stats.articles`` (it travels with the pack): every key a code, every string a code, a method,
    a shard name or "<doc id>: <exception class>" (what the builder writes), every other value a number, a flag or
    empty. Messages name the path, never the value."""
    problems: list[str] = []

    def walk(x: Any, path: str) -> None:
        if len(problems) >= 20:
            return
        if isinstance(x, dict):
            for k, v in x.items():
                if not (isinstance(k, str) and _STATS_KEY.fullmatch(k)):
                    problems.append(f"manifest stats.articles: a key of {path} is not a code")
                    continue
                walk(v, f"{path}.{k}")
        elif isinstance(x, list):
            for v in x:
                walk(v, path)
        elif isinstance(x, str):
            head, sep, tail = x.partition(": ")
            if not (_STATS_CODE.fullmatch(x) or sep and _DOC_ID.fullmatch(head) and _IDENTIFIER.fullmatch(tail)):
                problems.append(f"manifest stats.articles: {path} holds a string that is not a code")
        elif not (x is None or isinstance(x, bool | int | float)):
            problems.append(f"manifest stats.articles: {path} holds a {type(x).__name__}")

    walk((m.get("stats") or {}).get("articles") or {}, "stats.articles")
    return problems


def parquet_metadata_problems(path: Path, name: str) -> list[str]:
    """Text a parquet file carries beside its values: footer key-value metadata other than the Arrow schema, and
    metadata in that schema (on the schema or any field). polars and pyarrow write neither for a pack's columns."""
    import polars as pl

    if not name.endswith(".parquet"):
        return []
    try:
        footer = pl.read_parquet_metadata(path)
    except (pl.exceptions.PolarsError, OSError) as e:
        return [f"{name}: its footer cannot be read ({type(e).__name__})"]
    problems = []
    if other := sorted(k for k in footer if k not in FOOTER_KEYS):
        problems.append(f"{name}: {len(other):,} footer metadata key(s) besides the Arrow schema")
    if "ARROW:schema" in footer:
        try:
            found = arrow_schema_metadata(footer["ARROW:schema"])
        except ValueError as e:
            problems.append(f"{name}: its Arrow schema cannot be read to check it ({e})")
        else:
            if found:
                where = sorted({w for w, _ in found})
                problems.append(f"{name}: metadata in its Arrow schema ({len(found):,} key(s), on "
                                f"{', '.join(where[:5])}{' …' if len(where) > 5 else ''})")
    return problems


def arrow_schema_metadata(encoded: str) -> list[tuple[str, str]]:
    """``(where, key)`` of every custom metadata entry of an Arrow IPC schema message as parquet stores it (base64,
    the ``ARROW:schema`` footer key): on the message, on the schema, on any field (children too). A minimal reader
    of the flatbuffer (Message.fbs, Schema.fbs), standard library only; ValueError when it is not one."""
    import base64
    import binascii
    import struct

    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("not base64") from None
    if raw[:4] == b"\xff\xff\xff\xff":                  # the continuation marker, then the length
        start = 8
        length = struct.unpack_from("<i", raw, 4)[0] if len(raw) >= 8 else -1
    else:                                               # the format before the marker: the length first
        start = 4
        length = struct.unpack_from("<i", raw, 0)[0] if len(raw) >= 4 else -1
    if length <= 0 or start + length > len(raw):
        raise ValueError("bad message length")
    buf = raw[start:start + length]

    def u(fmt: str, at: int) -> int:
        size = struct.calcsize(fmt)
        if at < 0 or at + size > len(buf):
            raise ValueError("offset out of range")
        return int(struct.unpack_from(fmt, buf, at)[0])

    def field(table: int, n: int) -> int | None:
        vt = table - u("<i", table)
        vsize = u("<H", vt)
        if vsize < 4 or 4 + 2 * n + 2 > vsize:
            return None
        off = u("<H", vt + 4 + 2 * n)
        return table + off if off else None

    def ref(at: int) -> int:
        return at + u("<I", at)

    def string(at: int) -> str:
        s = ref(at)
        n = u("<I", s)
        if s + 4 + n > len(buf):
            raise ValueError("string out of range")
        try:
            return buf[s + 4:s + 4 + n].decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError("a string is not UTF-8") from None

    # Flatbuffer vectors may point at one table twice: each table is read once and the whole walk is bounded, so a
    # crafted footer whose fields share their children costs linear work, not 2^depth (RP-14, D15).
    budget = [MAX_SCHEMA_ENTRIES]

    def tables(at: int) -> list[int]:
        v = ref(at)
        n = u("<I", v)
        if n > 100_000:
            raise ValueError("too many entries")
        budget[0] -= n
        if budget[0] < 0:
            raise ValueError("too many entries")
        return [ref(v + 4 + 4 * i) for i in range(n)]

    out: list[tuple[str, str]] = []
    seen: set[int] = set()            # tables (fields, key-value entries) already read
    strings: dict[int, str] = {}      # strings already decoded, by offset

    def text(at: int) -> str:
        if at not in strings:
            strings[at] = string(at)
        return strings[at]

    def kvs(table: int, n: int, where: str) -> None:
        at = field(table, n)
        for kv in tables(at) if at is not None else []:
            if kv in seen:
                continue
            seen.add(kv)
            key = field(kv, 0)
            out.append((where, text(key) if key is not None else ""))

    def fields(table: int, n: int, depth: int) -> None:
        at = field(table, n)
        if at is None:
            return
        if depth > 32:
            raise ValueError("fields nested too deep")
        for f in tables(at):
            if f in seen:
                continue
            seen.add(f)
            name_at = field(f, 0)
            kvs(f, 6, f"field {text(name_at) if name_at is not None else '?'}")
            fields(f, 5, depth + 1)

    message = ref(0)
    kvs(message, 4, "the message")
    header_type, header = field(message, 1), field(message, 2)
    if header_type is None or header is None or u("<B", header_type) != 1:
        raise ValueError("not a schema message")
    schema = ref(header)
    kvs(schema, 2, "the schema")
    fields(schema, 1, 0)
    return out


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
    if not isinstance(manifest, dict) or manifest.get("name") != name:
        shown = manifest.get("name") if isinstance(manifest, dict) else None
        raise DistributionError(f"{name}: the published manifest names {shown!r}")
    if problem := format_problem(manifest):
        raise DistributionError(f"{name}: {problem}")
    files = manifest.get("files")
    if not isinstance(files, dict) or not all(isinstance(f, str) and isinstance(d, str) for f, d in files.items()):
        raise DistributionError(f"{name}: the published manifest does not list its files with their checksums")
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
        _safe_extract(archive, staged, name, max_bytes=max_bytes,
                      expected=frozenset(_pack_files(staged, manifest)))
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
