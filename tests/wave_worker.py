"""Process entry for the two-relay state-file case. Must stay importable."""
from __future__ import annotations

import os
import traceback


def run_relay(env: dict) -> dict:
    os.environ.update(env)
    try:
        from bridge.avrone_cyclekernal_link import relay_loop

        stats = relay_loop(interval=0, max_cycles=1)
        return {
            "ok": True,
            "forwarded": stats.get("forwarded"),
            "state_errors": stats.get("state_errors"),
            "cycles": stats.get("cycles"),
            "trace": None,
        }
    except Exception:
        return {"ok": False, "trace": traceback.format_exc(), "forwarded": None, "state_errors": None, "cycles": None}


def entry(env: dict, box) -> None:
    box.put(run_relay(env))
