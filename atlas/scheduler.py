"""Daily scheduler for the VPS (Anuradha V1 task: scheduler + health summary).

    python -m atlas.scheduler            # runs forever: one full run per day at ATLAS_RUN_AT (IST)
    python -m atlas.scheduler --once     # one run now (same as the cron job)

Each run = collect (only sources that are due by cadence) -> load -> snapshot -> integrity check -> publish.
The dashboard keeps serving the last published copy the whole time. A failed run never publishes, so the
team always sees the last good data, and data/logs/scheduler.jsonl says what went wrong.
No extra package: plain Python, so it also works under cron or systemd without Docker.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from . import settings

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


def next_run(now: dt.datetime, at: str) -> dt.datetime:
    hh, mm = (int(x) for x in at.split(":"))
    t = now.astimezone(IST).replace(hour=hh, minute=mm, second=0, microsecond=0)
    return t if t > now.astimezone(IST) else t + dt.timedelta(days=1)


def run_once() -> dict:
    settings.ensure_dirs()
    started = time.time()
    args = [sys.executable, "-m", "atlas", "run"]
    if os.getenv("ATLAS_WITH_AUDIT") == "1":
        args.append("--with-audit")
    log = settings.LOGS / "daily.log"
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(f"\n===== {dt.datetime.now(IST).isoformat()} {' '.join(args[1:])}\n")
        fh.flush()
        code = subprocess.call(args, stdout=fh, stderr=subprocess.STDOUT, cwd=str(settings.ROOT))
    rec = {"at": dt.datetime.now(IST).isoformat(), "exit_code": code, "minutes": round((time.time() - started) / 60, 1),
           "published": code == 0, "log": str(log)}
    with open(settings.LOGS / "scheduler.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec) + "\n")
    return rec


def main(argv=None):
    ap = argparse.ArgumentParser(prog="atlas.scheduler")
    ap.add_argument("--once", action="store_true")
    a = ap.parse_args(argv)
    if a.once:
        rec = run_once()
        print(json.dumps(rec))
        sys.exit(rec["exit_code"])
    at = os.getenv("ATLAS_RUN_AT", "02:30")
    if os.getenv("ATLAS_RUN_ON_START") == "1" and not any(settings.DATA.glob("atlas_read_*.duckdb")):
        print("no published data yet -> first run now", flush=True)
        print(json.dumps(run_once()), flush=True)
    while True:
        nxt = next_run(dt.datetime.now(IST), at)
        print(f"next run {nxt.isoformat()}", flush=True)
        while dt.datetime.now(IST) < nxt:
            time.sleep(min(300, max(1, (nxt - dt.datetime.now(IST)).total_seconds())))
        print(json.dumps(run_once()), flush=True)


if __name__ == "__main__":
    main()
