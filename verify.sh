#!/bin/sh
# Run the real Compose relay smoke test and the bounded fault/edge drill.
set -eu
cd "$(dirname "$0")"

FUSION_TOKEN="${FUSION_TOKEN:-fusion-test-token}"
export FUSION_TOKEN

if command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  echo "DOCKER: available — validating and starting the Compose peer stack"
  compose() {
    docker compose -f docker-compose.hardened.yml "$@"
  }
  cleanup() {
    compose down --volumes --remove-orphans >/dev/null 2>&1 || true
  }
  trap cleanup EXIT HUP INT TERM

  compose config --quiet
  compose build avrone cognitive-bridge relay test-runner
  compose up -d avrone cognitive-bridge toxiproxy relay

  echo "COMPOSE SMOKE: authenticated Avrone blackboard -> live relay -> CycleKernal event log"
  compose run --rm --no-deps test-runner python -m bridge.compose_smoke

  echo "FAULT DRILL: running bounded peer, edge, watchdog and benchmark harnesses"
  compose run --rm --no-deps test-runner python -m bridge.watchdog -- python -m bridge.drill
  echo "VERIFY: Docker Compose smoke and fault drill passed"
  exit 0
fi

echo "DOCKER: unavailable — running the in-process mock fault drill only"
exec python3 -m bridge.watchdog -- python3 -m bridge.drill
