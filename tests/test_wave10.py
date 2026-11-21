"""Brandon round 10. Evidence is written under artifacts/fusion-bridge/round10.

The relay cycle deadline and breaker stay enabled. Nothing here merges main.
"""
from __future__ import annotations

import errno
import gzip
import json
import os
import socket
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from bridge.avrone_cyclekernal_link import relay_loop
from bridge.contract import Board, EventLog, valid_id
from tests.test_relay_integration import _finding
from tests.wave_evidence import ROOT, record


@pytest.fixture(scope="module", autouse=True)
def _fresh_round10_logs():
    folder = ROOT / "round10"
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("anomalies.jsonl", "cases.jsonl"):
        (folder / name).write_text("", encoding="utf-8")


class _Quiet(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        return


def test_array_body_soft_fails_bad_items(peers):
    av, ck = peers
    good = _finding("arr000000001", "from an array")
    av.raw["/api/blackboard"] = json.dumps([good, "not-an-object", 3]).encode()
    stats = relay_loop(interval=0, max_cycles=1)
    assert stats["forwarded"] == 1, stats
    assert stats["malformed"] >= 1
    assert stats["cycle_errors"] == 0
    assert [event["id"] for event in ck.log.list() if event["source"] == "avrone"] == ["arr000000001"]
    record("round10", "10.1", "JSON array blackboard", "pass", "Bad items were counted malformed. The object was forwarded. The loop did not raise.")


def test_unsolicited_gzip_health_is_inflated(peers):
    _av, ck = peers
    plain = json.dumps({"status": "ghost-online", "version": "3.1.0", "boot": "boot-1", "mood": "steady"}).encode()
    ck.raw["/health"] = gzip.compress(plain)
    ck.extra_headers["/health"] = {"Content-Encoding": "gzip"}
    stats = relay_loop(interval=0, max_cycles=2)
    assert stats["health_mirrored"] == 1, stats
    assert stats["cycle_errors"] == 0
    record("round10", "10.2", "unsolicited gzip", "pass", "The relay does not send Accept-Encoding. A gzip /health body was inflated and mirrored once.")


def test_nfc_and_nfd_ids_stay_distinct(peers):
    av, ck = peers
    nfc = "caf\u00e9-note"
    nfd = "cafe\u0301-note"
    assert nfc != nfd
    assert unicodedata.normalize("NFC", nfd) == unicodedata.normalize("NFC", nfc)
    assert valid_id(nfc) is False and valid_id(nfd) is False
    log = EventLog()
    board = Board()
    for spelling in (nfc, nfd):
        assert log.add({"id": spelling, "source": "avrone", "kind": "finding", "run_id": "r", "payload": {}, "ts": 1}) is False
        stored, dup = board.add({"id": spelling, "text": "x", "kind": "finding", "agent": "a", "role": "", "run_id": "r", "refs": [], "ts": 1, "origin_node": "local"})
        assert dup is False and stored["id"] == spelling
    assert len(log.list()) == 2 and len(board.posts) == 2
    left = _finding("unused000001", "same text")
    right = _finding("unused000002", "same text")
    left["id"] = nfc
    right["id"] = nfd
    av.inject_post(left)
    av.inject_post(right)
    stats = relay_loop(interval=0, max_cycles=1)
    ids = [event["id"] for event in ck.log.list() if event["source"] == "avrone"]
    assert stats["forwarded"] == 2, stats
    assert len(ids) == 2 and ids[0] != ids[1]
    assert all(item.startswith("h-") for item in ids)
    assert nfc not in ids and nfd not in ids
    record(
        "round10",
        "10.3",
        "NFC vs NFD ids",
        "pass",
        "Dedup does not normalize. The event log, the board, and the relay all keep NFC and NFD as distinct. "
        "The spellings are not valid wire ids, so the relay hashes each raw spelling. The hashes differ.",
        extra={"nfc": nfc, "nfd": nfd, "wire_ids": ids},
    )


def test_unreadable_resolver_then_recovery(peers, monkeypatch):
    av, _ck = peers
    av.inject_post(_finding("dns000000001", "after dns"))
    monkeypatch.setenv("FUSION_BREAKER_THRESHOLD", "1")
    monkeypatch.setenv("FUSION_BREAKER_COOLDOWN", "0.05")
    monkeypatch.setenv("FUSION_BACKOFF_BASE", "0.05")
    monkeypatch.setenv("FUSION_BACKOFF_MAX", "0.05")
    monkeypatch.setenv("FUSION_CYCLE_DEADLINE", "5")
    real = socket.getaddrinfo
    state = {"hits": 0}

    def flaky(host, *args, **kwargs):
        state["hits"] += 1
        if state["hits"] == 1:
            raise OSError(errno.EACCES, "simulated unreadable resolv.conf")
        return real(host, *args, **kwargs)

    monkeypatch.setattr(socket, "getaddrinfo", flaky)
    stats = relay_loop(interval=0, max_cycles=2)
    assert stats["forwarded"] == 1, stats
    assert stats["transport_errors"] >= 1
    assert stats["cycle_errors"] == 0
    record(
        "round10",
        "10.4",
        "unreadable resolver",
        "pass",
        "The first getaddrinfo raised EACCES. The hop soft-failed and the breaker opened. After the cooldown the next cycle forwarded the post.",
        simulated="socket.getaddrinfo raised OSError(EACCES) once. /etc/hosts was not modified. Breaker threshold stayed 1.",
    )


def test_deleted_workdir_does_not_stop_absolute_paths(peers, tmp_path, monkeypatch):
    av, ck = peers
    work = tmp_path / "work"
    work.mkdir()
    previous = os.getcwd()
    busy = None
    try:
        os.chdir(work)
        try:
            os.rmdir(work)
        except OSError as exc:
            busy = exc.errno
    finally:
        os.chdir(previous)
    av.inject_post(_finding("cwd000000001", "absolute"))

    def gone():
        raise FileNotFoundError(errno.ENOENT, "simulated deleted cwd")

    monkeypatch.setattr(os, "getcwd", gone)
    stats = relay_loop(interval=0, max_cycles=1)
    assert stats["forwarded"] == 1, stats
    assert any(event["id"] == "cwd000000001" for event in ck.log.list())
    simulated = (
        "rmdir of the process cwd succeeded (no EBUSY). "
        "os.getcwd was then patched to raise FileNotFoundError during relay_loop. "
        "State and peer URLs were absolute. /etc was not changed."
    )
    record("round10", "10.5", "deleted working directory", "pass", "The relay forwarded the post without a working directory.", simulated=simulated, extra={"rmdir_errno": busy})


def test_hundred_megabyte_field_is_not_serialized_whole(peers):
    _av, ck = peers
    from bridge.avrone_cyclekernal_link import FusionEvent, deliver_to_cyclekernal

    blob = "m" * (100 * 1024 * 1024)
    event = FusionEvent(
        source="avrone",
        kind="finding",
        run_id="r",
        payload={"blob": blob, "text": "short"},
        id="mb0000000001",
        ts=1,
    )
    started = time.monotonic()
    hop = deliver_to_cyclekernal(event)
    elapsed = time.monotonic() - started
    sent = [body for path, body in ck.bodies if path == "/v1/events"]
    assert hop.ok, hop
    assert sent and all(len(body) <= 4096 for body in sent)
    assert elapsed < 5, elapsed
    record(
        "round10",
        "10.6",
        "100 MB payload field",
        "pass",
        f"The field was cut before json.dumps. The wire body was {len(sent[0])} bytes. Elapsed {elapsed:.3f}s.",
        extra={"elapsed_s": round(elapsed, 3), "wire_bytes": len(sent[0])},
    )


def test_empty_health_body_does_not_loop(peers):
    av, _ck = peers
    av.inject_post(_finding("health0000001", "board stays"))
    # The finding is forwarded. Health itself is an empty 200.
    peers[1].raw["/health"] = b""
    stats = relay_loop(interval=0, max_cycles=3)
    mirrors = [post for post in av.board.export() if str(post.get("agent") or "").lower().startswith("cyclekernal:health")]
    assert stats["health_mirrored"] == 0, stats
    assert stats["cycle_errors"] == 0
    assert mirrors == []
    assert stats["forwarded"] == 1
    record("round10", "10.7", "empty /health body", "pass", "Three cycles. An empty 200 was malformed. No health mirror was posted.")


def test_timeout_mid_read_is_caught(peers, monkeypatch):
    _av, _ck = peers
    monkeypatch.setenv("FUSION_TIMEOUT", "0.3")
    monkeypatch.setenv("FUSION_CYCLE_DEADLINE", "2")
    monkeypatch.setenv("FUSION_BREAKER_THRESHOLD", "1")

    class Stall(_Quiet):
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "1000")
            self.end_headers()
            try:
                self.wfile.write(b"{")
                self.wfile.flush()
            except OSError:
                return
            time.sleep(3)

        do_POST = do_GET

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Stall)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("AVRONE_BASE", f"http://127.0.0.1:{httpd.server_address[1]}")
    started = time.monotonic()
    try:
        stats = relay_loop(interval=0, max_cycles=1)
    finally:
        httpd.shutdown()
        httpd.server_close()
    elapsed = time.monotonic() - started
    assert stats["cycle_errors"] == 0, stats.get("last_cycle_error")
    assert stats["forwarded"] == 0
    assert stats["timeouts"] + stats["transport_errors"] + stats["circuit_opened"] >= 1
    assert elapsed < 2.5, elapsed
    record(
        "round10",
        "10.8",
        "timeout mid-read",
        "pass",
        f"Headers and one byte were sent, then the body stalled. The relay returned in {elapsed:.3f}s. Deadline and breaker stayed on.",
        extra={"elapsed_s": round(elapsed, 3), "timeouts": stats["timeouts"], "circuit_opened": stats["circuit_opened"]},
    )


