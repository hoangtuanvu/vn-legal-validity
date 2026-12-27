"""Service operations (vn_legal_validity.service): tokens, bearer auth, Prometheus metrics, the index holder that reloads
a pack without downtime, and the SIGHUP reload. Synthetic indexes only."""

from __future__ import annotations

import datetime as dt
import os
import signal
import threading
import time

import pytest

from tests.fakes import FakeIndex
from vn_legal_validity.service import (
    Auth,
    ConfigError,
    IndexHolder,
    Metrics,
    install_reload_signal,
    load_tokens,
)

GOOD = "tok-0123456789abcdef"
OTHER = "tok-fedcba9876543210"


class NamedFake(FakeIndex):
    def __init__(self, name: str) -> None:
        self.name = name

    def info(self) -> dict:
        return {**super().info(), "name": self.name}


# ------------------------------------------------------------------------------------------------ tokens and auth
def test_tokens_come_from_the_list_and_the_file(tmp_path) -> None:
    f = tmp_path / "tokens"
    f.write_text(f"# rotated 2026-12\n\n{OTHER}\n  tok-aaaaaaaaaaaaaaaa , tok-bbbbbbbbbbbbbbbb\n", encoding="utf-8")
    env = {"VN_LEGAL_VALIDITY_API_TOKENS": f" {GOOD} ,, ", "VN_LEGAL_VALIDITY_API_TOKENS_FILE": str(f)}
    assert load_tokens(env) == {GOOD, OTHER, "tok-aaaaaaaaaaaaaaaa", "tok-bbbbbbbbbbbbbbbb"}
    assert load_tokens({}) == frozenset()


@pytest.mark.parametrize("env", [{"VN_LEGAL_VALIDITY_API_TOKENS": "short"},
                                 {"VN_LEGAL_VALIDITY_API_TOKENS_FILE": "/nonexistent/vv-tokens"}])
def test_bad_token_configuration_stops_the_service(env) -> None:
    with pytest.raises(ConfigError):
        load_tokens(env)


def test_bearer_auth() -> None:
    off = Auth()
    assert not off.enabled and off.allows(None) and off.allows("Basic x")
    on = Auth([GOOD, OTHER])
    assert on.enabled
    assert on.allows(f"Bearer {GOOD}") and on.allows(f"bearer {OTHER}") and on.allows(f"Bearer   {GOOD}  ")
    for header in (None, "", "Bearer", f"Basic {GOOD}", f"Bearer {GOOD}x", "Bearer tok-nope-nope-nope-nope"):
        assert not on.allows(header), header


def test_admin_token_is_separate() -> None:
    auth = Auth([GOOD], admin_token=OTHER)
    assert auth.admin_enabled and auth.allows_admin(f"Bearer {OTHER}")
    assert not auth.allows_admin(f"Bearer {GOOD}") and not auth.allows(f"Bearer {OTHER}")
    assert not Auth([GOOD]).admin_enabled and not Auth([GOOD]).allows_admin(f"Bearer {GOOD}")


# ------------------------------------------------------------------------------------------------ metrics
def _line(text: str, prefix: str) -> str:
    return next(line for line in text.splitlines() if line.startswith(prefix))


def test_metrics_text_format() -> None:
    m = Metrics("rest")
    holder = IndexHolder(NamedFake("fake-0"))
    m.observe_request("/v1/state", "GET", 200, 0.003)
    m.observe_request("/v1/state", "GET", 200, 0.0004)
    m.observe_request("/v1/check", "POST", 401, 0.0001)
    m.count_flags(["ended", "ok", "ended"])
    m.count_auth_failure()
    now = dt.datetime(2026, 12, 9, 0, 0, tzinfo=dt.timezone(dt.timedelta(hours=7))).timestamp()
    text = m.render(holder, now=now)
    assert _line(text, 'vn_legal_validity_requests_total{route="/v1/state",method="GET",status="200"}').endswith(" 2")
    assert _line(text, 'vn_legal_validity_request_duration_seconds_bucket{route="/v1/state",le="0.001"}').endswith(" 1")
    assert _line(text, 'vn_legal_validity_request_duration_seconds_bucket{route="/v1/state",le="0.0025"}').endswith(" 1")
    assert _line(text, 'vn_legal_validity_request_duration_seconds_bucket{route="/v1/state",le="0.005"}').endswith(" 2")
    assert _line(text, 'vn_legal_validity_request_duration_seconds_bucket{route="/v1/state",le="+Inf"}').endswith(" 2")
    assert _line(text, 'vn_legal_validity_request_duration_seconds_count{route="/v1/state"}').endswith(" 2")
    assert _line(text, 'vn_legal_validity_citations_total{flag="ended"}').endswith(" 2")
    assert _line(text, "vn_legal_validity_auth_failures_total").endswith(" 1")
    assert _line(text, "vn_legal_validity_pack_age_seconds ").endswith(f" {31 * 86400}")  # 2026-11-08 -> 2026-12-09
    assert 'vn_legal_validity_pack_info{name="fake-0",' in text and _line(text, "vn_legal_validity_ready ").endswith(" 1")
    assert "# TYPE vn_legal_validity_request_duration_seconds histogram" in text and text.endswith("\n")


def test_metrics_escape_label_values() -> None:
    m = Metrics("rest")
    m.observe_request('/x"y\\z\n', "GET", 404, 0.01)
    assert 'route="/x\\"y\\\\z\\n"' in m.render(None)


