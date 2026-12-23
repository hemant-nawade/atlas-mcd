"""Brand safety -> quality_signal('brand_safety'). Backends are pluggable.

KeywordBackend  : tiny rule-based placeholder so the pipeline runs anywhere (modeled, low trust).
Qwen3GuardBackend: STUB. Fill in once the model is available; keep the same classify() interface.
The signal written is the SHARE of sampled texts judged safe (0..1), is_measured=False (modeled).
"""
from __future__ import annotations

import time
import uuid

UNSAFE_WORDS = {"porn", "xxx", "casino", "betting", "gambling", "terror", "killing", "murder", "piracy",
                "torrent", "drugs", "weapon", "hate"}
CONTROVERSIAL_WORDS = {"scam", "fraud", "violence", "riot", "war", "protest", "abuse"}


class KeywordBackend:
    model_version = "keyword-rules-v0"

    def classify(self, text: str) -> str:
        t = text.lower()
        if any(w in t for w in UNSAFE_WORDS):
            return "unsafe"
        if any(w in t for w in CONTROVERSIAL_WORDS):
            return "controversial"
        return "safe"


class Qwen3GuardBackend:
    """TODO: load Qwen3Guard (e.g. via transformers) and map its output to safe/controversial/unsafe."""
    model_version = "qwen3guard"

    def __init__(self, *a, **k):
        raise NotImplementedError("Qwen3Guard backend not wired yet. Use KeywordBackend until the model is available.")

    def classify(self, text: str) -> str:  # pragma: no cover
        raise NotImplementedError


def safe_share(texts, backend=None, controversial_weight: float = 0.5) -> float:
    """safe=1, controversial=controversial_weight, unsafe=0, averaged over texts."""
    backend = backend or KeywordBackend()
    if not texts:
        raise ValueError("no texts")
    pts = {"safe": 1.0, "controversial": controversial_weight, "unsafe": 0.0}
    return sum(pts[backend.classify(t)] for t in texts) / len(texts)


def write_brand_safety(con, mpid: str, texts, backend=None, source_id: str = "brand_safety") -> float:
    backend = backend or KeywordBackend()
    val = safe_share(texts, backend)
    con.execute(
        "INSERT INTO quality_signal (signal_id, mpid, signal_name, value, label, unit, is_measured, model_version, "
        "source_id, observed_at) VALUES (?, ?, 'brand_safety', ?, ?, 'ratio', FALSE, ?, ?, now())",
        [f"qs_{uuid.uuid4().hex[:12]}", mpid, val, "safe" if val >= 0.8 else "review", backend.model_version, None])
    return val
