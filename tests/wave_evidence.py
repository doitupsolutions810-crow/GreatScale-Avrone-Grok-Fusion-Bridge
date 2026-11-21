"""Write round evidence with America/Detroit timestamps."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("America/Detroit")
ROOT = Path("artifacts/fusion-bridge")


def now() -> str:
    return datetime.now(ZONE).isoformat()


def record(
    round_name: str,
    case_id: str,
    title: str,
    result: str,
    detail: str,
    *,
    simulated: str | None = None,
    trace: str | None = None,
    extra: dict | None = None,
) -> dict:
    folder = ROOT / round_name
    folder.mkdir(parents=True, exist_ok=True)
    row = {
        "ts": now(),
        "case": case_id,
        "title": title,
        "result": result,
        "detail": detail,
        "simulated": simulated,
        "traceback": trace,
    }
    if extra:
        row["extra"] = extra
    (folder / f"{case_id}.json").write_text(json.dumps(row, indent=2) + "\n", encoding="utf-8")
    with (folder / "cases.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")
    if result != "pass" or trace or simulated:
        with (folder / "anomalies.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({
                "ts": row["ts"],
                "case": case_id,
                "result": result,
                "detail": detail,
                "simulated": simulated,
                "traceback": trace,
            }) + "\n")
    return row
