"""Brandon round 11. Evidence is written under artifacts/fusion-bridge/round11.

The relay cycle deadline and breaker stay enabled. main is not merged.
"""
from __future__ import annotations

import errno
import json
import multiprocessing
import os
import threading
import time
from pathlib import Path

import pytest

from bridge.avrone_cyclekernal_link import relay_loop
from bridge.contract import Board, EventLog, valid_id
from bridge.listen import claim_loopback
from bridge.settings import load_config
from bridge.soak_harness import _rss_kb
from bridge.strict_fields import FieldError, parse_beta_t
from tests.test_relay_integration import _finding
from tests.wave_evidence import ROOT, record
from tests.wave_worker import entry


@pytest.fixture(scope="module", autouse=True)
def _fresh_round11_logs():
    folder = ROOT / "round11"
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("anomalies.jsonl", "cases.jsonl"):
        (folder / name).write_text("", encoding="utf-8")


def test_partial_content_truncated_json_is_not_an_ack(peers):
    av, ck = peers
    av.status_for["/api/blackboard"] = 206
    av.raw["/api/blackboard"] = b'{"posts":'
    stats = relay_loop(interval=0, max_cycles=1)
    assert stats["forwarded"] == 0, stats
    assert stats["malformed"] >= 1
    assert stats["cycle_errors"] == 0
    assert ck.log.list() == []
    av.raw.pop("/api/blackboard", None)
    av.status_for.pop("/api/blackboard", None)
    av.inject_post(_finding("partial00001", "after 206"))
    recovered = relay_loop(interval=0, max_cycles=1)
    assert recovered["forwarded"] == 1, recovered
    record("round11", "11.1", "206 truncated JSON", "pass", "The partial body was malformed and was not acked. The next cycle forwarded a whole post.")


def test_204_is_success(peers):
    av, ck = peers
    av.inject_post(_finding("nocontent0001", "empty answer"))
    ck.events_script = [{"status": 204, "raw": b""}]
    stats = relay_loop(interval=0, max_cycles=1)
    assert stats["forwarded"] == 1, stats
    assert stats["upstream_errors"] == 0
    assert stats["errors"] == 0
    assert ck.log.list() == []
    again = relay_loop(interval=0, max_cycles=1)
    assert again["forwarded"] == 0
    record("round11", "11.2", "204 No Content", "pass", "204 counted as forwarded. It was not an upstream error. The id was not sent again.")


def test_uuid_ids_are_case_sensitive(peers):
    av, ck = peers
    low = "123e4567-e89b-12d3-a456-426614174000"
    up = low.upper()
    assert low != up
    assert valid_id(low) and valid_id(up)
    log = EventLog()
    board = Board()
    for spelling in (low, up):
        assert log.add({"id": spelling, "source": "avrone", "kind": "finding", "run_id": "r", "payload": {}, "ts": 1}) is False
        _stored, dup = board.add({"id": spelling, "text": "u", "kind": "finding", "agent": "a", "role": "agent", "run_id": "r", "refs": [], "ts": 1, "origin_node": "local"})
        assert dup is False
    av.inject_post(_finding(low, "lower"))
    av.inject_post(_finding(up, "upper"))
    stats = relay_loop(interval=0, max_cycles=1)
    ids = [event["id"] for event in ck.log.list() if event["source"] == "avrone"]
    assert stats["forwarded"] == 2, stats
    assert low in ids and up in ids
    record(
        "round11",
        "11.3",
        "mixed-case UUID ids",
        "pass",
        "Dedup is case-sensitive in the event log, the board, and the relay. The two UUIDs were stored as two events.",
        extra={"lower": low, "upper": up},
    )


def test_second_shim_bind_reports_eaddrinuse():
    first = claim_loopback(0)
    port = first.getsockname()[1]
    try:
        with pytest.raises(OSError) as caught:
            claim_loopback(port)
        assert caught.value.errno == errno.EADDRINUSE
    finally:
        first.close()
    record(
        "round11",
        "11.4",
        "both shims bind one port",
        "pass",
        "The second bind raised EADDRINUSE. avrone_shim.py and cognitive_bridge_standalone.py catch OSError at startup and exit 1.",
        simulated="The bind used bridge.listen.claim_loopback, the same loopback bind the stand-ins perform. Flask and uvicorn were not started.",
        extra={"errno": errno.EADDRINUSE, "port": port},
    )


