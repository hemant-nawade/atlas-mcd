"""Atlas API over snapshots (layer 8) + static frontend.

Read-only (reads the last PUBLISHED copy). Every answer carries the snapshot_id it came from.
V1: login. Set ATLAS_LOGIN_USER + ATLAS_LOGIN_PASSWORD (browser login box) and/or ATLAS_API_KEY (header
X-API-Key for scripts) in .env. If none is set the API is open, which is only OK on localhost.
The identity review screen (Arya) is at /review, behind the same login.
Run: python -m atlas serve          (real data in data/)
     python -m atlas serve --demo   (synthetic demo in data_demo/)
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Optional

import duckdb
import base64
import hmac

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from atlas import channels as CH  # noqa: E402
from atlas import settings  # noqa: E402
from atlas import adcom, agent, context, memory, simulate  # noqa: E402

SCORES = ["reach", "attention", "quality", "monetization", "intent", "freshness"]
INDEX_W = {"reach": .25, "attention": .2, "quality": .2, "monetization": .2, "intent": .1, "freshness": .05}
MIN_COVERAGE = 0.5      # share of index weight that must have real data before a property gets an index
KEY_METRICS = {
    "open_web": ["tranco_rank", "seller_count", "crux_lcp_p75", "ad_slots_homepage_desktop"],
    "native_newsletter": ["feed_items_7d", "tranco_rank", "seller_count", "wiki_pageviews_30d"],
    "programmatic": ["connected_publishers", "sellers_total", "sellers_json_direct_share", "sellers_json_completeness"],
    "search_ai": ["tranco_rank", "wiki_pageviews_30d", "news_mentions_7d", "seller_count"],
    "social": ["subscribers", "views_per_video", "videos_per_month", "wiki_pageviews_30d"],
    "community_creator": ["avg_viewers", "episode_count", "trend_score", "news_mentions_7d"],
    "apps_games": ["avg_rating", "ratings_count", "seller_count", "news_mentions_7d"],
    "video_ctv": ["tranco_rank", "ratings_count", "seller_count", "wiki_pageviews_30d"],
    "commerce_fintech": ["tranco_rank", "ratings_count", "seller_count", "news_mentions_7d"],
    "dooh": ["city", "kind", "venue_updated", "category"],
}
RECO_W = {  # client end metric -> score weights (rule-based v0, Anuradha to replace with model + priors)
    "cpft": {"intent": .35, "reach": .25, "quality": .2, "attention": .1, "monetization": .1},
    "cpt": {"intent": .3, "monetization": .25, "quality": .25, "reach": .1, "attention": .1},
    "revenue": {"reach": .3, "attention": .25, "intent": .2, "monetization": .15, "quality": .1},
}

app = FastAPI(title="Atlas API", version="1.0")

OPEN_PATHS = {"/api/health/live"}


def _auth_ok(request: Request) -> bool:
    user, pw, key = (settings.secret("ATLAS_LOGIN_USER"), settings.secret("ATLAS_LOGIN_PASSWORD"),
                     settings.secret("ATLAS_API_KEY"))
    if not (user and pw) and not key:
        return True                                   # no login configured (local dev)
    if key and hmac.compare_digest(request.headers.get("x-api-key", ""), key):
        return True
    h = request.headers.get("authorization", "")
    if user and pw and h.lower().startswith("basic "):
        try:
            u, _, p = base64.b64decode(h[6:]).decode("utf-8").partition(":")
        except Exception:
            return False
        return hmac.compare_digest(u, user) and hmac.compare_digest(p, pw)
    return False


@app.middleware("http")
async def login(request: Request, call_next):
    if request.url.path in OPEN_PATHS or _auth_ok(request):
        return await call_next(request)
    return Response("login required", status_code=401, headers={"WWW-Authenticate": 'Basic realm="Atlas"'})


def db_path() -> Path:
    """Dashboard reads the last published read copy (Arya V1), never the write DB that the run holds."""
    from atlas import db as adb

    return Path(adb.read_path())


def q(sql, params=None):
    p = db_path()
    if not p.exists():
        raise HTTPException(503, f"no database at {p}: run `python -m atlas run` or `python -m atlas demo`")
    con = duckdb.connect(str(p), read_only=True)
    try:
        cur = con.execute(sql, params or [])
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r)) for r in cur.fetchall()]
    finally:
        con.close()


def ro():
    """Read-only DuckDB connection for the layer 6-8 modules (caller closes it)."""
    p = db_path()
    if not p.exists():
        raise HTTPException(503, f"no database at {p}: run `python -m atlas run` or `python -m atlas demo`")
    return duckdb.connect(str(p), read_only=True)


def jl(s):
    if s is None:
        return None
    return json.loads(s) if isinstance(s, str) else s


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


def weeks() -> list[str]:
    return [r["w"] for r in q("SELECT DISTINCT snapshot_week AS w FROM snapshot ORDER BY 1")]


def key_metric_values(state: dict, channel: str, attrs: dict) -> dict:
    out = {}
    for k in KEY_METRICS.get(channel, []):
        if k == "seller_count":
            out[k] = state.get("seller_count")
        elif k in (state.get("metrics") or {}):
            out[k] = state["metrics"][k]["value"]
        elif k in (state.get("quality") or {}):
            out[k] = state["quality"][k]["value"]
        elif k in attrs:
            out[k] = attrs[k]
        elif k == "venue_updated":
            out[k] = (state.get("last_content_change") or "")[:10] or None
        elif k == "category":
            out[k] = state.get("category")
    return out


# ------------------------------------------------------------------------------------------ endpoints
@app.get("/api/meta")
def meta():
    ws = weeks()
    demo = q("SELECT v FROM schema_meta WHERE k='demo'")
    counts = {r["channel"]: r["n"] for r in q("SELECT channel, count(*) AS n FROM media_property WHERE status='active' "
                                               "GROUP BY 1")}
    return {"weeks": ws, "latest": ws[-1] if ws else None, "demo": demo[0]["v"] if demo else None,
            "channels": [{"code": c, "label": l, "number": CH.NUMBER[c], "owner": CH.OWNER[c],
                          "count": counts.get(c, 0)} for c, l in CH.CHANNELS],
            "scores": SCORES, "index_weights": INDEX_W, "key_metrics": KEY_METRICS,
            "sources": q("SELECT source_id, name, status, access_code, cadence, owner FROM source_registry "
                         "ORDER BY priority, source_id")}


@app.get("/api/ticker")
def ticker(limit: int = 60):
    rows = q("""SELECT e.snapshot_week, e.event_type, CAST(e.detail AS VARCHAR) AS detail, e.mpid, e.snapshot_id,
                       p.display_name, p.channel
                FROM movement_event e JOIN media_property p USING (mpid)
                WHERE e.event_type <> 'property_born' ORDER BY e.snapshot_week DESC, e.event_type LIMIT ?""", [limit])
    for r in rows:
        r["detail"] = jl(r["detail"])
    return rows


@app.get("/api/properties")
def properties(channel: Optional[str] = None, search: Optional[str] = None, week: Optional[str] = None,
               sort: str = "index", desc: bool = True, limit: int = 500, include_nodata: bool = False):
    ws = weeks()
    if not ws:
        return {"week": None, "rows": []}
    week = week or ws[-1]
    prev = [w for w in ws if w < week]
    hist_from = ws[max(0, ws.index(week) - 7)] if week in ws else ws[0]
    where, params = ["s.snapshot_week = ?", "p.status = 'active'"], [week]
    if channel:
        where.append("p.channel = ?")
        params.append(channel)
    if search:
        where.append("lower(p.display_name) LIKE ?")
        params.append(f"%{search.lower()}%")
    rows = q(f"""SELECT p.mpid, p.display_name AS name, p.channel, p.property_type, CAST(p.attributes AS VARCHAR) AS attrs,
                        s.snapshot_id, CAST(s.scores_json AS VARCHAR) AS scores, CAST(s.state_json AS VARCHAR) AS state,
                        CAST(s.events_json AS VARCHAR) AS events
                 FROM snapshot s JOIN media_property p USING (mpid) WHERE {' AND '.join(where)}""", params)
    hist = {}
    for r in q("""SELECT mpid, snapshot_week, CAST(scores_json AS VARCHAR) AS sc FROM snapshot
                  WHERE snapshot_week BETWEEN ? AND ? ORDER BY snapshot_week""", [hist_from, week]):
        hist.setdefault(r["mpid"], []).append(index_of(jl(r["sc"])))
    out = []
    for r in rows:
        sc, st, attrs = jl(r["scores"]) or {}, jl(r["state"]) or {}, jl(r["attrs"]) or {}
        h = hist.get(r["mpid"], [])
        idx = index_of(sc)
        out.append({"mpid": r["mpid"], "name": r["name"], "channel": r["channel"], "type": r["property_type"],
                    "category": attrs.get("category"), "snapshot_id": r["snapshot_id"],
                    "scores": {k: sc.get(k) for k in SCORES}, "confidence": sc.get("confidence"),
                    "model_version": sc.get("model_version"), "index": idx,
                    "delta": round(idx - h[-2], 1) if idx is not None and len(h) >= 2 and h[-2] is not None else None,
                    "spark": h, "events": [e["type"] for e in (jl(r["events"]) or [])],
                    "key": key_metric_values(st, r["channel"], attrs)})
    hidden = 0
    if not include_nodata:                    # V1: confidence-0 / no-data rows never appear in rankings
        keep = [x for x in out if x["index"] is not None and (x["confidence"] or 0) > 0]
        hidden = len(out) - len(keep)
        out = keep
    keyf = (lambda x: x["index"] or 0) if sort == "index" else \
        (lambda x: x["delta"] or 0) if sort == "delta" else \
        (lambda x: (x["name"] or "").lower()) if sort == "name" else \
        (lambda x: x["confidence"] or 0) if sort == "confidence" else \
        (lambda x: x["scores"].get(sort) or 0)
    out.sort(key=keyf, reverse=desc)
    return {"week": week, "prev_week": prev[-1] if prev else None, "rows": out[:limit], "total": len(out),
            "hidden_no_data": hidden}


@app.get("/api/channels")
def channel_summary(week: Optional[str] = None):
    data = properties(week=week, limit=100000)
    by = {}
    for r in data["rows"]:
        by.setdefault(r["channel"], []).append(r)
    out = []
    for code, label in CH.CHANNELS:
        rs = by.get(code, [])
        avg = {k: round(sum(x["scores"][k] or 0 for x in rs) / len(rs), 1) if rs else None for k in SCORES}
        movers = sorted([x for x in rs if x["delta"] is not None], key=lambda x: -abs(x["delta"]))[:3]
        out.append({"code": code, "label": label, "number": CH.NUMBER[code], "count": len(rs),
                    "index": round(sum(x["index"] or 0 for x in rs) / len(rs), 1) if rs else None,
                    "delta": round(sum(x["delta"] or 0 for x in rs) / len(rs), 2) if rs else None,
                    "avg": avg, "confidence": round(sum(x["confidence"] or 0 for x in rs) / len(rs), 2) if rs else None,
                    "events": sum(len(x["events"]) for x in rs),
                    "top": [{"mpid": x["mpid"], "name": x["name"], "index": x["index"]} for x in
                            sorted(rs, key=lambda x: -(x["index"] or 0))[:3]],
                    "movers": [{"mpid": x["mpid"], "name": x["name"], "delta": x["delta"]} for x in movers]})
    return {"week": data["week"], "channels": out}


@app.get("/api/property/{mpid}")
def property_detail(mpid: str):
    p = q("SELECT mpid, display_name, channel, property_type, status, merged_into, CAST(attributes AS VARCHAR) AS attrs, "
          "first_seen_at FROM media_property WHERE mpid = ?", [mpid])
    if not p:
        raise HTTPException(404, "unknown MPID")
    p = p[0]
    if p["merged_into"]:
        return property_detail(p["merged_into"])
    snaps = q("""SELECT snapshot_id, snapshot_week, as_of, CAST(scores_json AS VARCHAR) AS sc,
                        CAST(state_json AS VARCHAR) AS st, CAST(events_json AS VARCHAR) AS ev
                 FROM snapshot WHERE mpid = ? ORDER BY snapshot_week""", [mpid])
    latest = snaps[-1] if snaps else None
    state = jl(latest["st"]) if latest else {}
    scores = jl(latest["sc"]) if latest else {}
    metrics = q("""SELECT metric_name AS name, coalesce(platform, 'other') AS platform,
                          arg_max(value, observed_at) AS value, arg_max(unit, observed_at) AS unit,
                          arg_max(is_measured, observed_at) AS measured, arg_max(source_id, observed_at) AS source,
                          max(observed_at) AS observed_at
                   FROM attention_metric WHERE mpid = ? GROUP BY 1, 2 ORDER BY 2, 1""", [mpid])   # Arya V1: per surface
    quality = q("""SELECT signal_name AS name, coalesce(platform, 'other') AS platform,
                          arg_max(value, observed_at) AS value, arg_max(unit, observed_at) AS unit,
                          arg_max(is_measured, observed_at) AS measured, arg_max(source_id, observed_at) AS source,
                          max(observed_at) AS observed_at
                   FROM quality_signal WHERE mpid = ? GROUP BY 1, 2 ORDER BY 2, 1""", [mpid])   # Arya V1: per surface
    sellers = q("""SELECT ad_system_domain, seller_id, relationship, seller_name, seller_type, source_file,
                          first_seen_at FROM supply_edge WHERE mpid = ? ORDER BY relationship, ad_system_domain""", [mpid])
    tech = q("SELECT tech_name, category, first_seen_at, source_id FROM tech_signal WHERE mpid = ? ORDER BY category",
             [mpid])
    surfaces = q("""SELECT device, surface_type, width_px, height_px, position FROM ad_surface WHERE mpid = ?
                    ORDER BY device, position""", [mpid])
    idents = q("""SELECT i.key_type, i.key_value FROM identifier i WHERE i.mpid = ? ORDER BY 1, 2""", [mpid])
    edges = q("""SELECT e.match_key, e.confidence, e.decision, a.key_type || ':' || a.key_value AS a,
                        b.key_type || ':' || b.key_value AS b
                 FROM identity_edge e JOIN identifier a ON a.identifier_id = e.from_identifier
                 JOIN identifier b ON b.identifier_id = e.to_identifier
                 WHERE a.mpid = ? OR b.mpid = ? ORDER BY e.decision DESC LIMIT 60""", [mpid, mpid])
    obs = q("""SELECT field, coalesce(CAST(value_num AS VARCHAR), value_text, CAST(value_json AS VARCHAR)) AS value, unit,
                      source_id, observed_at, valid_from, valid_to, bronze_path, commercial_ok
               FROM observation WHERE mpid = ? ORDER BY observed_at DESC LIMIT 80""", [mpid])
    events = []
    for s in snaps:
        for e in jl(s["ev"]) or []:
            events.append({"week": s["snapshot_week"], "snapshot_id": s["snapshot_id"], **e})
    attrs = jl(p["attrs"]) or {}
    # peers: same channel, closest index
    peers = []
    if latest:
        allp = properties(channel=p["channel"], week=latest["snapshot_week"], limit=10000)["rows"]
        me = index_of(scores) or 0
        peers = sorted([x for x in allp if x["mpid"] != mpid], key=lambda x: abs((x["index"] or 0) - me))[:8]
    return {
        "mpid": mpid, "name": p["display_name"], "channel": p["channel"], "channel_label": CH.LABEL.get(p["channel"]),
        "type": p["property_type"], "category": attrs.get("category"), "attributes": attrs,
        "first_seen_at": p["first_seen_at"], "snapshot_id": latest["snapshot_id"] if latest else None,
        "week": latest["snapshot_week"] if latest else None, "scores": scores, "index": index_of(scores),
        "history": [{"week": s["snapshot_week"], "snapshot_id": s["snapshot_id"], "scores": jl(s["sc"]),
                     "index": index_of(jl(s["sc"]))} for s in snaps],
        "state": {k: state.get(k) for k in ("seller_count", "direct_sellers", "ad_surfaces", "advertisers",
                                            "last_content_change")},
        "key": key_metric_values(state, p["channel"], attrs),
        "metrics": metrics, "quality": quality, "sellers": sellers, "tech": tech, "ad_surfaces": surfaces,
        "identifiers": idents, "identity_edges": edges, "observations": obs, "events": events[::-1],
        "peers": [{"mpid": x["mpid"], "name": x["name"], "index": x["index"], "delta": x["delta"],
                   "scores": x["scores"]} for x in peers],
    }


@app.get("/api/recommend")
def recommend(metric: str = "cpft", channel: Optional[str] = None, category: Optional[str] = None, limit: int = 12):
    w = RECO_W.get(metric.lower())
    if not w:
        raise HTTPException(400, "metric must be cpft, cpt or revenue")
    rows = properties(channel=channel, limit=100000)["rows"]
    if category:
        rows = [r for r in rows if (r["category"] or "").lower() == category.lower()]
    def fit(r):
        s = r["scores"]
        got = [(s[k], v) for k, v in w.items() if s.get(k) is not None]   # no data -> not counted (V1)
        if not got:
            return 0.0
        base = sum(x * v for x, v in got) / sum(v for _, v in got)
        return round(base * (0.6 + 0.4 * (r["confidence"] or 0)), 1)
    ranked = sorted(rows, key=fit, reverse=True)
    props = [{"mpid": r["mpid"], "name": r["name"], "channel": r["channel"], "fit": fit(r), "index": r["index"],
              "confidence": r["confidence"], "snapshot_id": r["snapshot_id"],
              "why": sorted(w, key=lambda k: -(r["scores"].get(k) or 0) * w[k])[:2]} for r in ranked[:limit]]
    by = {}
    for r in rows:
        by.setdefault(r["channel"], []).append(fit(r))
    chans = sorted([{"channel": c, "label": CH.LABEL[c], "fit": round(sum(sorted(v)[-10:]) / min(10, len(v)), 1),
                     "properties": len(v)} for c, v in by.items()], key=lambda x: -x["fit"])
    sup = q("""SELECT s.ad_system_domain, count(DISTINCT s.mpid) AS properties, sum(CASE WHEN s.relationship='DIRECT'
                      THEN 1 ELSE 0 END) AS direct FROM supply_edge s JOIN media_property p USING (mpid)
               WHERE p.status='active' GROUP BY 1 ORDER BY 2 DESC LIMIT 200""")
    fit_by = {r["mpid"]: fit(r) for r in rows}
    reach = {}
    for r in q("SELECT ad_system_domain AS a, mpid FROM supply_edge"):
        if r["mpid"] in fit_by:
            reach.setdefault(r["a"], []).append(fit_by[r["mpid"]])
    ssp = sorted([{"ad_system": s["ad_system_domain"], "properties": s["properties"], "direct_share":
                   round(s["direct"] / max(1, s["properties"]), 2),
                   "fit": round(sum(sorted(reach.get(s["ad_system_domain"], [0]))[-15:]) / 15, 1)}
                  for s in sup], key=lambda x: -x["fit"])[:10]
    return {"metric": metric, "method": "rule-based v0: weighted six scores x confidence (to be replaced by "
            "Anuradha's recommender + Sharvani's priors)", "weights": w, "properties": props, "channels": chans,
            "supply_paths": ssp}


@app.get("/api/ask")
def ask(q_: str = Query(..., alias="q")):
    """Ask the Data: rule-based question parsing over snapshots. Every answer cites snapshot IDs.
    The Qwen context agent (layer 7, Anuradha) replaces this parser; the cited-answer format stays."""
    text = q_.lower()
    ch = next((c for c, l in CH.CHANNELS if l.lower().split(" ")[0] in text or c.replace("_", " ") in text), None)
    for word, c in (("app", "apps_games"), ("game", "apps_games"), ("youtube", "social"), ("podcast", "community_creator"),
                    ("news", "open_web"), ("website", "open_web"), ("fintech", "commerce_fintech"), ("ott", "video_ctv"),
                    ("ssp", "programmatic"), ("dsp", "programmatic"), ("mall", "dooh"), ("screen", "dooh")):
        if not ch and word in text:
            ch = c
    m = re.search(r"\b(\d{1,2})\b", text)
    n = int(m.group(1)) if m else 5
    ev_map = {"seller_added": ("added", "seller"), "seller_dropped": ("dropped", "seller"),
              "rank_jump": ("rank",), "attention_spike": ("spike",), "quality_drop": ("quality", "drop"),
              "monetization_on": ("monetiz",), "tech_added": ("tech",), "property_born": ("new propert",)}
    ev = next((e for e, words in ev_map.items() if all(w in text for w in words)), None)
    if ev:
        rows = q("""SELECT p.display_name AS name, e.snapshot_week AS wk, e.snapshot_id, CAST(e.detail AS VARCHAR) AS d
                    FROM movement_event e JOIN media_property p USING (mpid)
                    WHERE e.event_type = ? AND (? IS NULL OR p.channel = ?)
                    ORDER BY e.snapshot_week DESC LIMIT 25""", [ev, ch, ch])
        lines = [f"{r['name']} ({r['wk']}) {r['d']}" for r in rows]
        return {"answer": f"{len(rows)} '{ev}' event(s)" + (f" in {CH.LABEL[ch]}" if ch else "") +
                (":\n" + "\n".join(lines) if lines else "."), "citations": [r["snapshot_id"] for r in rows],
                "method": "rule-based v0"}
    score = next((s for s in SCORES if s in text), None)
    if any(w in text for w in ("top", "best", "highest", "rank")) or score:
        rows = properties(channel=ch, sort=score or "index", limit=n)["rows"]
        key = score or "index"
        lines = [f"{i + 1}. {r['name']} – {key} {r['scores'].get(key) if score else r['index']} "
                 f"(confidence {r['confidence']})" for i, r in enumerate(rows)]
        return {"answer": f"Top {n} by {key}" + (f" in {CH.LABEL[ch]}" if ch else "") + ":\n" + "\n".join(lines),
                "citations": [r["snapshot_id"] for r in rows], "method": "rule-based v0"}
    hit = properties(search=q_.strip(), limit=3)["rows"]
    if hit:
        r = hit[0]
        s = r["scores"]
        return {"answer": f"{r['name']} ({CH.LABEL[r['channel']]}): index {r['index']}, reach {s['reach']}, "
                          f"attention {s['attention']}, quality {s['quality']}, monetization {s['monetization']}, "
                          f"intent {s['intent']}, freshness {s['freshness']} (confidence {r['confidence']}).",
                "citations": [r["snapshot_id"]], "mpid": r["mpid"], "method": "rule-based v0"}
    con = ro()                      # anything else: query agent / RAG over semantic memory (layer 7)
    try:
        return agent.answer(con, q_)
    finally:
        con.close()


@app.get("/api/memory/search")
def memory_search(q_: str = Query(..., alias="q"), k: int = 8, week: Optional[str] = None):
    con = ro()
    try:
        return {"query": q_, "hits": memory.search(con, q_, k=min(k, 50), week=week)}
    finally:
        con.close()


@app.get("/api/property/{mpid}/context")
def property_context(mpid: str, week: Optional[str] = None):
    con = ro()
    try:
        f = context.facts(con, mpid, week)
    finally:
        con.close()
    if not f:
        raise HTTPException(404, "no snapshot for this MPID")
    return {**f, "text": context.to_text(f)}


@app.get("/api/property/{mpid}/adcom")
def property_adcom(mpid: str):
    con = ro()
    try:
        obj = adcom.property_object(con, mpid)
    finally:
        con.close()
    if not obj:
        raise HTTPException(404, "no snapshot for this MPID")
    return obj


@app.post("/api/simulate")
def simulate_plan(body: dict = Body(...)):
    """{"plan": [{"mpid", "budget_inr", "cpm_inr"}], "conversion_rate": 0.002, "days": 14} -> Mesa (layer 8).
    V1: CPM and conversion rate are required inputs (real rate card / client data), no placeholder priors."""
    plan = body.get("plan") or []
    if not plan or len(plan) > 25:
        raise HTTPException(400, "plan must list 1 to 25 properties")
    con = ro()
    try:
        return simulate.run(con, plan, days=max(1, min(int(body.get("days", 14)), 60)),
                            people=max(500, min(int(body.get("agents", 4000)), 20000)),
                            conversion_rate=float(body.get("conversion_rate") or 0) or None)
    finally:
        con.close()


@app.get("/api/health/live")
def live():
    """Open liveness check for Docker / uptime monitors (no data in it)."""
    return {"ok": True}


@app.get("/api/health")
def health():
    from atlas import db as adb

    log = Path(adb._write_path()).parent / "logs" / "calls.jsonl"
    last = {}
    if log.exists():
        for line in log.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            last[r["source_id"]] = r
    fl = q("""SELECT source_id, status, count(*) AS n FROM fetch_log
              WHERE observed_at >= (SELECT max(observed_at) - INTERVAL 2 DAY FROM fetch_log) GROUP BY 1, 2""")
    return {"runs": list(last.values()), "fetch_status": fl, "summary": health_summary(last)}


def health_summary(last: dict) -> dict:
    """Anuradha V1: one look tells if the data is fresh and complete."""
    from atlas import db as adb

    rp = Path(adb.read_path())
    ws = weeks()
    out = {"read_db": rp.name, "published_at": None, "latest_week": ws[-1] if ws else None,
           "sources_ok": sorted(k for k, r in last.items() if str(r.get("status", "")).startswith("ok")),
           "sources_problem": sorted(f"{k}: {r.get('status')}" for k, r in last.items()
                                     if not str(r.get("status", "")).startswith("ok"))}
    if rp.exists():
        import datetime as _dt
        out["published_at"] = _dt.datetime.fromtimestamp(rp.stat().st_mtime, _dt.timezone.utc).isoformat()
    if ws:
        rows = q("SELECT CAST(scores_json AS VARCHAR) AS sc FROM snapshot WHERE snapshot_week = ?", [ws[-1]])
        n = len(rows)
        have = {k: 0 for k in SCORES}
        for r in rows:
            sc = jl(r["sc"]) or {}
            for k in SCORES:
                have[k] += sc.get(k) is not None
        out["properties"] = n
        out["share_with_data"] = {k: round(v / n, 2) if n else 0 for k, v in have.items()}
    return out


# ------------------------------------------------------------------------------------------ identity review (Arya)
try:
    from atlas import db as _adb
    from atlas_storage import review_app as _review

    _adb._storage()                                   # point Arya's module at the pipeline's data folder

    @app.middleware("http")
    async def _storage_paths(request: Request, call_next):
        if request.url.path.startswith(("/api/identity", "/review")):
            _adb._storage()
        return await call_next(request)

    for _r in _review.app.router.routes:
        if getattr(_r, "path", "").startswith(("/api/identity", "/review")):
            app.router.routes.append(_r)
except Exception as _e:  # pragma: no cover
    print(f"identity review screen not loaded: {_e}")


# ------------------------------------------------------------------------------------------ frontend
WEB = ROOT / "web"
app.mount("/static", StaticFiles(directory=WEB), name="static")


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")
