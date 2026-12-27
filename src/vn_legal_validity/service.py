"""Service operations for the REST service and the MCP server over HTTP (extras ``server`` / ``mcp``; the core never
imports this module): bearer-token auth, Prometheus metrics, JSON request logs with request ids, a request-body cap,
and the index holder that reloads a pack without downtime.

Configuration (environment):

- ``VN_LEGAL_VALIDITY_API_TOKENS``: comma-separated bearer tokens; ``VN_LEGAL_VALIDITY_API_TOKENS_FILE``: a file with one
  token per line (``#`` comments; a Kubernetes Secret mounted as a file). Neither set: no authentication, and one
  warning at startup (run the service behind a gateway that authenticates).
- ``VN_LEGAL_VALIDITY_ADMIN_TOKEN``: turns on ``POST /admin/reload`` (REST), with this token only.

``/livez``, ``/readyz``, ``/healthz`` and ``/metrics`` never need a token. Logs carry the route template (``/v1/state``),
never the URL with its query, and never a question, an answer, a reference or a token: one JSON line per request with
route, status, latency, request id and counts.
"""

from __future__ import annotations

import bisect
import datetime as dt
import gc
import hashlib
import hmac
import json
import logging
import logging.config
import os
import re
import signal
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path
from typing import Any

# _allocator comes before anything that imports polars (freshness, the index): it sets polars' allocator options
from vn_legal_validity import __version__, _allocator, footprint, freshness, sysinfo

API_TOKENS_ENV = "VN_LEGAL_VALIDITY_API_TOKENS"
API_TOKENS_FILE_ENV = "VN_LEGAL_VALIDITY_API_TOKENS_FILE"
ADMIN_TOKEN_ENV = "VN_LEGAL_VALIDITY_ADMIN_TOKEN"
MIN_TOKEN_CHARS = 16
OPEN_PATHS = frozenset({"/livez", "/readyz", "/healthz", "/metrics"})
ADMIN_PREFIX = "/admin/"
MAX_BODY_BYTES = 4 * 1024 * 1024    # the largest valid request (200,000 characters of answer, or 1,000 hits) fits
BUCKETS = (0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0)
VN = dt.timezone(dt.timedelta(hours=7))
ACCESS_LOGGER = "vn_legal_validity.access"

log = logging.getLogger("vn_legal_validity.service")
access_log = logging.getLogger(ACCESS_LOGGER)


class ConfigError(Exception):
    """The service's configuration is wrong; it must not start."""


# ---------------------------------------------------------------------------------------------------------- auth
def load_tokens(env: Mapping[str, str] | None = None) -> frozenset[str]:
    """API tokens from ``$VN_LEGAL_VALIDITY_API_TOKENS`` and the file ``$VN_LEGAL_VALIDITY_API_TOKENS_FILE``."""
    env = os.environ if env is None else env
    tokens = {t.strip() for t in env.get(API_TOKENS_ENV, "").split(",") if t.strip()}
    path = env.get(API_TOKENS_FILE_ENV, "").strip()
    if path:
        try:
            text = Path(path).read_text(encoding="utf-8")
        except OSError as e:
            raise ConfigError(f"{API_TOKENS_FILE_ENV}={path}: {e.strerror or e}") from None
        for line in text.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                tokens.update(t.strip() for t in line.split(",") if t.strip())
    short = sum(len(t) < MIN_TOKEN_CHARS for t in tokens)
    if short:
        raise ConfigError(f"{short} API token(s) shorter than {MIN_TOKEN_CHARS} characters: use long random tokens")
    return frozenset(tokens)


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


class Auth:
    """Bearer-token checks. Tokens are kept as SHA-256 digests and compared in constant time."""

    def __init__(self, tokens: Iterable[str] = (), *, admin_token: str | None = None) -> None:
        self._tokens = tuple(_digest(t) for t in tokens)
        self._admin = _digest(admin_token) if admin_token else None

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Auth:
        env = os.environ if env is None else env
        admin = env.get(ADMIN_TOKEN_ENV, "").strip() or None
        if admin is not None and len(admin) < MIN_TOKEN_CHARS:
            raise ConfigError(f"{ADMIN_TOKEN_ENV} is shorter than {MIN_TOKEN_CHARS} characters")
        return cls(load_tokens(env), admin_token=admin)

    @property
    def enabled(self) -> bool:
        return bool(self._tokens)

    @property
    def admin_enabled(self) -> bool:
        return self._admin is not None

    @staticmethod
    def bearer(header: str | None) -> str | None:
        if not header:
            return None
        scheme, _, token = header.strip().partition(" ")
        token = token.strip()
        return token if scheme.lower() == "bearer" and token else None

    def allows(self, header: str | None) -> bool:
        """True when the header carries one of the API tokens, or when no token is configured."""
        if not self._tokens:
            return True
        token = self.bearer(header)
        if token is None:
            return False
        d = _digest(token)
        ok = False
        for t in self._tokens:      # every comparison runs: the time does not depend on which token matched
            ok |= hmac.compare_digest(d, t)
        return ok

    def allows_admin(self, header: str | None) -> bool:
        token = self.bearer(header)
        return self._admin is not None and token is not None and hmac.compare_digest(_digest(token), self._admin)