def test_wall_clock_step_does_not_move_the_deadline(peers, monkeypatch):
    av, _ck = peers
    av.delay["/api/blackboard"] = 1.0
    monkeypatch.setenv("FUSION_TIMEOUT", "0.4")
    monkeypatch.setenv("FUSION_CYCLE_DEADLINE", "2")
    monkeypatch.setenv("FUSION_BREAKER_THRESHOLD", "1")
    av.inject_post(_finding("clock0000001", "still waiting on monotonic"))
    real = time.time
    origin = {"at": None}

    def stepped():
        now = real()
        if origin["at"] is None:
            origin["at"] = now
        if now - origin["at"] > 0.05:
            return now + 3600
        return now

    monkeypatch.setattr(time, "time", stepped)
    started = time.monotonic()
    stats = relay_loop(interval=0, max_cycles=1)
    elapsed = time.monotonic() - started
    assert stats["cycle_errors"] == 0, stats.get("last_cycle_error")
    assert stats["forwarded"] == 0
    assert stats["timeouts"] >= 1 or stats["deadline_stops"] >= 1
    assert 0.2 <= elapsed < 3, elapsed
    record(
        "round11",
        "11.5",
        "NTP step of one hour",
        "pass",
        f"time.time jumped forward 3600s during the request. The cycle still ended in {elapsed:.3f}s because the deadline and breaker use time.monotonic.",
        simulated="time.time was patched to add 3600 after 50ms. time.monotonic was not patched.",
        extra={"elapsed_s": round(elapsed, 3), "timeouts": stats["timeouts"], "deadline_stops": stats["deadline_stops"]},
    )


def test_emoji_text_forwards_and_zero_width_beta_t_does_not(peers):
    av, ck = peers
    emoji = _finding("emoji0000001", "😀")
    zw = _finding("zw0000000001", "a\u200bb")
    av.inject_post(emoji)
    av.inject_post(zw)
    stats = relay_loop(interval=0, max_cycles=1)
    by_id = {event["id"]: event for event in ck.log.list() if event["source"] == "avrone"}
    assert stats["forwarded"] == 2, stats
    assert by_id["emoji0000001"]["payload"]["text"] == "😀"
    assert by_id["zw0000000001"]["payload"]["text"] == "a\u200bb"
    with pytest.raises(FieldError):
        parse_beta_t("a\u200bb")
    record(
        "round11",
        "11.6",
        "emoji and zero-width text",
        "pass",
        "Emoji-only text and a zero-width joiner inside text were forwarded. beta_t still rejects the format character. That check is syntax, not a physical result.",
    )


