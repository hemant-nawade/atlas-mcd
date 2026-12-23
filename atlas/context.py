"""Layer 7: Context Builder (facts per MPID).

Turns the latest (or a given week's) snapshot of a property into a compact, citable fact sheet. The query agent
(atlas/agent.py) and the semantic memory (atlas/memory.py) both read these fact sheets, so every sentence an
answer is built from traces back to one snapshot_id.
"""
from __future__ import annotations

import json

from . import channels as CH

SCORES = ["reach", "attention", "quality", "monetization", "intent", "freshness"]
INDEX_W = {"reach": .25, "attention": .2, "quality": .2, "monetization": .2, "intent": .1, "freshness": .05}
MIN_COVERAGE = 0.5      # share of index weight that must have real data before a property gets an index
TEXT_FIELDS = ("page_title", "page_description", "content_language")


def index_of(sc: dict | None) -> float | None:
    """Atlas Index over the scores that HAVE data (weights renormalised).
    V1: None ("not enough data") unless scores carrying at least MIN_COVERAGE of the index weight exist,
    so a property known only by its category cannot top the ranking."""
    if not sc:
        return None
    got = [(sc[k], w) for k, w in INDEX_W.items() if sc.get(k) is not None]
    if sum(w for _, w in got) < MIN_COVERAGE:
        return None
    return round(sum(v * w for v, w in got) / sum(w for _, w in got), 1)


def _j(s):
    if s is None:
        return None
    return json.loads(s) if isinstance(s, str) else s


def facts(con, mpid: str, week: str | None = None) -> dict | None:
    """Fact sheet for one MPID from its snapshot (latest weekly unless week is given)."""
    row = con.execute(
        """SELECT p.display_name, p.channel, p.property_type, CAST(p.attributes AS VARCHAR),
                  s.snapshot_id, s.snapshot_week, CAST(s.state_json AS VARCHAR), CAST(s.scores_json AS VARCHAR),
                  CAST(s.events_json AS VARCHAR)
           FROM media_property p JOIN snapshot s USING (mpid)
           WHERE p.mpid = ? AND s.kind = 'weekly' AND (? IS NULL OR s.snapshot_week = ?)
           ORDER BY s.snapshot_week DESC LIMIT 1""", [mpid, week, week]).fetchone()
    if not row:
        return None
    name, ch, ptype, attrs, sid, wk, st, sc, ev = row
    state, scores, events, attrs = _j(st) or {}, _j(sc) or {}, _j(ev) or [], _j(attrs) or {}
    texts = {}
    for f, v in con.execute(
            """SELECT field, arg_max(coalesce(value_text, CAST(value_json AS VARCHAR)), observed_at)
               FROM observation WHERE mpid = ? AND field IN (SELECT unnest(?)) GROUP BY 1""",
            [mpid, list(TEXT_FIELDS)]).fetchall():
        texts[f] = v
    metrics = {k: v.get("value") for k, v in (state.get("metrics") or {}).items()}
    quality = {k: (v.get("value") if v.get("value") is not None else v.get("label"))
               for k, v in (state.get("quality") or {}).items()}
    ad_systems = sorted({x.split("|")[0] for x in state.get("sellers", [])})
    return {
        "mpid": mpid, "name": name, "channel": ch, "channel_label": CH.LABEL.get(ch, ch), "type": ptype,
        "category": state.get("category") or attrs.get("category"), "snapshot_id": sid, "week": wk,
        "scores": {k: scores.get(k) for k in SCORES}, "confidence": scores.get("confidence"),
        "model_version": scores.get("model_version"), "index": index_of(scores),
        "metrics": metrics, "quality": quality, "seller_count": state.get("seller_count", 0),
        "direct_sellers": state.get("direct_sellers", 0), "ad_systems": ad_systems[:25],
        "tech": [t.split(":")[0] for t in state.get("tech", [])][:30], "advertisers": state.get("advertisers", 0),
        "identifiers": state.get("identifiers", [])[:12], "events": events, "text": texts,
    }


def _fmt(v):
    if isinstance(v, float):
        return f"{v:,.2f}".rstrip("0").rstrip(".") if abs(v) < 1000 else f"{v:,.0f}"
    return str(v)


def to_text(f: dict) -> str:
    """One paragraph per property, plain English, numbers with units. Used for embeddings and LLM context."""
    s = f["scores"]
    art = "an" if f["channel_label"][:1].lower() in "aeiou" else "a"
    parts = [f"{f['name']} is {art} {f['channel_label']} property"
             + (f" in category {f['category']}" if f.get("category") else "") + f" (MPID {f['mpid']}).",
             f"Week {f['week']} snapshot {f['snapshot_id']}: Atlas index {f['index']}; "
             + ", ".join(f"{k} {s[k]}" for k in SCORES if s.get(k) is not None)
             + (f"; confidence {f['confidence']}" if f.get("confidence") is not None else "") + "."]
    if f["metrics"]:
        parts.append("Metrics: " + ", ".join(f"{k} {_fmt(v)}" for k, v in sorted(f["metrics"].items())
                                             if v is not None)[:600] + ".")
    if f["seller_count"]:
        parts.append(f"Supply: {f['seller_count']} authorised seller lines ({f['direct_sellers']} DIRECT) via "
                     + ", ".join(f["ad_systems"][:10]) + ".")
    if f["tech"]:
        parts.append("Ad tech: " + ", ".join(f["tech"][:15]) + ".")
    t = f.get("text") or {}
    if t.get("page_title") or t.get("page_description"):
        parts.append("About: " + " – ".join(x for x in (t.get("page_title"), t.get("page_description")) if x)[:500])
    if t.get("content_language"):
        parts.append(f"Content language: {t['content_language']}.")
    if f["events"]:
        parts.append("This week: " + "; ".join(event_text(e) for e in f["events"][:6]) + ".")
    return " ".join(parts)


def event_text(e: dict) -> str:
    d = e.get("detail") or {}
    t = e.get("type")
    if t == "seller_added":
        return f"added {d.get('count')} seller line(s)"
    if t == "seller_dropped":
        return f"dropped {d.get('count')} seller line(s)"
    if t == "rank_jump":
        return f"rank moved {d.get('direction')} from {d.get('from')} to {d.get('to')}"
    if t == "attention_spike":
        return f"{d.get('metric')} rose from {_fmt(d.get('from'))} to {_fmt(d.get('to'))}"
    if t == "quality_drop":
        return f"quality fell from {d.get('from')} to {d.get('to')}"
    if t in ("tech_added", "sdk_added"):
        return f"started using {d.get('tech')} ({d.get('category')})"
    if t == "monetization_on":
        return "started monetizing (ad stack detected)"
    if t == "property_born":
        return "first seen by Atlas"
    return t or "event"


def week_facts(con, week: str) -> list[dict]:
    mpids = [r[0] for r in con.execute(
        "SELECT mpid FROM snapshot WHERE snapshot_week = ? AND kind = 'weekly' ORDER BY mpid", [week]).fetchall()]
    return [f for f in (facts(con, m, week) for m in mpids) if f]