# ------------------------------------------------------------------------------------------------------- metrics
def _esc(value: Any) -> str:
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _labels(**labels: Any) -> str:
    return "{" + ",".join(f'{k}="{_esc(v)}"' for k, v in labels.items()) + "}"


def _num(x: float) -> str:
    return str(int(x)) if float(x).is_integer() else repr(float(x))


def _rss_bytes() -> int | None:
    try:                                                    # Linux: the current resident set
        pages = int(Path("/proc/self/statm").read_text().split()[1])
        return pages * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError):
        pass
    try:                                                    # elsewhere: the peak (bytes on macOS, KiB on Linux)
        import resource
        import sys

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return int(peak if sys.platform == "darwin" else peak * 1024)
    except (ImportError, OSError, ValueError):
        return None


def _day_start(day: str) -> float | None:
    try:
        y, m, d = (int(p) for p in str(day)[:10].split("-"))
        return dt.datetime(y, m, d, tzinfo=VN).timestamp()
    except (TypeError, ValueError):
        return None


class Metrics:
    """Prometheus metrics in the text exposition format (no dependency). Thread-safe."""

    def __init__(self, service: str = "rest") -> None:
        self.service = service
        self._lock = threading.Lock()
        self._requests: dict[tuple[str, str, str], int] = {}
        self._buckets: dict[str, list[int]] = {}
        self._sum: dict[str, float] = {}
        self._flags: dict[str, int] = {}
        self._resolutions: dict[tuple[str, str], int] = {}
        self._queries: dict[str, int] = {}
        self._query_rows = 0
        self._auth_failures = 0
        self._fresh_section: tuple[Any, dict[str, Any]] | None = None     # (pack identity, freshness section)
        self._fresh_estimate: tuple[Any, dict[str, Any]] | None = None    # ((pack identity, day), estimate)

    def observe_request(self, route: str, method: str, status: int, seconds: float) -> None:
        with self._lock:
            key = (route, method, str(status))
            self._requests[key] = self._requests.get(key, 0) + 1
            counts = self._buckets.setdefault(route, [0] * (len(BUCKETS) + 1))
            counts[bisect.bisect_left(BUCKETS, seconds)] += 1        # le: an observation equal to a bound counts in it
            self._sum[route] = self._sum.get(route, 0.0) + seconds

    def count_flags(self, flags: Iterable[str]) -> None:
        with self._lock:
            for f in flags:
                self._flags[f] = self._flags.get(f, 0) + 1

    def count_resolutions(self, route: str, resolutions: Iterable[Any]) -> None:
        """References resolved on ``route`` (a REST route template or an MCP tool name), by outcome (resolutions.py)."""
        from vn_legal_validity.resolutions import OUTCOMES, outcome

        with self._lock:
            for o in OUTCOMES:                       # every outcome of a route seen, zeros included, for ratios
                self._resolutions.setdefault((route, o), 0)
            for r in resolutions:
                self._resolutions[(route, outcome(r))] += 1

    def count_query(self, outcome: str, rows: int) -> None:
        """One query_kg call: ``outcome`` is "ok" or the rule that refused it; ``rows`` the rows it showed."""
        with self._lock:
            self._queries[outcome] = self._queries.get(outcome, 0) + 1
            self._query_rows += rows

    def count_auth_failure(self) -> None:
        with self._lock:
            self._auth_failures += 1

    def unseen_endings(self, holder: IndexHolder) -> dict[str, Any] | None:
        """freshness.estimate for the pack being served, today: the section once per loaded pack, the estimate once
        a day. None for an index without a pack (tests, fakes) or when the pack's tables cannot be read."""
        index = holder.current
        manifest, pack_dir = getattr(index, "manifest", None), getattr(index, "pack_dir", None)
        if not isinstance(manifest, dict) or pack_dir is None:
            return None
        key = (id(index), holder.loaded_at)
        from vn_legal_validity.dates import today

        day = today()
        with self._lock:
            section, est = self._fresh_section, self._fresh_estimate
        if est is not None and est[0] == (key, day):
            return est[1]
        try:
            fresh = section[1] if section is not None and section[0] == key else freshness.from_pack(pack_dir, manifest)
            value = freshness.estimate(fresh, day)
        except Exception:  # a metric never breaks a scrape
            log.warning("could not estimate unseen endings for the pack", exc_info=True)
            return None
        with self._lock:
            self._fresh_section = (key, fresh)
            self._fresh_estimate = ((key, day), value)
        return value

    def render(self, holder: IndexHolder | None, *, now: float | None = None) -> str:
        with self._lock:
            requests = dict(self._requests)
            buckets = {r: list(c) for r, c in self._buckets.items()}
            sums = dict(self._sum)
            flags = dict(self._flags)
            resolutions = dict(self._resolutions)
            auth_failures = self._auth_failures
            queries, query_rows = dict(self._queries), self._query_rows
        out: list[str] = []

        def metric(name: str, kind: str, help_: str, samples: Iterable[str]) -> None:
            out.extend([f"# HELP {name} {help_}", f"# TYPE {name} {kind}", *samples])

        metric("vn_legal_validity_build_info", "gauge", "Package version of the running service.",
               [f"vn_legal_validity_build_info{_labels(version=__version__, service=self.service)} 1"])
        metric("vn_legal_validity_requests_total", "counter", "HTTP requests by route template, method and status.",
               [f"vn_legal_validity_requests_total{_labels(route=r, method=m, status=s)} {n}"
                for (r, m, s), n in sorted(requests.items())])
        hist = []
        for route in sorted(buckets):
            running = 0
            for bound, n in zip((*BUCKETS, float("inf")), buckets[route], strict=True):
                running += n
                le = "+Inf" if bound == float("inf") else _num(bound)
                hist.append(f"vn_legal_validity_request_duration_seconds_bucket{_labels(route=route, le=le)} {running}")
            hist.append(f"vn_legal_validity_request_duration_seconds_sum{_labels(route=route)} {_num(sums[route])}")
            hist.append(f"vn_legal_validity_request_duration_seconds_count{_labels(route=route)} {running}")
        metric("vn_legal_validity_request_duration_seconds", "histogram", "HTTP request latency by route template.", hist)
        metric("vn_legal_validity_citations_total", "counter", "Citations checked, by flag (stale ones: ended, not_issued, "
               "suspended, article_repealed; cautions: article_amended, article_unverified).",
               [f"vn_legal_validity_citations_total{_labels(flag=f)} {n}" for f, n in sorted(flags.items())])
        metric("vn_legal_validity_resolutions_total", "counter", "References resolved, by route (REST route or MCP tool) "
               "and outcome: resolved, ambiguous, not_found, no_reference. A falling resolved share usually means the "
               "corpus or crawler changed how it writes references.",
               [f"vn_legal_validity_resolutions_total{_labels(route=r, outcome=o)} {n}"
                for (r, o), n in sorted(resolutions.items())])
        if queries:
            metric("vn_legal_validity_queries_total", "counter", "query_kg calls by outcome: ok, or the rule that "
                   "refused the query.",
                   [f"vn_legal_validity_queries_total{_labels(service=self.service, outcome=o)} {n}"
                    for o, n in sorted(queries.items())])
            metric("vn_legal_validity_query_rows_total", "counter", "Rows query_kg showed.",
                   [f"vn_legal_validity_query_rows_total{_labels(service=self.service)} {query_rows}"])
        metric("vn_legal_validity_auth_failures_total", "counter", "Requests refused for a missing or wrong bearer token.",
               [f"vn_legal_validity_auth_failures_total {auth_failures}"])
        if holder is not None:
            metric("vn_legal_validity_ready", "gauge", "1 when a verified pack is loaded.",
                   [f"vn_legal_validity_ready {int(holder.ready)}"])
            reloads = holder.reloads
            metric("vn_legal_validity_pack_reloads_total", "counter", "Pack reloads by result.",
                   [f"vn_legal_validity_pack_reloads_total{_labels(result=k)} {reloads[k]}" for k in ("ok", "error")])
            follow = holder.follow
            if follow is not None:
                metric("vn_legal_validity_pack_follow_checks_total", "counter", "Channel checks by result (serve "
                       "--follow-channel).", [f"vn_legal_validity_pack_follow_checks_total{_labels(channel=follow.channel, result=k)} {n}"
                                              for k, n in follow.checks.items()])
                if follow.last_check is not None:
                    metric("vn_legal_validity_pack_follow_last_check_timestamp_seconds", "gauge", "When the channel was "
                           "last checked (Unix time).",
                           [f"vn_legal_validity_pack_follow_last_check_timestamp_seconds {int(follow.last_check)}"])
            watch = holder.watch
            if watch is not None:
                metric("vn_legal_validity_pack_watch_checks_total", "counter", "Checks of the pack link (serve --watch) "
                       "by result: unchanged, reloaded, failed (the pack it points to did not load: the previous one "
                       "keeps serving), error (the link points at no pack).",
                       [f"vn_legal_validity_pack_watch_checks_total{_labels(result=k)} {n}" for k, n in watch.checks.items()])
                if watch.last_check is not None:
                    metric("vn_legal_validity_pack_watch_last_check_timestamp_seconds", "gauge", "When the pack link was "
                           "last checked (Unix time).",
                           [f"vn_legal_validity_pack_watch_last_check_timestamp_seconds {int(watch.last_check)}"])
            index = holder.current
            if index is not None:
                info = _safe_info(index)
                data_as_of = info.get("data_as_of") or ""
                metric("vn_legal_validity_pack_info", "gauge", "The pack being served.",
                       [f"vn_legal_validity_pack_info{_labels(name=info.get('name', getattr(index, 'name', '')), profile=info.get('profile', ''), data_as_of=data_as_of)} 1"])
                start = _day_start(data_as_of)
                if start is not None:
                    age = (time.time() if now is None else now) - start
                    metric("vn_legal_validity_pack_age_seconds", "gauge", "Seconds since the newest source snapshot of "
                           "the pack (data_as_of); rebuild the pack when it passes 30 days.",
                           [f"vn_legal_validity_pack_age_seconds {int(age)}"])
                if holder.loaded_at is not None:
                    metric("vn_legal_validity_pack_loaded_timestamp_seconds", "gauge", "When the pack being served was "
                           "loaded (Unix time).", [f"vn_legal_validity_pack_loaded_timestamp_seconds {int(holder.loaded_at)}"])
                est = self.unseen_endings(holder)
                if est is not None and est["scopes"]:
                    metric("vn_legal_validity_pack_estimated_unseen_endings", "gauge", "Documents that probably ended "
                           "after the pack's data dates without the pack knowing, by scope (freshness.py: the past "
                           "year's rate x days since the scope's data date, minus the endings the pack knows).",
                           [f"vn_legal_validity_pack_estimated_unseen_endings{_labels(scope=sc)} {v['unseen']}"
                            for sc, v in est["scopes"].items()])
        rss = _rss_bytes()
        if rss is not None:
            metric("vn_legal_validity_process_resident_memory_bytes", "gauge", "Resident memory of this process (peak "
                   "where the current value is not available).", [f"vn_legal_validity_process_resident_memory_bytes {rss}"])
        return "\n".join(out) + "\n"


