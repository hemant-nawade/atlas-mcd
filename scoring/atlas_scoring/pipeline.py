"""End to end: read schema v1 -> channel models -> grading -> write snapshot.scores_json."""
from __future__ import annotations

import csv
import time
from datetime import datetime, timezone
from pathlib import Path

import duckdb

from . import contract
from .channels import score_function
from .features import load_features
from .grading import Graded, grade


def connect(path: str, read_only: bool = False):
    con = duckdb.connect(str(path), read_only=read_only)
    con.execute("SET TimeZone='UTC'")
    return con


def iso_week(ts: float | None = None) -> str:
    d = datetime.fromtimestamp(ts or time.time(), tz=timezone.utc)
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def compute(con, now: float | None = None, k: float | None = None) -> dict[str, Graded]:
    feats = load_features(con, now)
    raws = {m: score_function(f.channel)(f) for m, f in feats.items()}
    kwargs = {} if k is None else {"k": k}
    return grade(raws, {m: f.channel for m, f in feats.items()}, **kwargs)


def vector(g: Graded, per_score_confidence: bool = False) -> dict:
    v = dict(g.scores)
    v["confidence"] = g.confidence
    v["model_version"] = g.model_version
    if per_score_confidence:
        v["score_confidence"] = g.conf
    return v


def write_scores(con, graded: dict[str, Graded], week: str, create_missing: bool = False,
                 per_score_confidence: bool = False) -> dict:
    existing = {m: sid for m, sid in con.execute(
        "SELECT mpid, snapshot_id FROM snapshot WHERE snapshot_week = ? AND kind = 'weekly'", [week]).fetchall()}
    extra = ("score_confidence",) if per_score_confidence else ()
    updated = created = skipped = 0
    for m, g in graded.items():
        payload = contract.dumps(contract.validate(vector(g, per_score_confidence), allow_extra=extra))
        if m in existing:
            con.execute("UPDATE snapshot SET scores_json = ? WHERE snapshot_id = ?", [payload, existing[m]])
            updated += 1
        elif create_missing:
            sid = f"snap_{week.replace('-', '').lower()}_{m}"
            con.execute(
                "INSERT INTO snapshot (snapshot_id, mpid, snapshot_week, as_of, kind, state_json, scores_json) "
                "VALUES (?, ?, ?, now(), 'weekly', '{}', ?)", [sid, m, week, payload])
            created += 1
        else:
            skipped += 1
    return {"week": week, "updated": updated, "created": created, "skipped_no_snapshot_row": skipped}


def export_csv(graded: dict[str, Graded], path: str, per_score_confidence: bool = True):
    from .contract import SCORE_KEYS
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="") as fh:
        w = csv.writer(fh)
        head = ["mpid", "channel"] + SCORE_KEYS + ["confidence", "model_version"]
        if per_score_confidence:
            head += [f"conf_{s}" for s in SCORE_KEYS]
        w.writerow(head)
        for g in graded.values():
            row = [g.mpid, g.channel] + [g.scores[s] for s in SCORE_KEYS] + [g.confidence, g.model_version]
            if per_score_confidence:
                row += [g.conf[s] for s in SCORE_KEYS]
            w.writerow(row)


def run(db: str, week: str | None = None, create_missing: bool = False, per_score_confidence: bool = False,
        csv_path: str | None = None, k: float | None = None) -> tuple[dict[str, Graded], dict]:
    con = connect(db)
    try:
        graded = compute(con, k=k)
        week = week or iso_week()
        report = write_scores(con, graded, week, create_missing, per_score_confidence)
        if csv_path:
            export_csv(graded, csv_path)
        return graded, report
    finally:
        con.close()
