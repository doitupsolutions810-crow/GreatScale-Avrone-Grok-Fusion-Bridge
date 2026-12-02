"""Smoke-test a real Compose-network relay path.

The Docker Compose peers are contract-faithful harness services, not the
production Avrone or CycleKernal deployments. This test proves container
networking, auth, idempotency and relay delivery between separate processes.
"""
from __future__ import annotations

import json
import os
import time
import uuid
import urllib.error
import urllib.request

TOKEN = os.environ.get("FUSION_TOKEN", "fusion-test-token")
AVRONE_BASE = os.environ.get("AVRONE_BASE", "http://avrone:8710").rstrip("/")
CK_BASE = os.environ.get("CK_BASE", "http://cognitive-bridge:8090").rstrip("/")
TIMEOUT = 3.0


def request(base: str, path: str, *, method: str = "GET",
            body: dict | None = None, idempotency_key: str | None = None) -> dict:
    data = json.dumps(body, separators=(",", ":")).encode("utf-8") if body is not None else None
    headers = {"X-Admin-Token": TOKEN}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:500]
        raise RuntimeError(f"{method} {base}{path} returned HTTP {exc.code}: {detail}") from exc
    try:
        result = json.loads(raw or b"{}")
    except (ValueError, TypeError) as exc:
        raise RuntimeError(f"{method} {base}{path} returned non-JSON") from exc
    if not isinstance(result, dict):
        raise RuntimeError(f"{method} {base}{path} returned a non-object JSON document")
    return result


def wait_for_health() -> None:
    deadline = time.monotonic() + 45
    last_error = "health endpoint not yet responding"
    while time.monotonic() < deadline:
        try:
            request(AVRONE_BASE, "/api/status")
            request(CK_BASE, "/health")
            return
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            time.sleep(0.5)
    raise RuntimeError(f"Compose peer health checks did not settle: {last_error}")


def main() -> int:
    wait_for_health()
    event_id = "compose-smoke-" + uuid.uuid4().hex[:16]
    idempotency_key = "compose-smoke-key-" + uuid.uuid4().hex
    body = {
        "id": event_id,
        "run_id": "compose-smoke",
        "agent": "integration-smoke",
        "role": "agent",
        "kind": "finding",
        "text": "Authenticated Compose relay delivery smoke test.",
        "refs": [],
        "ts": time.time(),
        "origin_node": "compose-smoke",
    }

    accepted = request(
        AVRONE_BASE, "/api/blackboard", method="POST",
        body=body, idempotency_key=idempotency_key,
    )
    if accepted.get("duplicate") is not False or accepted.get("id") != event_id:
        raise RuntimeError(f"initial Avrone blackboard write was not newly accepted: {accepted}")

    replay = request(
        AVRONE_BASE, "/api/blackboard", method="POST",
        body=body, idempotency_key=idempotency_key,
    )
    if replay.get("duplicate") is not True or replay.get("id") != event_id:
        raise RuntimeError(f"idempotent replay was not reported as a duplicate: {replay}")

    deadline = time.monotonic() + 35
    found = None
    while time.monotonic() < deadline:
        events = request(CK_BASE, "/v1/events").get("events", [])
        found = next(
            (event for event in events
             if isinstance(event, dict) and event.get("source") == "avrone"
             and event.get("id") == event_id),
            None,
        )
        if found:
            break
        time.sleep(0.5)

    if found is None:
        raise RuntimeError(
            f"relay did not deliver {event_id} from Avrone container to CycleKernal container"
        )
    payload = found.get("payload")
    if not isinstance(payload, dict) or payload.get("text") != body["text"]:
        raise RuntimeError(f"forwarded event payload did not match the source post: {found}")

    print(json.dumps({
        "status": "passed",
        "transport": "docker-compose-network",
        "source": "avrone",
        "destination": "cyclekernal",
        "event_id": event_id,
        "idempotent_replay": replay.get("duplicate"),
        "payload_verified": True,
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
