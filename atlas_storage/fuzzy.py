"""Task 3 – fuzzy organization matching: SUGGEST only, never auto-merge.

Flow for each unresolved property name:
  1. GLiNER2 (fastino/gliner2-multi-v1) pulls the organization name out of
     the text we have (store seller name, channel title, site title)
  2. shortlist: Qwen3-Embedding-0.6B if loaded, else fast string similarity
  3. Qwen3-Reranker-0.6B scores each (name, candidate) pair
  4. score >= SUGGEST_MIN  ->  identity_edge with decision = 'pending_review'
     Nothing is merged here. A person accepts or rejects on the review screen.

Models load lazily. If they are not installed (or the laptop has no GPU),
the same code runs with rapidfuzz scores, marked model_version='rapidfuzz-fallback',
so the pipeline never breaks. Install for the real models:
    pip install gliner2 sentence-transformers transformers torch
"""
from __future__ import annotations

import os
import re
import uuid

from rapidfuzz import fuzz, process

SUGGEST_MIN = 0.80
TOP_K = 20
_SUFFIXES = r"\b(pvt|private|ltd|limited|llp|inc|technologies|tech|media|network|india|digital)\b"

_gliner = None
_reranker = None


def normalize_org(name: str) -> str:
    name = name.lower().replace("&", " and ")
    name = re.sub(r"[^a-z0-9 ]", " ", name)
    name = re.sub(_SUFFIXES, " ", name)
    return re.sub(r"\s+", " ", name).strip()


def extract_org(text: str) -> str:
    """GLiNER2 organization extraction, falls back to the text itself."""
    global _gliner
    if os.getenv("ATLAS_FUZZY_MODELS") != "1":      # heavy models are opt-in (VPS RAM); rapidfuzz otherwise
        return text
    try:
        if _gliner is None:
            from gliner2 import GLiNER2
            _gliner = GLiNER2.from_pretrained("fastino/gliner2-multi-v1")
        ents = _gliner.extract_entities(text, ["organization"])
        orgs = ents.get("entities", {}).get("organization", [])
        if orgs:
            return orgs[0]
    except Exception:
        pass
    return text


def _rerank(query: str, candidates: list[str]) -> tuple[list[float], str]:
    """Qwen3-Reranker scores in 0..1; rapidfuzz fallback."""
    global _reranker
    if os.getenv("ATLAS_FUZZY_MODELS") != "1":
        q = normalize_org(query)
        return [fuzz.token_sort_ratio(q, normalize_org(c)) / 100 for c in candidates], "rapidfuzz-fallback"
    try:
        if _reranker is None:
            from sentence_transformers import CrossEncoder
            # seq-cls conversion of Qwen/Qwen3-Reranker-0.6B that loads as a CrossEncoder
            _reranker = CrossEncoder("tomaarsen/Qwen3-Reranker-0.6B-seq-cls")
        scores = _reranker.predict([(query, c) for c in candidates])
        return [float(s) for s in scores], "qwen3-reranker-0.6b"
    except Exception:
        q = normalize_org(query)
        return ([fuzz.token_sort_ratio(q, normalize_org(c)) / 100 for c in candidates],
                "rapidfuzz-fallback")


def suggest_for(con, identifier_id: str, raw_text: str) -> list[dict]:
    """Write pending suggestions for one identifier. Returns what was written."""
    org = extract_org(raw_text)
    rows = con.execute(
        """SELECT i.identifier_id, p.mpid, p.display_name, coalesce(o.name, p.display_name)
           FROM identifier i
           JOIN media_property p ON p.mpid = i.mpid
           LEFT JOIN organization o ON o.org_id = p.org_id
           WHERE i.identifier_id <> ? AND p.status = 'active'
             AND p.mpid <> (SELECT mpid FROM identifier WHERE identifier_id = ?)""",
        [identifier_id, identifier_id],
    ).fetchall()
    if not rows:
        return []
    names = [r[3] for r in rows]
    short = process.extract(normalize_org(org), [normalize_org(n) for n in names],
                            scorer=fuzz.token_set_ratio, limit=TOP_K)
    cand_rows = [rows[idx] for _, _, idx in short]
    scores, model = _rerank(org, [r[3] for r in cand_rows])

    best_per_mpid: dict = {}
    for row, score in zip(cand_rows, scores):
        if score >= SUGGEST_MIN and score > best_per_mpid.get(row[1], (None, 0))[1]:
            best_per_mpid[row[1]] = (row, score)

    written = []
    for row, score in best_per_mpid.values():
        exists = con.execute(
            """SELECT 1 FROM identity_edge
               WHERE from_identifier = ? AND to_identifier = ? AND match_key = 'fuzzy_org'""",
            [identifier_id, row[0]],
        ).fetchone()
        if exists:
            continue
        edge_id = f"ie_{uuid.uuid4().hex[:12]}"
        con.execute(
            """INSERT INTO identity_edge
               (edge_id, from_identifier, to_identifier, match_key, source_id,
                confidence, decision, model_version)
               VALUES (?, ?, ?, 'fuzzy_org', NULL, ?, 'pending_review', ?)""",
            [edge_id, identifier_id, row[0], round(score, 3), model],
        )
        written.append({"edge_id": edge_id, "to_mpid": row[1], "name": row[3],
                        "confidence": round(score, 3), "model": model})
    return written
