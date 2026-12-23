"""Layer 5: grading engine. Percentile within channel, then calibrate across channels.

Volume scores (reach, attention, monetization):
    pct_in     = percentile of the channel driver inside its own channel
    pct_global = percentile of the SHARED-unit value across ALL channels pooled
    final      = w*pct_in + (1-w)*pct_global,   w = n / (n + K)
Small channel groups (n small) lean on the global scale; big groups lean on their own ranking.
Ratio scores (quality, intent, freshness) are already absolute 0..1, so final = 100 * value.
A score that cannot be computed is None ("no data") with confidence 0 (V1: no neutral 50).
If the shared unit is not measured (common is None) the in-channel percentile is used alone.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from . import config as C
from .channels import RawScores
from .contract import SCORE_KEYS

VOLUME = ("reach", "attention", "monetization")
RATIO = ("quality", "intent", "freshness")


def percentile_rank(values):
    """Mid-rank percentile 0..100 (ties share the average). None stays None. n=1 -> 50."""
    idx = [i for i, v in enumerate(values) if v is not None]
    out = [None] * len(values)
    if not idx:
        return out
    arr = np.array([values[i] for i in idx], dtype=float)
    srt = np.sort(arr)
    n = len(arr)
    lo = np.searchsorted(srt, arr, side="left")
    hi = np.searchsorted(srt, arr, side="right")
    pct = (lo + 0.5 * (hi - lo)) / n * 100.0
    for i, p in zip(idx, pct):
        out[i] = float(p)
    return out


@dataclass
class Graded:
    mpid: str
    channel: str
    scores: dict                      # six scores 0..100
    conf: dict                        # six confidences 0..1
    confidence: float                 # overall = mean of six
    model_version: str
    why: dict = field(default_factory=dict)


def grade(raws: dict[str, RawScores], channels: dict[str, str], k: float = C.K_SHRINK) -> dict[str, Graded]:
    mpids = list(raws)
    by_ch: dict[str, list[str]] = {}
    for m in mpids:
        by_ch.setdefault(channels[m], []).append(m)

    pct_in: dict[tuple, float | None] = {}
    pct_gl: dict[tuple, float | None] = {}
    group_n: dict[tuple, int] = {}
    for s in VOLUME:
        gl = percentile_rank([raws[m].common[s] for m in mpids])
        for m, g in zip(mpids, gl):
            pct_gl[(m, s)] = g
        for ch, members in by_ch.items():
            pi = percentile_rank([raws[m].raw[s] for m in members])
            n = sum(1 for p in pi if p is not None)
            for m, p in zip(members, pi):
                pct_in[(m, s)] = p
                group_n[(m, s)] = n

    out: dict[str, Graded] = {}
    for m in mpids:
        r, ch = raws[m], channels[m]
        scores, why = {}, {}
        for s in VOLUME:
            pi, pg, n = pct_in[(m, s)], pct_gl[(m, s)], group_n[(m, s)]
            if pi is None:
                scores[s] = None
                why[s] = {"note": "no data: no source measured an input for this score"}
            elif pg is None:
                scores[s] = pi
                why[s] = {"raw": r.raw[s], "pct_in_channel": round(pi, 1),
                          "note": "in-channel percentile only (no measured cross-channel unit yet)"}
            else:
                w = n / (n + k)
                scores[s] = w * pi + (1 - w) * pg
                why[s] = {"raw": r.raw[s], "common": r.common[s], "pct_in_channel": round(pi, 1),
                          "pct_global": round(pg, 1), "w_in_channel": round(w, 2)}
        for s in RATIO:
            v = r.ratio[s]
            scores[s] = None if v is None else 100.0 * v
            why[s] = {"value_0_1": None if v is None else round(v, 3)}
        scores = {s: None if scores[s] is None else round(max(0.0, min(100.0, scores[s])), 1) for s in SCORE_KEYS}
        conf = {s: 0.0 if scores[s] is None else round(max(0.0, min(1.0, r.conf[s])), 2) for s in SCORE_KEYS}
        out[m] = Graded(m, ch, scores, conf, round(sum(conf.values()) / len(conf), 2),
                        C.MODEL_VERSION[ch], {"scores": why, "detail": r.detail})
    return out