def _safe_info(index: Any) -> dict[str, Any]:
    try:
        info = index.info()
        return info if isinstance(info, dict) else {}
    except Exception:  # metrics never fail a scrape because of the index
        return {}


# -------------------------------------------------------------------------------------------- the index holder
class IndexHolder:
    """The index being served. A request reads ``holder.current`` once and uses that index to the end, so a reload (an
    atomic attribute swap) never changes the index under a request in flight. One reload runs at a time; a failed one
    keeps the index being served. Each of ``on_reload`` is called with the index a reload swapped in (the query
    views follow it: adapters/query.py)."""

    def __init__(self, index: Any, *, loader: Callable[[str | None], Any] | None = None, pack_ref: str | None = None,
                 verified: bool = True) -> None:
        self._index = index
        self._loader = loader
        self.pack_ref = pack_ref
        self.verified = bool(verified) and index is not None
        self.loaded_at: float | None = time.time() if index is not None else None
        self.last_error: str | None = None
        self.reloads = {"ok": 0, "error": 0}
        self.follow: ChannelFollower | None = None     # set when the service follows a registry channel (E7)
        self.watch: PackWatcher | None = None          # set when the service follows a moving link (--watch)
        self.on_reload: list[Callable[[Any], None]] = []
        self._lock = threading.Lock()

    @property
    def current(self) -> Any:
        return self._index

    @property
    def ready(self) -> bool:
        return self._index is not None and self.verified

    @property
    def name(self) -> str | None:
        index = self._index
        return None if index is None else getattr(index, "name", None)

    def reload(self, pack: str | None = None) -> dict[str, Any]:
        """Load the pack again (or ``pack``), verified, and swap it in. Never raises."""
        ref = pack or self.pack_ref
        with self._lock:
            started = time.perf_counter()
            if self._loader is None:
                return self._failed("this service has no pack loader: restart it to change the pack", started)
            if problem := reload_headroom_problem(ref):
                return self._failed(problem, started)
            try:
                new = self._loader(ref)
            except Exception as e:  # any failure keeps the pack being served
                return self._failed(f"{type(e).__name__}: {e}", started)
            previous = self.name
            self._index = new
            self.pack_ref = ref
            self.verified = True
            self.loaded_at = time.time()
            self.last_error = None
            self.reloads["ok"] += 1
            seconds = round(time.perf_counter() - started, 3)
            for hook in self.on_reload:     # in reload order (under the lock); one that fails fails no reload
                try:
                    hook(new)
                except Exception:
                    log.exception("a pack reload hook failed", extra={"fields": {"event": "pack_reload_hook"}})
        release_memory()        # the old index is unreachable once requests in flight finish: hand its memory back
        log.info("pack reloaded", extra={"fields": {"event": "pack_reload", "ok": True, "pack": self.name,
                                                    "previous": previous, "seconds": seconds}})
        return {"ok": True, "pack": self.name, "previous": previous, "seconds": seconds}

    def _failed(self, error: str, started: float) -> dict[str, Any]:
        self.last_error = error
        self.reloads["error"] += 1
        seconds = round(time.perf_counter() - started, 3)
        log.warning("pack reload failed; still serving the previous pack",
                    extra={"fields": {"event": "pack_reload", "ok": False, "pack": self.name, "error": error,
                                      "seconds": seconds}})
        return {"ok": False, "error": error, "pack": self.name, "seconds": seconds}