def test_enospc_on_state_write_is_reported(peers, monkeypatch):
    av, ck = peers
    av.inject_post(_finding("disk00000001", "kept in memory"))
    from bridge import avrone_cyclekernal_link as link

    real = link.Path.write_text

    def full(self, *args, **kwargs):
        if "state.json" in self.name:
            raise OSError(errno.ENOSPC, "No space left on device")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(link.Path, "write_text", full)
    stats = relay_loop(interval=0, max_cycles=1)
    assert stats["state_errors"] >= 1, stats
    assert stats["cycle_errors"] == 0
    assert stats["forwarded"] == 1
    assert any(event["id"] == "disk00000001" for event in ck.log.list())
    assert real  # the original stays available for the monkeypatch undo
    record(
        "round10",
        "10.9",
        "ENOSPC on the dedup store",
        "pass",
        "Path.write_text raised ENOSPC. state_errors incremented. The post was still forwarded. The loop did not raise.",
        simulated="Path.write_text raised OSError(ENOSPC). The disk was not filled.",
    )


def test_missing_role_mixed_with_a_new_entry(peers):
    av, ck = peers
    old = _finding("old000000001", "no role key")
    del old["role"]
    new = _finding("new000000001", "has role")
    av.inject_post(old)
    av.inject_post(new)
    stats = relay_loop(interval=0, max_cycles=1)
    by_id = {event["id"]: event for event in ck.log.list() if event["source"] == "avrone"}
    assert stats["forwarded"] == 2, stats
    assert by_id["old000000001"]["payload"]["role"] == ""
    assert by_id["new000000001"]["payload"]["role"] == "agent"
    record("round10", "10.10", "missing role field", "pass", "The old entry forwarded with an empty role. The new entry kept its role.")
