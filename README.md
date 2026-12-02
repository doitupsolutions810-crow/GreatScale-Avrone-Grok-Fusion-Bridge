# GreatScale Avrone Grok Fusion Bridge

Relay between Avrone's blackboard on port **8710** and CycleKernal's CognitiveBridge on port **8090**. Port 8080 is CycleKernal's frontend container, not Avrone.

Avrone speaks `GET/POST /api/blackboard`, `GET /api/status`, and `X-Admin-Token`. It has no `/health`. CycleKernal speaks `POST /v1/events` and `GET /health`. Bodies over 4096 bytes are rejected with 413 before auth. Posts send `Idempotency-Key`.

```bash
./verify.sh
```

When Docker is available, `verify.sh` validates Compose configuration, builds and starts the Avrone and CycleKernal contract-peer containers plus the relay, and runs `bridge.compose_smoke` across the Compose network. The smoke performs an authenticated blackboard write, verifies idempotent replay, and confirms the relay delivered the event into the CycleKernal event log. It then runs the separate fault/edge/watchdog drill.

The fault drill intentionally uses in-process fault peers for partition, DNS, delay, volume, restart and edge-case scenarios. Those scenarios are labelled as mocks in `ROUND6_SUMMARY.md`; the Compose smoke is the container-to-container test. The Compose peers are test harnesses, not production Avrone or CycleKernal services. Without Docker, only the in-process mock drill runs.

The Compose default `FUSION_TOKEN` is a test-only value. Set it explicitly for non-CI environments and never reuse the test token as a production credential.

Do not run two relays against one blackboard. The process entrypoint takes `FUSION_RELAY_LOCK`.