RELOAD_GUARD_ENV = "VN_LEGAL_VALIDITY_RELOAD_GUARD"


def reload_headroom_problem(pack_ref: str | None) -> str | None:
    """Why a hot reload would not fit in the container's memory limit, or None (also when that cannot be told).

    A reload holds two packs for a moment; what it adds is measured (footprint.py) and grows with the pack's documents
    and article events. Below it the kernel kills the whole service during the reload; refusing it keeps the current
    pack serving. ``VN_LEGAL_VALIDITY_RELOAD_GUARD=0`` turns the check off."""
    if os.environ.get(RELOAD_GUARD_ENV, "1").strip().lower() in ("0", "off", "false", "no"):
        return None
    limit, rss = sysinfo.cgroup_memory_limit_mib(), _rss_bytes()
    if limit is None or rss is None:
        return None
    try:
        from vn_legal_validity.pack import find_pack

        size = footprint.pack_size(find_pack(pack_ref))
    except Exception:            # the loader reports a missing or unreadable pack itself
        return None
    if size is None:
        return None
    in_use, need = rss // 2**20, footprint.reload_extra_mib(size, tuned=_allocator.tuned())
    if in_use + need <= limit:
        return None
    return (f"not enough memory for a hot reload: the limit is {limit:,} MiB, {in_use:,} MiB are in use and loading "
            f"the pack again needs about {need:,} MiB more; change packs with a rolling update, or raise the limit to "
            f"at least {footprint.round_up(in_use + need):,} MiB (docs/requirements.md)")


