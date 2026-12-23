"""python -m atlas_scoring <command>"""
from __future__ import annotations

import argparse
import json

from . import contract
from .pipeline import compute, connect, export_csv, iso_week, run
from .sample_data import make_sample


def _print_rows(graded, top=5):
    from collections import defaultdict
    by = defaultdict(list)
    for g in graded.values():
        by[g.channel].append(g)
    for ch, lst in by.items():
        lst.sort(key=lambda g: -(g.scores["reach"] + g.scores["monetization"]))
        print(f"\n== {ch}  ({len(lst)} properties)")
        for g in lst[:top]:
            s = g.scores
            print(f"  {g.mpid}  R{s['reach']:5.1f} A{s['attention']:5.1f} Q{s['quality']:5.1f} "
                  f"M{s['monetization']:5.1f} I{s['intent']:5.1f} F{s['freshness']:5.1f}  conf {g.confidence:.2f}")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="atlas_scoring", description="Atlas layer 4+5 scoring")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("make-sample", help="build a synthetic ~500 property DuckDB in schema v1")
    p.add_argument("--db", default="data/sample_atlas.duckdb")
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--per-channel", type=int, default=50)

    p = sub.add_parser("score", help="score every property and write snapshot.scores_json")
    p.add_argument("--db", required=True)
    p.add_argument("--week", default=None, help="e.g. 2026-W51 (default: current ISO week)")
    p.add_argument("--create-missing", action="store_true", help="create snapshot rows if Arya has not (sample only)")
    p.add_argument("--per-score-confidence", action="store_true", help="add optional score_confidence key")
    p.add_argument("--csv", default=None)
    p.add_argument("--k", type=float, default=None, help="calibration shrinkage K (default from config)")
    p.add_argument("--top", type=int, default=5)

    p = sub.add_parser("explain", help="show inputs and percentile steps behind one MPID's scores")
    p.add_argument("--db", required=True)
    p.add_argument("mpid")

    p = sub.add_parser("validate", help="check every snapshot.scores_json against the contract")
    p.add_argument("--db", required=True)
    p.add_argument("--allow-score-confidence", action="store_true")

    p = sub.add_parser("priors", help="train baseline CTR/bid priors (synthetic demo or a CSV)")
    p.add_argument("--csv", default=None)
    p.add_argument("--dataset", default="synthetic", help="criteo|ipinyou|yoyi|avazu|ali_ccp|synthetic")
    p.add_argument("--out", default="out/priors_v0.json")

    p = sub.add_parser("demo", help="make-sample + score + print top properties per channel")
    p.add_argument("--db", default="data/sample_atlas.duckdb")

    a = ap.parse_args(argv)
    if a.cmd == "make-sample":
        print(json.dumps(make_sample(a.db, a.seed, a.per_channel), indent=2))
    elif a.cmd == "score":
        graded, rep = run(a.db, a.week, a.create_missing, a.per_score_confidence, a.csv, a.k)
        print(json.dumps(rep)); _print_rows(graded, a.top)
    elif a.cmd == "demo":
        print(json.dumps(make_sample(a.db), indent=2))
        graded, rep = run(a.db, csv_path="out/sample_scores.csv")
        print(json.dumps(rep)); _print_rows(graded)
        print("\nWrote out/sample_scores.csv. Try: python -m atlas_scoring explain --db %s mp_010000" % a.db)
    elif a.cmd == "explain":
        con = connect(a.db, read_only=True)
        g = compute(con).get(a.mpid)
        con.close()
        if not g:
            raise SystemExit(f"{a.mpid} not found")
        print(json.dumps({"mpid": g.mpid, "channel": g.channel, "scores": g.scores,
                          "confidence_per_score": g.conf, "confidence": g.confidence,
                          "model_version": g.model_version, "why": g.why}, indent=2, default=str))
    elif a.cmd == "validate":
        con = connect(a.db, read_only=True)
        rows = con.execute("SELECT mpid, CAST(scores_json AS VARCHAR) FROM snapshot").fetchall()
        con.close()
        bad = 0
        shown = 0
        extra = ("score_confidence",) if a.allow_score_confidence else ()
        for m, s in rows:
            if s is None:
                bad += 1
                if shown < 10:
                    shown += 1; print(m, "scores_json is NULL (run the score command first)")
                continue
            try:
                contract.validate(json.loads(s), allow_extra=extra)
            except ValueError as e:
                bad += 1
                if shown < 10:
                    shown += 1; print(m, e)
        print(f"{len(rows) - bad}/{len(rows)} valid")
        raise SystemExit(1 if bad else 0)
    elif a.cmd == "priors":
        from . import priors
        df = priors.load_ctr_csv(a.csv) if a.csv else priors.make_synthetic_ctr()
        out = priors.train_priors(df, a.dataset if a.csv else "synthetic")
        priors.save_priors(out, a.out)
        print(f"saved {a.out}  research_only={out['research_only']}  segments={len(out['ctr_by_segment'])}")
