"""python -m atlas <command>

  init                      create data folders + DuckDB (schema v1 + patch) + source registry
  collect [--source ...]    run connectors (default: every 'use' source, in dependency order)
  load [--rebuild]          silver -> schema v1 tables, MPID resolution
  snapshot [--week W]       weekly snapshot + scores (Sharvani) + movement events
  run                       collect + load + snapshot (the daily job)
  status                    sources, secrets, last runs, properties per channel
  serve [--port 8000]       API + trading-terminal frontend
  demo                      offline demo data (no internet) to try the frontend
  memory [--week W] [--search Q]   (re)build / search the semantic memory (layer 6)
  ask "question"            query agent / RAG over snapshots (layer 7), answers cite snapshot IDs
  simulate MPID:BUDGET ...  Mesa simulation of a media plan (layer 8)
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys

from . import channels, db, registry, settings
from .seeds import Seeds


def cmd_init(a):
    settings.ensure_dirs()
    con = db.connect()
    created = db.init(con)
    print(f"DuckDB: {settings.DB_PATH} ({'created' if created else 'exists'})")
    print(f"Data folders under {settings.DATA}")


CADENCE_HOURS = {"hourly": 0.8, "daily": 20, "weekly": 6.5 * 24, "monthly": 27 * 24, "on_change": 0}


def last_ok_runs() -> dict:
    from datetime import datetime

    log, out = settings.LOGS / "calls.jsonl", {}
    if log.exists():
        for line in log.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            if r["status"] == "ok":
                out[r["source_id"]] = datetime.fromisoformat(r["finished_at"])
    return out


def cmd_collect(a):
    from datetime import datetime, timezone

    from .connectors import BY_ID, ORDER

    settings.ensure_dirs()
    last = last_ok_runs()
    seeds = Seeds.load()
    chosen = [BY_ID[s] for s in a.source] if a.source else ORDER
    out = []
    for C in chosen:
        meta = registry.get(C.source_id)
        if meta["status"] in ("blocked", "paid", "legal_review"):
            print(f"- {C.source_id:18s} skipped: status {meta['status']}")
            continue
        if meta["status"] == "prototype" and not a.allow_prototype and not a.source:
            print(f"- {C.source_id:18s} skipped: prototype only (use --allow-prototype)")
            continue
        if C.source_id == "playwright_audit" and not a.source and not a.with_audit:
            print(f"- {C.source_id:18s} skipped: run with --with-audit (needs playwright)")
            continue
        due_h = CADENCE_HOURS.get(meta["cadence"], 0)
        if not a.force and not a.source and C.source_id in last and due_h:
            age = (datetime.now(timezone.utc) - last[C.source_id]).total_seconds() / 3600
            if age < due_h:
                print(f"- {C.source_id:18s} not due ({meta['cadence']}, last ok {age:.0f}h ago; --force to run)")
                continue
        missing = [n for n in meta["needs"] if not settings.secret(n)]
        if missing:
            print(f"- {C.source_id:18s} skipped: set {', '.join(missing)} in .env")
            continue
        print(f"> {C.source_id:18s} running ...", flush=True)
        res = C(limit=a.limit).run(seeds)
        if C.source_id in ("tranco",):          # discovery changes the seed set for later connectors
            seeds = Seeds.load()
        out.append(res)
        print(f"  {res['status']:16s} {res['seconds']:7.1f}s  calls {res['calls']:5d}  failed {res['failed']:3d}  "
              f"rows {json.dumps(res['rows'])}" + (f"\n  ! {res['error']}" if res["error"] else ""), flush=True)
    return out


def cmd_load(a):
    if a.rebuild and settings.DB_PATH.exists():
        settings.DB_PATH.unlink()
        print("rebuilding DuckDB from every silver file")
    con = db.connect()
    db.init(con)
    from . import load

    print(json.dumps(load.run(con), indent=2, default=str))


def cmd_snapshot(a):
    con = db.connect()
    db.init(con)
    from . import snapshot

    print(json.dumps(snapshot.run(con, week=a.week), indent=2, default=str))


def cmd_publish(a):
    path, bad = db.publish(force=getattr(a, "force_publish", False))
    print(f"published read copy: {path}" + (f"  (link problems: {bad})" if bad else "  (integrity ok)"))


def cmd_run(a):
    cmd_collect(a)
    a.rebuild = False
    cmd_load(a)
    cmd_snapshot(a)
    cmd_publish(a)


def cmd_status(a):
    from .connectors import BY_ID

    print(f"data: {settings.DATA}\ndb:   {settings.DB_PATH}\n\nSOURCES")
    for s in registry.SOURCES:
        miss = [n for n in s["needs"] if not settings.secret(n)]
        flag = "needs " + ",".join(miss) if miss else "ready"
        if s["source_id"] not in BY_ID:
            flag = "not built (blocked/paid/legal)" if s["status"] != "use" else "V1: connector not built yet"
        print(f"  {s['source_id']:24s} {s['status']:12s} {s['access_code']}  {s['cadence']:9s} {s['owner']:7s} {flag}")
    log = settings.LOGS / "calls.jsonl"
    if log.exists():
        last = {}
        for line in log.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            last[r["source_id"]] = r
        print("\nLAST RUNS")
        for sid, r in last.items():
            print(f"  {sid:18s} {r['finished_at']}  {r['status']:14s} calls {r['calls']:5d} failed {r['failed']:3d} "
                  f"403 {r['http_403']:3d}")
    if settings.DB_PATH.exists():
        con = db.connect(path=db.read_path(), read_only=True)
        print("\nPROPERTIES PER CHANNEL")
        for ch, n in con.execute("SELECT channel, count(*) FROM media_property WHERE status='active' "
                                 "GROUP BY 1 ORDER BY 1").fetchall():
            print(f"  {channels.NUMBER.get(ch, '?'):>2}. {channels.LABEL.get(ch, ch):24s} {n}")


def cmd_serve(a):
    import os

    import uvicorn

    if a.demo:
        os.environ["ATLAS_DATA_DIR"] = str(settings.ROOT / "data_demo")
        os.environ["ATLAS_DB"] = str(settings.ROOT / "data_demo" / "atlas.duckdb")
    print(f"Atlas terminal: http://{a.host}:{a.port}   (database: {os.getenv('ATLAS_DB') or settings.DB_PATH})")
    uvicorn.run("api.server:app", host=a.host, port=a.port, reload=False)


def cmd_demo(a):
    from . import demo

    print(json.dumps(demo.build(weeks=a.weeks), indent=2, default=str))


def cmd_memory(a):
    from . import memory, snapshot

    con = db.connect()
    db.init(con)
    if a.search:
        for h in memory.search(con, a.search, k=a.k, week=a.week):
            print(f"{h['score']:.3f}  {h['snapshot_id']}  {h['text'][:160]}")
        return
    weeks = [a.week] if a.week else [r[0] for r in con.execute(
        "SELECT DISTINCT snapshot_week FROM snapshot ORDER BY 1").fetchall()]
    for w in weeks:
        print(json.dumps(memory.index_week(con, w)))


def cmd_ask(a):
    from . import agent

    con = db.connect(path=db.read_path(), read_only=True)
    res = agent.answer(con, " ".join(a.question))
    print(res["answer"])
    print(f"\n[{res['method']}] citations: {', '.join(res['citations']) or '-'}")


def cmd_simulate(a):
    from . import simulate

    plan = []
    for item in a.plan:
        parts = item.split(":")
        if len(parts) != 3:
            sys.exit("plan items must be MPID:BUDGET_INR:CPM_INR (real CPM from the rate card)")
        plan.append({"mpid": parts[0], "budget_inr": float(parts[1]), "cpm_inr": float(parts[2])})
    con = db.connect(path=db.read_path(), read_only=True)
    print(json.dumps(simulate.run(con, plan, days=a.days, people=a.agents, conversion_rate=a.conversion_rate),
                     indent=2, default=str))


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):      # Windows consoles (cp1252) must not crash on Hindi names
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    ap = argparse.ArgumentParser(prog="atlas", description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    for name in ("collect", "run"):
        p = sub.add_parser(name)
        p.add_argument("--source", nargs="*", help="source ids, e.g. tranco ads_txt apple")
        p.add_argument("--limit", type=int, default=None, help="max items per connector (for a quick test)")
        p.add_argument("--allow-prototype", action="store_true")
        p.add_argument("--with-audit", action="store_true", help="include the Playwright layout audit")
        p.add_argument("--force", action="store_true", help="run sources even if not due by cadence")
        if name == "run":
            p.add_argument("--week", default=None)
    p = sub.add_parser("load")
    p.add_argument("--rebuild", action="store_true")
    p = sub.add_parser("snapshot")
    p.add_argument("--week", default=None, help="e.g. 2026-W51 (default: this ISO week)")
    p = sub.add_parser("publish")
    p.add_argument("--force-publish", action="store_true")
    sub.add_parser("status")
    p = sub.add_parser("serve")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--demo", action="store_true", help="serve the synthetic demo database")
    p = sub.add_parser("demo")
    p.add_argument("--weeks", type=int, default=4)
    p = sub.add_parser("memory")
    p.add_argument("--week", default=None)
    p.add_argument("--search", default=None)
    p.add_argument("--k", type=int, default=8)
    p = sub.add_parser("ask")
    p.add_argument("question", nargs="+")
    p = sub.add_parser("simulate")
    p.add_argument("plan", nargs="+", help="MPID:BUDGET_INR:CPM_INR, e.g. mp_ab12:200000:80")
    p.add_argument("--conversion-rate", type=float, required=True,
                   help="client's real conversions per noticed impression, e.g. 0.002")
    p.add_argument("--days", type=int, default=14)
    p.add_argument("--agents", type=int, default=4000)
    a = ap.parse_args(argv)
    {"init": cmd_init, "collect": cmd_collect, "load": cmd_load, "snapshot": cmd_snapshot, "run": cmd_run,
     "status": cmd_status, "serve": cmd_serve, "demo": cmd_demo, "memory": cmd_memory, "ask": cmd_ask,
     "simulate": cmd_simulate, "publish": cmd_publish}[a.cmd](a)


if __name__ == "__main__":
    main()