def release_memory() -> None:
    """Collect the old index and give the freed heap back to the OS (glibc ``malloc_trim``; elsewhere only the
    collection). Without it, resident memory stays near three times a pack's size after a few reloads (measured:
    ~640 MiB steady, ~1.7 GiB after five reloads), which a pod's memory limit turns into an OOM kill."""
    gc.collect()
    try:
        import ctypes

        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (ImportError, OSError, AttributeError):    # not glibc (macOS, musl), or a Python without ctypes
        pass


def holder_for(index: Any, pack_ref: str | None, profile: str | None) -> IndexHolder:
    """A holder for the real index: the pack being served is verified (checksums), and reloads load ``pack_ref`` (a
    path such as /packs/current, so swapping what it points to and sending SIGHUP rolls the pack) with verification."""
    from vn_legal_validity.index import ValidityIndex
    from vn_legal_validity.pack import PackError, verify

    pack_dir = getattr(index, "pack_dir", None)
    if pack_dir is not None:
        problems = verify(Path(pack_dir))
        if problems:
            raise PackError(f"{pack_dir}: " + "; ".join(problems))
    release_memory()            # what loading the pack freed goes back to the OS before the service starts answering
    return IndexHolder(index, loader=lambda ref: ValidityIndex.load(ref, profile=profile, verify=True),
                       pack_ref=pack_ref or (str(pack_dir) if pack_dir is not None else None), verified=True)


# -------------------------------------------------------------------------------------- following a channel (E7)
MIN_CHECK_SECONDS = 60