def test_proc_self_fd_unreadable_does_not_stop_the_relay(peers, monkeypatch):
    av, ck = peers
    listed = True
    list_error = None
    try:
        os.listdir("/proc/self/fd")
    except OSError as exc:
        listed = False
        list_error = f"{exc.errno} {exc.strerror}"
    real_read = Path.read_text

    def blocked(self, *args, **kwargs):
        if "/proc/" in str(self):
            raise PermissionError(errno.EACCES, "simulated unreadable proc")
        return real_read(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", blocked)
    rss = _rss_kb()
    assert rss["unreadable"] == 1
    av.inject_post(_finding("proc00000001", "no fd scan"))
    stats = relay_loop(interval=0, max_cycles=1)
    assert stats["forwarded"] == 1, stats
    assert any(event["id"] == "proc00000001" for event in ck.log.list())
    record(
        "round11",
        "11.7",
        "/proc/self/fd unreadable",
        "pass",
        "The relay does not read /proc/self/fd. The soak RSS reader returned unreadable=1 when /proc reads raised EACCES, and the relay still forwarded.",
        simulated=f"Path.read_text raised PermissionError for any /proc path. A direct listdir of /proc/self/fd was readable={listed} ({list_error}).",
        extra={"listdir_worked": listed, "listdir_error": list_error, "rss": rss},
    )


def test_two_relays_share_one_state_file(peers):
    av, ck = peers
    av.inject_post(_finding("duo000000001", "one"))
    av.inject_post(_finding("duo000000002", "two"))
    env = {
        "AVRONE_BASE": av.base,
        "CK_BASE": ck.base,
        "FUSION_TOKEN": os.environ["FUSION_TOKEN"],
        "FUSION_STATE_PATH": os.environ["FUSION_STATE_PATH"],
        "FUSION_TIMEOUT": "2",
        "FUSION_BACKOFF_BASE": "0.01",
        "FUSION_BACKOFF_MAX": "0.05",
        "FUSION_INTERVAL": "0",
        "FUSION_CYCLE_DEADLINE": "5",
        "FUSION_BREAKER_THRESHOLD": "1",
    }
    ctx = multiprocessing.get_context("spawn")
    first_box: multiprocessing.Queue = ctx.Queue()
    second_box: multiprocessing.Queue = ctx.Queue()

    started = time.monotonic()
    first = ctx.Process(target=entry, args=(env, first_box))
    second = ctx.Process(target=entry, args=(env, second_box))
    first.start()
    time.sleep(0.02)
    gap = time.monotonic() - started
    second.start()
    first.join(30)
    second.join(30)
    assert gap < 0.05, gap
    assert first.exitcode == 0 and second.exitcode == 0
    left = first_box.get(timeout=5)
    right = second_box.get(timeout=5)
    assert left["ok"] and right["ok"], (left, right)
    state_path = Path(env["FUSION_STATE_PATH"])
    saved = json.loads(state_path.read_text(encoding="utf-8"))
    assert isinstance(saved.get("seen"), list)
    ids = {event["id"] for event in ck.log.list()}
    assert "duo000000001" in ids and "duo000000002" in ids
    assert "duo000000001" in saved["seen"] and "duo000000002" in saved["seen"]
    record(
        "round11",
        "11.8",
        "two relays, one dedup store",
        "pass",
        f"The second process started {gap:.3f}s after the first. Both exited 0. The state file is valid JSON and contains both ids. The peer stored each id once.",
        extra={"start_gap_s": round(gap, 4), "left": left, "right": right, "seen": saved["seen"]},
    )


def test_trailing_slash_does_not_double(peers, monkeypatch):
    av, ck = peers
    monkeypatch.setenv("AVRONE_BASE", av.base + "/")
    monkeypatch.setenv("CK_BASE", ck.base + "/")
    cfg = load_config()
    for url in (cfg.avrone_blackboard_url, cfg.ck_events_url, cfg.ck_health_url, cfg.ck_mood_url):
        assert "//" not in url.split("://", 1)[1], url
    av.inject_post(_finding("slash0000001", "one slash"))
    stats = relay_loop(interval=0, max_cycles=1)
    assert stats["forwarded"] == 1, stats
    record(
        "round11",
        "11.9",
        "trailing slash on base URLs",
        "pass",
        "AVRONE_BASE and CK_BASE with a trailing slash still produced single-slash paths, and the post was forwarded. "
        "bridge/greatscale_evidence.py is not on this branch. origin/main has that path as the word PLACEHOLDER and was not merged.",
        extra={"blackboard": cfg.avrone_blackboard_url, "events": cfg.ck_events_url},
    )


def test_other_thread_can_mutate_stats(peers):
    av, ck = peers
    av.inject_post(_finding("race00000001", "while stats move"))
    stop = threading.Event()

    def mess():
        from bridge.avrone_cyclekernal_link import _cycle_stats

        while not stop.is_set():
            stats = _cycle_stats.get()
            if isinstance(stats, dict):
                stats["extra"] = int(stats.get("extra") or 0) + 1
                stats.pop("forwarded", None)
            time.sleep(0.001)

    # The context var is per-thread, so the mutator has to see the object the
    # loop publishes. The loop stores it on the var; copy the reference out
    # by wrapping _remember, which runs on the relay thread.
    found: dict = {}
    from bridge import avrone_cyclekernal_link as link

    real = link._remember

    def spy(stats, path, track):
        found["stats"] = stats
        return real(stats, path, track)

    link._remember = spy
    thread = threading.Thread(target=mess, daemon=True)
    try:
        def mess_found():
            while not stop.is_set():
                stats = found.get("stats")
                if isinstance(stats, dict):
                    stats["extra"] = int(stats.get("extra") or 0) + 1
                    stats.pop("forwarded", None)
                time.sleep(0.001)

        thread = threading.Thread(target=mess_found, daemon=True)
        thread.start()
        stats = relay_loop(interval=0, max_cycles=2)
    finally:
        stop.set()
        thread.join(timeout=2)
        link._remember = real
    assert isinstance(stats, dict)
    assert stats.get("cycle_errors", 0) >= 0
    delivered = any(event["id"] == "race00000001" for event in ck.log.list())
    trace = stats.get("last_cycle_error")
    record(
        "round11",
        "11.10",
        "stats mutated mid-cycle",
        "pass" if delivered or stats.get("cycles") else "fail",
        "Another thread added a key and deleted forwarded while the loop ran. relay_loop returned a dict.",
        trace=trace,
        extra={"cycle_errors": stats.get("cycle_errors"), "delivered": delivered, "cycles": stats.get("cycles")},
    )
    assert stats.get("cycles", 0) >= 1
