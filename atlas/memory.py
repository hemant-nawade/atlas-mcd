"""Layer 6: Semantic memory over snapshots (vector store in DuckDB).

Architecture box "Semantic Memory (Mem0 / Memora + Vector DB)". The vector store lives in the same DuckDB file
(table memory_chunk, cosine similarity in SQL), so there is no extra service to run. Every chunk carries the
snapshot_id it was written from: memory never holds a fact that cannot be traced back to a snapshot.

Embedders (Model Stack 2.6), chosen by ATLAS_EMBED_MODEL:
  unset / "hashing"              -> char n-gram hashing vectors (scikit-learn, CPU, no download, works for Hindi)
  any sentence-transformers id   -> e.g. Qwen/Qwen3-Embedding-0.6B (bulk pick) or BAAI/bge-m3; needs
                                    `pip install sentence-transformers` and ~2 GB RAM
Mem0 / Memora can sit on top later (they need an LLM for memory extraction); this table is their system of record.
"""
from __future__ import annotations

import hashlib
import os
from functools import lru_cache

from . import context

DDL = """
CREATE TABLE IF NOT EXISTS memory_chunk (
    chunk_id      VARCHAR PRIMARY KEY,
    mpid          VARCHAR,
    snapshot_id   VARCHAR,
    snapshot_week VARCHAR,
    kind          VARCHAR,          -- profile | event
    text          VARCHAR,
    embed_model   VARCHAR,
    embedding     FLOAT[],
    created_at    TIMESTAMPTZ DEFAULT current_timestamp
);
CREATE INDEX IF NOT EXISTS memory_chunk_week ON memory_chunk (snapshot_week);
"""
HASH_DIM = 1024


def ensure(con):
    con.execute(DDL)


class Embedder:
    def __init__(self, model: str | None = None):
        self.name = (model or os.getenv("ATLAS_EMBED_MODEL") or "hashing").strip()
        self._st = None
        if self.name != "hashing":
            try:
                from sentence_transformers import SentenceTransformer

                self._st = SentenceTransformer(self.name, device="cpu")
            except Exception as e:  # missing package, no RAM, no network: fall back, never crash the pipeline
                print(f"[memory] could not load {self.name} ({type(e).__name__}); using hashing embedder")
                self.name = "hashing"
        if self.name == "hashing":
            from sklearn.feature_extraction.text import HashingVectorizer

            self._hv = HashingVectorizer(analyzer="char_wb", ngram_range=(3, 5), n_features=HASH_DIM,
                                         alternate_sign=False, norm="l2", lowercase=True)
        self.model_id = f"hashing-char35-{HASH_DIM}" if self.name == "hashing" else self.name

    def encode(self, texts: list[str], query: bool = False) -> list[list[float]]:
        if not texts:
            return []
        if self._st is not None:
            kw = {"prompt_name": "query"} if query and "query" in (getattr(self._st, "prompts", {}) or {}) else {}
            vecs = self._st.encode(texts, normalize_embeddings=True, batch_size=16, **kw)
            return [v.astype("float32").tolist() for v in vecs]
        return self._hv.transform(texts).toarray().astype("float32").tolist()


@lru_cache(maxsize=2)
def embedder(model: str | None = None) -> Embedder:
    return Embedder(model)


def _cid(*parts) -> str:
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:20]


def index_week(con, week: str, emb: Embedder | None = None) -> dict:
    """Writes one profile chunk per property and one chunk per movement event for the week (idempotent)."""
    ensure(con)
    emb = emb or embedder()
    rows = []
    for f in context.week_facts(con, week):
        rows.append((_cid(f["snapshot_id"], "profile"), f["mpid"], f["snapshot_id"], week, "profile",
                     context.to_text(f)))
        for i, e in enumerate(f["events"]):
            if e.get("type") == "property_born":
                continue
            rows.append((_cid(f["snapshot_id"], "event", str(i)), f["mpid"], f["snapshot_id"], week, "event",
                         f"{f['name']} ({f['channel_label']}), week {week}: {context.event_text(e)}."))
    vecs = []
    for i in range(0, len(rows), 256):
        vecs += emb.encode([r[5] for r in rows[i:i + 256]])
    con.execute("BEGIN")
    con.execute("DELETE FROM memory_chunk WHERE snapshot_week = ? AND embed_model = ?", [week, emb.model_id])
    con.executemany("INSERT INTO memory_chunk (chunk_id, mpid, snapshot_id, snapshot_week, kind, text, embed_model, "
                    "embedding) VALUES (?,?,?,?,?,?,?,?)",
                    [(_cid(r[0], emb.model_id), *r[1:], emb.model_id, v) for r, v in zip(rows, vecs)])
    con.execute("COMMIT")
    return {"week": week, "chunks": len(rows), "embed_model": emb.model_id}


def search(con, query: str, k: int = 8, week: str | None = None, mpid: str | None = None,
           kind: str | None = None, emb: Embedder | None = None) -> list[dict]:
    """Top-k chunks by cosine similarity. Defaults to the latest indexed week."""
    emb = emb or embedder()
    tables = {r[0] for r in con.execute("SELECT table_name FROM information_schema.tables").fetchall()}
    if "memory_chunk" not in tables:
        return []
    if week is None and mpid is None:
        r = con.execute("SELECT max(snapshot_week) FROM memory_chunk WHERE embed_model = ?", [emb.model_id]).fetchone()
        week = r[0] if r else None
    qv = emb.encode([query], query=True)[0]
    rows = con.execute(
        """SELECT chunk_id, mpid, snapshot_id, snapshot_week, kind, text,
                   list_cosine_similarity(embedding, ?::FLOAT[]) AS score
            FROM memory_chunk
            WHERE embed_model = ? AND (? IS NULL OR snapshot_week = ?) AND (? IS NULL OR mpid = ?)
              AND (? IS NULL OR kind = ?)
            ORDER BY score DESC NULLS LAST LIMIT ?""",
        [qv, emb.model_id, week, week, mpid, mpid, kind, kind, k]).fetchall()
    cols = ["chunk_id", "mpid", "snapshot_id", "week", "kind", "text", "score"]
    return [dict(zip(cols, r)) | {"score": round(float(r[6] or 0), 4)} for r in rows]