def parse_interval(text: str) -> float:
    """``6h``, ``30m``, ``90s`` or plain seconds; at least a minute (a registry is not a heartbeat)."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([smhd]?)\s*", str(text or ""))
    if not m:
        raise ConfigError(f"--check-every {text!r}: a number of seconds, or 30m, 6h, 1d")
    seconds = float(m.group(1)) * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2)]
    if seconds < MIN_CHECK_SECONDS:
        raise ConfigError(f"--check-every {text!r}: at least {MIN_CHECK_SECONDS} seconds")
    return seconds


class ChannelFollower:
    """Keeps a single-instance service on the pack a registry channel names (``serve --follow-channel stable``).
    A background thread checks the channel index at start and then every ``interval``; when the channel names
    another pack it pulls it (archive and file checksums, manifest against the index) and loads it through the
    holder's reload (verified again, swapped atomically). Any failure keeps the pack being served and is logged and
    counted. Kubernetes deployments pin packs and roll pods instead (docs/updates.md)."""

    def __init__(self, holder: IndexHolder, channel: str, *, interval: float, base: str | None = None,
                 packs_dir: Path | None = None, pull_channel: Callable[..., Path] | None = None,
                 read_index: Callable[..., dict[str, Any]] | None = None) -> None:
        self.holder, self.channel, self.interval = holder, channel, interval
        self.base, self.packs_dir = base, packs_dir
        self._pull, self._read_index = pull_channel, read_index
        self.checks = {"unchanged": 0, "updated": 0, "error": 0}
        self.last_check: float | None = None
        self.last_error: str | None = None
        self.target: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        holder.follow = self

    def check_once(self) -> dict[str, Any]:
        """One check; never raises."""
        from vn_legal_validity import distribution as D

        try:
            idx = (self._read_index or D.read_index)(self.base)
            target = idx["channels"].get(self.channel)
            if not target:
                raise D.DistributionError(f"no pack on channel {self.channel!r}")
            self.target = target
            if target == self.holder.name:
                self.checks["unchanged"] += 1
                return {"ok": True, "changed": False, "pack": target}
            path = (self._pull or D.pull_channel)(self.channel, base=self.base, packs_dir=self.packs_dir)
            result = self.holder.reload(str(path))
            if not result["ok"]:
                raise RuntimeError(result["error"])
            self.checks["updated"] += 1
            self.last_error = None
            log.info("followed channel to a new pack", extra={"fields": {
                "event": "pack_follow", "channel": self.channel, "pack": result["pack"], "previous": result["previous"]}})
            return {"ok": True, "changed": True, "pack": result["pack"], "previous": result["previous"]}
        except Exception as e:  # the pack being served stays
            self.checks["error"] += 1
            self.last_error = f"{type(e).__name__}: {e}"
            log.warning("channel check failed; still serving the current pack", extra={"fields": {
                "event": "pack_follow", "channel": self.channel, "error": self.last_error}})
            return {"ok": False, "error": self.last_error}
        finally:
            self.last_check = time.time()

    def _run(self) -> None:
        self.check_once()
        while not self._stop.wait(self.interval):
            self.check_once()

    def start(self) -> ChannelFollower:
        self._thread = threading.Thread(target=self._run, name="vn-legal-validity-follow", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()


def start_follower(holder: IndexHolder, args: Any) -> ChannelFollower | None:
    """The follower ``--follow-channel`` asks for, started; None when not following. ConfigError on a bad option."""
    from vn_legal_validity import distribution as D

    channel = getattr(args, "follow_channel", None)
    if not channel:
        return None
    try:
        D._check_channel(channel)
    except D.DistributionError as e:
        raise ConfigError(f"--follow-channel: {e}") from None
    interval = parse_interval(getattr(args, "check_every", None) or "6h")    # the options first, then the environment
    base = getattr(args, "registry_url", None)
    if not base:
        try:
            D.default_base()
        except D.DistributionError:    # a build with no default registry (_site.py): stop now, not every check
            raise ConfigError(f"--follow-channel: no pack registry: pass --registry-url or set {D.BASE_ENV}") from None
    return ChannelFollower(holder, channel, interval=interval, base=base,
                           packs_dir=getattr(args, "follow_packs_dir", None)).start()


# -------------------------------------------------------------------------------------- following a link (--watch)
def _resolve_pack(ref: str | None) -> str:
    from vn_legal_validity.pack import find_pack

    return os.path.realpath(find_pack(ref))


class PackWatcher:
    """Keeps a service on the pack its ``--pack`` link points to (``serve --pack current --watch``). A background
    thread resolves the link at each interval; when it names another pack directory (``pack overlay --activate`` or
    ``pack activate`` moved it), the holder reloads (checksums verified, the reload guard applies, swapped
    atomically). A pack that fails to load keeps the previous one serving and is not tried again until the link
    moves on. Several replicas sharing the directory each follow it by themselves."""

    def __init__(self, holder: IndexHolder, *, interval: float,
                 resolve: Callable[[str | None], str] | None = None) -> None:
        self.holder, self.interval = holder, interval
        self._resolve = resolve or _resolve_pack
        self.checks = {"unchanged": 0, "reloaded": 0, "failed": 0, "error": 0}
        self.last_check: float | None = None
        self.last_error: str | None = None
        self.refused: str | None = None
        try:
            self.loaded: str | None = self._resolve(holder.pack_ref)
        except Exception:  # resolved again at each check
            self.loaded = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        holder.watch = self

    def check_once(self) -> dict[str, Any]:
        """One check; never raises."""
        try:
            try:
                target = self._resolve(self.holder.pack_ref)
            except Exception as e:  # the link points at no pack: keep serving
                self.checks["error"] += 1
                self.last_error = f"{type(e).__name__}: {e}"
                log.warning("pack link check failed; still serving the current pack", extra={"fields": {
                    "event": "pack_watch", "error": self.last_error}})
                return {"ok": False, "error": self.last_error}
            if target in (self.loaded, self.refused):
                self.checks["unchanged"] += 1
                return {"ok": True, "changed": False}
            result = self.holder.reload()
            if not result["ok"]:
                self.refused, self.last_error = target, result["error"]
                self.checks["failed"] += 1
                log.warning("the pack link moved but that pack did not load; still serving the previous one",
                            extra={"fields": {"event": "pack_watch", "error": self.last_error}})
                return {"ok": False, "error": self.last_error}
            self.loaded, self.refused, self.last_error = target, None, None
            self.checks["reloaded"] += 1
            log.info("the pack link moved: reloaded", extra={"fields": {
                "event": "pack_watch", "pack": result["pack"], "previous": result["previous"]}})
            return {"ok": True, "changed": True, "pack": result["pack"], "previous": result["previous"]}
        finally:
            self.last_check = time.time()

    def _run(self) -> None:
        while not self._stop.wait(self.interval):
            self.check_once()

    def start(self) -> PackWatcher:
        self._thread = threading.Thread(target=self._run, name="vn-legal-validity-watch", daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        self._stop.set()


def start_watcher(holder: IndexHolder, args: Any) -> PackWatcher | None:
    """The watcher ``--watch`` asks for, started; None when not watching. ConfigError on a bad option."""
    if not getattr(args, "watch", False):
        return None
    if getattr(args, "follow_channel", None):
        raise ConfigError("--watch and --follow-channel: pick one (a link you move, or a registry channel)")
    if not holder.pack_ref:
        raise ConfigError("--watch needs --pack (a link such as current)")
    return PackWatcher(holder, interval=parse_interval(getattr(args, "check_every", None) or "60")).start()


def start_updates(holder: IndexHolder, args: Any) -> ChannelFollower | PackWatcher | None:
    """The pack updates the options ask for: ``--follow-channel`` or ``--watch`` (not both), started."""
    if getattr(args, "watch", False) and getattr(args, "follow_channel", None):
        raise ConfigError("--watch and --follow-channel: pick one (a link you move, or a registry channel)")
    return start_follower(holder, args) or start_watcher(holder, args)


def install_reload_signal(holder: IndexHolder) -> bool:
    """SIGHUP reloads the pack in a background thread (uvicorn handles only SIGINT and SIGTERM)."""
    sig = getattr(signal, "SIGHUP", None)
    if sig is None or threading.current_thread() is not threading.main_thread():
        return False

    def handler(signum: int, frame: Any) -> None:
        threading.Thread(target=holder.reload, name="vn-legal-validity-reload", daemon=True).start()

    signal.signal(sig, handler)
    return True


# ------------------------------------------------------------------------------------------------------- logging
class JsonFormatter(logging.Formatter):
    """One JSON object per line: ts (UTC), level, logger, msg, and the record's ``fields``."""

    def format(self, record: logging.LogRecord) -> str:
        out: dict[str, Any] = {
            "ts": dt.datetime.fromtimestamp(record.created, dt.UTC).isoformat(timespec="milliseconds").replace(
                "+00:00", "Z"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            out.update(fields)
        if record.exc_info:
            out["exc"] = self.formatException(record.exc_info)
        return json.dumps(out, ensure_ascii=False, default=str)


class TextFormatter(logging.Formatter):
    """Human-readable lines for a terminal: the message, then the fields as key=value."""

    def format(self, record: logging.LogRecord) -> str:
        line = f"{self.formatTime(record)} {record.levelname} {record.name}: {record.getMessage()}"
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict) and fields:
            line += " " + " ".join(f"{k}={v}" for k, v in fields.items())
        if record.exc_info:
            line += "\n" + self.formatException(record.exc_info)
        return line


class StdoutHandler(logging.StreamHandler):
    """A StreamHandler on the ``sys.stdout`` of the moment a record is written, not of the moment logging was
    configured: a replaced stdout (a test's capture, a notebook) never leaves the service writing to a closed stream.
    In a service, stdout never changes, so this is a plain stdout handler."""

    def __init__(self) -> None:
        super().__init__(sys.stdout)

    @property
    def stream(self) -> Any:
        return sys.stdout

    @stream.setter
    def stream(self, value: Any) -> None:     # StreamHandler sets it; the current stdout always wins
        pass


def logging_config(level: str = "info", fmt: str = "json") -> dict[str, Any]:
    """A logging.config dict for the service and for uvicorn (``uvicorn.run(log_config=...)``). uvicorn's own access
    log is off: it would print URLs, whose query strings carry references."""
    lvl = level.upper()
    formatter = f"vn_legal_validity.service.{'JsonFormatter' if fmt == 'json' else 'TextFormatter'}"
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {"default": {"()": formatter}},
        "handlers": {"stdout": {"()": "vn_legal_validity.service.StdoutHandler", "formatter": "default"}},
        "loggers": {
            "vn_legal_validity": {"handlers": ["stdout"], "level": lvl, "propagate": False},
            "uvicorn": {"handlers": ["stdout"], "level": lvl, "propagate": False},
            "uvicorn.error": {"level": lvl},
            "uvicorn.access": {"handlers": [], "level": "CRITICAL", "propagate": False},
            "mcp": {"handlers": ["stdout"], "level": "WARNING", "propagate": False},
        },
    }


