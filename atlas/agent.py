"""Layer 7: Query Agent / RAG (answers cite snapshot IDs).

retrieve  -> semantic memory (atlas/memory.py) + fact sheets of properties named in the question
generate  -> an LLM, only if one is configured; otherwise an extractive answer built from the retrieved facts
verify    -> every snapshot ID the LLM cites must be one it was given; uncited or invented IDs fall back to
             the extractive answer, so the API never returns a claim it cannot trace

LLM (Model Stack 2.14): any OpenAI-compatible /chat/completions endpoint, set in .env:
  ATLAS_LLM_BASE_URL  e.g. http://localhost:11434/v1 (Ollama), http://gpu-box:8000/v1 (vLLM serving
                      Qwen/Qwen4-35B-A3B or Qwen/Qwen3.8-27B), https://api.groq.com/openai/v1
  ATLAS_LLM_MODEL     model name on that server
  ATLAS_LLM_API_KEY   if the server needs one
"""
from __future__ import annotations

import os
import re

import requests

from . import context, memory

SNAP_RE = re.compile(r"snap_[a-z0-9_]+")
SYSTEM = ("You are Atlas, a media-planning analyst for the Indian market. Answer ONLY from the CONTEXT facts. "
          "After every claim, cite the snapshot ID it came from in square brackets, e.g. [snap_2026w51_mp_ab12]. "
          "If the context does not contain the answer, say so plainly. Be brief: at most 8 lines. "
          "Scores are 0-100; confidence is 0-1.")


def llm_config() -> dict | None:
    base, model = os.getenv("ATLAS_LLM_BASE_URL"), os.getenv("ATLAS_LLM_MODEL")
    if not base or not model:
        return None
    return {"base": base.rstrip("/"), "model": model, "key": os.getenv("ATLAS_LLM_API_KEY") or None}


def call_llm(cfg: dict, question: str, ctx: str, timeout: float = 90) -> str:
    headers = {"Content-Type": "application/json"}
    if cfg["key"]:
        headers["Authorization"] = f"Bearer {cfg['key']}"
    r = requests.post(f"{cfg['base']}/chat/completions", headers=headers, timeout=timeout, json={
        "model": cfg["model"], "temperature": 0.1, "max_tokens": 600,
        "messages": [{"role": "system", "content": SYSTEM},
                     {"role": "user", "content": f"CONTEXT:\n{ctx}\n\nQUESTION: {question}"}]})
    r.raise_for_status()
    out = r.json()["choices"][0]["message"]["content"] or ""
    return re.sub(r"<think>.*?</think>", "", out, flags=re.S).strip()   # Qwen3 thinking blocks


def named_properties(con, question: str, limit: int = 3) -> list[str]:
    """MPIDs whose display name appears in the question (longest names first)."""
    ql = f" {question.lower()} "
    out = []
    for mpid, name in con.execute(
            "SELECT mpid, display_name FROM media_property WHERE status='active' AND length(display_name) >= 3 "
            "ORDER BY length(display_name) DESC").fetchall():
        n = name.lower()
        if re.search(r"(?<![a-z0-9])" + re.escape(n) + r"(?![a-z0-9])", ql):
            out.append(mpid)
            if len(out) >= limit:
                break
    return out


def retrieve(con, question: str, k: int = 8, min_rel: float = 0.6) -> list[dict]:
    """Fact sheets of properties named in the question, then memory hits scoring >= min_rel x the best hit."""
    items, named = [], set()
    named_mpids = named_properties(con, question)
    for mpid in named_mpids:
        f = context.facts(con, mpid)
        if f:
            items.append({"snapshot_id": f["snapshot_id"], "mpid": mpid, "kind": "facts",
                          "text": context.to_text(f), "score": 1.0})
            named.add(f["snapshot_id"])
    if named_mpids:   # the question is about these properties: add only their own memory (events)
        hits = [h for m in named_mpids for h in memory.search(con, question, k=k, mpid=m, kind="event")]
    else:
        hits = memory.search(con, question, k=k)
    top = max((h["score"] for h in hits), default=0)
    seen = set()
    for h in hits:
        if h["snapshot_id"] in named and h["kind"] == "profile":
            continue                                  # already in as a full fact sheet
        if h["score"] < min_rel * top or (h["snapshot_id"], h["kind"], h["text"]) in seen:
            continue
        seen.add((h["snapshot_id"], h["kind"], h["text"]))
        items.append(h)
    return items[:k + 3]


def answer(con, question: str, k: int = 8) -> dict:
    hits = retrieve(con, question, k)
    if not hits:
        return {"answer": "No snapshots are indexed yet: run `python -m atlas snapshot` first.", "citations": [],
                "method": "rag", "retrieved": []}
    allowed = {h["snapshot_id"] for h in hits}
    cfg = llm_config()
    if cfg:
        ctx = "\n".join(f"- [{h['snapshot_id']}] {h['text']}" for h in hits)
        try:
            text = call_llm(cfg, question, ctx)
            cited = [s for s in dict.fromkeys(SNAP_RE.findall(text))]
            bad = [s for s in cited if s not in allowed]
            if cited and not bad:
                return {"answer": text, "citations": cited, "method": f"rag+llm:{cfg['model']}",
                        "retrieved": [h["snapshot_id"] for h in hits]}
            note = "invented citations" if bad else "no citations"
        except Exception as e:
            note = f"LLM error {type(e).__name__}"
    else:
        note = None
    lines = [f"{i + 1}. {h['text']} [{h['snapshot_id']}]" for i, h in enumerate(hits[:5])]
    return {"answer": "Closest facts in Atlas memory:\n" + "\n".join(lines),
            "citations": list(dict.fromkeys(h["snapshot_id"] for h in hits[:5])),
            "method": "rag-extractive" + (f" (LLM answer rejected: {note})" if note else ""),
            "retrieved": [h["snapshot_id"] for h in hits]}
