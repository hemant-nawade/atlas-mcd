"""The frozen score vector contract for snapshot.scores_json.

{reach, attention, quality, monetization, intent, freshness, confidence, model_version}
Scores are numbers 0-100 (1 decimal) or null = "no data" (V1). confidence is 0-1. model_version is a string.
"""
from __future__ import annotations

import json

SCORE_KEYS = ["reach", "attention", "quality", "monetization", "intent", "freshness"]
CONTRACT_KEYS = SCORE_KEYS + ["confidence", "model_version"]


def validate(vec: dict, allow_extra: tuple[str, ...] = ()) -> dict:
    """Raise ValueError if vec does not match the contract. Returns vec."""
    if not isinstance(vec, dict):
        raise ValueError("scores_json must be an object")
    missing = [k for k in CONTRACT_KEYS if k not in vec]
    extra = [k for k in vec if k not in CONTRACT_KEYS and k not in allow_extra]
    if missing or extra:
        raise ValueError(f"contract mismatch: missing={missing} extra={extra}")
    for k in SCORE_KEYS:
        v = vec[k]
        if v is None:
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not (0 <= v <= 100):
            raise ValueError(f"{k} must be null or a number in 0..100, got {v!r}")
    c = vec["confidence"]
    if isinstance(c, bool) or not isinstance(c, (int, float)) or not (0 <= c <= 1):
        raise ValueError(f"confidence must be in 0..1, got {c!r}")
    if not isinstance(vec["model_version"], str) or not vec["model_version"]:
        raise ValueError("model_version must be a non-empty string")
    return vec


def dumps(vec: dict) -> str:
    return json.dumps(vec, separators=(",", ":"), ensure_ascii=False)