def configure_logging(level: str = "info", fmt: str = "json") -> None:
    logging.config.dictConfig(logging_config(level, fmt))


def warn_if_open(auth: Auth | None, service: str) -> None:
    """One startup warning when no token protects the service (None: no auth configured)."""
    if auth is None or not auth.enabled:
        log.warning("auth disabled: run behind your gateway, or set VN_LEGAL_VALIDITY_API_TOKENS(_FILE)",
                    extra={"fields": {"event": "auth_disabled", "service": service}})


# ---------------------------------------------------------------------------------------------- ASGI middleware
_REQUEST_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


async def _respond(send: Callable[..., Any], status: int, payload: dict[str, Any],
                   headers: Iterable[tuple[bytes, bytes]] = ()) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode()),
                            *headers]})
    await send({"type": "http.response.body", "body": body})


class OpsMiddleware:
    """Pure ASGI (streaming responses such as MCP's SSE pass untouched): request id, bearer auth, request-body cap,
    metrics and one JSON access-log line per request.

    Handlers may add counts to ``request.state.log_fields`` (a dict); only numbers and booleans reach the log.
    """

    def __init__(self, app: Any, *, service: str, auth: Auth | None = None, metrics: Metrics | None = None,
                 routes: Iterable[str] = (), prefixes: Iterable[str] = (), open_paths: Iterable[str] = OPEN_PATHS,
                 max_body_bytes: int = MAX_BODY_BYTES) -> None:
        self.app = app
        self.service = service
        self.auth = auth or Auth()
        self.metrics = metrics or Metrics(service)
        self.routes = frozenset(routes)
        self.prefixes = tuple(prefixes)
        self.open_paths = frozenset(open_paths)
        self.max_body_bytes = max_body_bytes

    def route_of(self, path: str) -> str:
        if path in self.routes:
            return path
        return next((p for p in self.prefixes if path == p or path.startswith(p.rstrip("/") + "/")), "other")

    async def __call__(self, scope: dict[str, Any], receive: Callable[..., Any], send: Callable[..., Any]) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.perf_counter()
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
        rid = headers.get("x-request-id", "")
        if not _REQUEST_ID.match(rid):
            rid = uuid.uuid4().hex
        state = scope.setdefault("state", {})
        state["request_id"] = rid
        fields: dict[str, Any] = {}
        state["log_fields"] = fields
        path = scope.get("path", "")
        route = self.route_of(path)
        method = scope.get("method", "GET")
        status = {"code": 500}

        async def send_with_id(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                message = {**message, "headers": [*message.get("headers", []), (b"x-request-id", rid.encode())]}
            await send(message)

        try:
            if (self.auth.enabled and path not in self.open_paths and not path.startswith(ADMIN_PREFIX)
                    and not self.auth.allows(headers.get("authorization"))):
                self.metrics.count_auth_failure()
                await _respond(send_with_id, 401, {"detail": "missing or invalid bearer token"},
                               [(b"www-authenticate", b'Bearer realm="vn-legal-validity"')])
                return
            if method in ("POST", "PUT", "PATCH"):
                body = await self._read_body(receive, headers)
                if body is None:
                    await _respond(send_with_id, 413, {"detail": f"request body over {self.max_body_bytes:,} bytes"})
                    return
                receive = _replay(body, receive)
            await self.app(scope, receive, send_with_id)
        finally:
            seconds = time.perf_counter() - started
            self.metrics.observe_request(route, method, status["code"], seconds)
            line = {"event": "request", "service": self.service, "method": method, "route": route,
                    "status": status["code"], "latency_ms": round(seconds * 1000, 2), "request_id": rid}
            line.update({k: v for k, v in fields.items() if isinstance(v, (bool, int, float))})
            access_log.info("request", extra={"fields": line})

    async def _read_body(self, receive: Callable[..., Any], headers: Mapping[str, str]) -> bytes | None:
        declared = headers.get("content-length")
        if declared is not None:
            try:
                if int(declared) > self.max_body_bytes:
                    return None
            except ValueError:
                return None
        chunks: list[bytes] = []
        size = 0
        while True:
            message = await receive()
            if message["type"] != "http.request":        # the client went away: pass on what came
                break
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > self.max_body_bytes:
                return None
            chunks.append(chunk)
            if not message.get("more_body", False):
                break
        return b"".join(chunks)


def _replay(body: bytes, receive: Callable[..., Any]) -> Callable[..., Any]:
    sent = False

    async def replay() -> dict[str, Any]:
        nonlocal sent
        if not sent:
            sent = True
            return {"type": "http.request", "body": body, "more_body": False}
        return await receive()

    return replay


# --------------------------------------------------------------------------------------------- command options
def add_service_arguments(parser: Any) -> None:
    """The operational options shared by ``serve`` and ``mcp --http``."""
    parser.add_argument("--log-level", default="info", help="debug, info, warning or error (default info)")
    parser.add_argument("--log-format", choices=("json", "text"), default="json",
                        help="json: one object per line on stdout (default); text: for a terminal")
    parser.add_argument("--max-body-bytes", type=int, default=MAX_BODY_BYTES,
                        help=f"request bodies over this are refused with 413 (default {MAX_BODY_BYTES:,})")
    parser.add_argument("--graceful-timeout", type=int, default=20,
                        help="seconds to finish the requests in flight after SIGTERM (default 20)")
    parser.add_argument("--keep-alive-timeout", type=int, default=5,
                        help="seconds an idle keep-alive connection stays open (default 5)")
    parser.add_argument("--limit-concurrency", type=int, default=None,
                        help="answer 503 above this many concurrent connections (default: no limit)")
    parser.add_argument("--follow-channel", metavar="CHANNEL", help="single-instance deployments: pull and load the "
                        "pack this registry channel names, at start and then --check-every (e.g. stable; off by "
                        "default; Kubernetes pins packs and rolls pods instead)")
    parser.add_argument("--watch", action="store_true", help="reload by itself when --pack is a link that moves to "
                        "another pack (--pack current, moved by `pack overlay --activate` or `pack activate`); checks "
                        "every --check-every (default 60 s)")
    parser.add_argument("--check-every", default=None, metavar="INTERVAL",
                        help="how often --follow-channel (default 6h) or --watch (default 60s) checks: 90s, 30m, 6h, "
                        "1d or seconds (at least 60 s)")
    from vn_legal_validity import _site

    parser.add_argument("--registry-url", help="registry of --follow-channel (default: $VN_LEGAL_VALIDITY_PACK_URL, "
                        f"else {_site.DEFAULT_PACK_URL_NAME})")
    parser.add_argument("--follow-packs-dir", type=Path, help="where --follow-channel installs packs (default: "
                        "$VN_LEGAL_VALIDITY_PACKS or ~/.cache/vn-legal-validity/packs)")


def uvicorn_options(args: Any) -> dict[str, Any]:
    """uvicorn.run() options from add_service_arguments: our JSON logging, no uvicorn access log (its lines carry
    URLs, and so references), graceful shutdown, keep-alive and concurrency limits, no Server header."""
    return {"log_config": logging_config(args.log_level, args.log_format), "access_log": False,
            "timeout_graceful_shutdown": args.graceful_timeout, "timeout_keep_alive": args.keep_alive_timeout,
            "limit_concurrency": args.limit_concurrency, "server_header": False}