def test_metrics_are_thread_safe() -> None:
    m = Metrics("rest")

    def work() -> None:
        for _ in range(2000):
            m.observe_request("/v1/state", "GET", 200, 0.001)

    threads = [threading.Thread(target=work) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert _line(m.render(None), 'vn_legal_validity_requests_total{route="/v1/state"').endswith(" 16000")


# ------------------------------------------------------------------------------------------------ the index holder
def test_reload_swaps_and_a_request_keeps_its_index() -> None:
    holder = IndexHolder(NamedFake("fake-0"), loader=lambda ref: NamedFake(f"fake-{ref}"), pack_ref="0")
    in_flight = holder.current
    result = holder.reload("1")
    assert result["ok"] and result["pack"] == "fake-1" and result["previous"] == "fake-0"
    assert holder.current.name == "fake-1" and holder.pack_ref == "1" and holder.ready
    assert in_flight.name == "fake-0" and in_flight.state("D2", "2026-12-09").state == "in_force"
    assert holder.reload()["pack"] == "fake-1"            # no ref: the same pack again


def test_a_failed_reload_keeps_the_old_index() -> None:
    def broken(ref: str) -> FakeIndex:
        raise RuntimeError("checksum mismatch: documents.parquet")

    holder = IndexHolder(NamedFake("fake-0"), loader=broken, pack_ref="/packs/current")
    result = holder.reload()
    assert not result["ok"] and "checksum mismatch" in result["error"] and result["pack"] == "fake-0"
    assert holder.current.name == "fake-0" and holder.ready and holder.reloads == {"ok": 0, "error": 1}
    assert "checksum mismatch" in (holder.last_error or "")


def test_not_ready_until_verified_and_no_loader_means_no_reload() -> None:
    holder = IndexHolder(NamedFake("fake-0"), verified=False)
    assert not holder.ready
    assert not holder.reload()["ok"]                       # no loader: reported, never raised
    assert IndexHolder(None).ready is False


def test_sighup_reloads_in_the_background() -> None:
    if not hasattr(signal, "SIGHUP"):
        pytest.skip("no SIGHUP on this platform")
    done = threading.Event()

    def loader(ref: str) -> FakeIndex:
        done.set()
        return NamedFake("fake-reloaded")

    holder = IndexHolder(NamedFake("fake-0"), loader=loader, pack_ref="/packs/current")
    previous = signal.getsignal(signal.SIGHUP)
    try:
        assert install_reload_signal(holder)
        os.kill(os.getpid(), signal.SIGHUP)
        assert done.wait(5)
        deadline = time.monotonic() + 5
        while holder.current.name != "fake-reloaded" and time.monotonic() < deadline:
            time.sleep(0.01)
        assert holder.current.name == "fake-reloaded"
    finally:
        signal.signal(signal.SIGHUP, previous)


def test_a_successful_reload_gives_memory_back(monkeypatch: pytest.MonkeyPatch) -> None:
    import vn_legal_validity.service as service

    calls = []
    monkeypatch.setattr(service, "release_memory", lambda: calls.append(1))
    holder = IndexHolder(NamedFake("fake-0"), loader=lambda ref: NamedFake("fake-1"))
    holder.reload()
    assert calls == [1]
    holder = IndexHolder(NamedFake("fake-0"), loader=lambda ref: (_ for _ in ()).throw(RuntimeError("bad pack")))
    holder.reload()
    assert calls == [1]                                   # a failed reload frees nothing: the old index stays


def test_a_reload_runs_its_hooks_with_the_new_index() -> None:
    """Each hook gets the index a reload swapped in (the query views follow it: adapters/mcp.py). A failed reload runs
    none, and a hook that raises never fails the reload or the hooks after it."""
    holder = IndexHolder(NamedFake("fake-0"), loader=lambda ref: NamedFake(f"fake-{ref}"), pack_ref="0")
    seen: list[str] = []
    holder.on_reload += [lambda index: seen.append(index.name), lambda index: 1 / 0,
                         lambda index: seen.append(f"then {index.name}")]
    assert holder.reload("1")["ok"] and holder.current.name == "fake-1"
    assert seen == ["fake-1", "then fake-1"]
    broken = IndexHolder(NamedFake("fake-0"), loader=lambda ref: (_ for _ in ()).throw(RuntimeError("bad pack")))
    broken.on_reload.append(lambda index: seen.append(index.name))
    assert not broken.reload()["ok"] and seen == ["fake-1", "then fake-1"]


def test_release_memory_never_fails() -> None:
    from vn_legal_validity.service import release_memory

    release_memory()                                      # glibc: malloc_trim; elsewhere a no-op


def test_logs_go_to_the_stdout_of_the_moment(monkeypatch) -> None:
    """A stdout replaced after logging was configured (a test's capture, a notebook) is where records go; a closed
    earlier one is never written to."""
    import io
    import logging

    from vn_legal_validity.service import configure_logging

    first, second = io.StringIO(), io.StringIO()
    monkeypatch.setattr("sys.stdout", first)
    configure_logging("info", "text")
    logging.getLogger("vn_legal_validity.service").info("one")
    first.close()
    monkeypatch.setattr("sys.stdout", second)
    logging.getLogger("vn_legal_validity.service").info("two")
    assert "two" in second.getvalue()
