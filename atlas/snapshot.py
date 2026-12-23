"""Weekly snapshots (Arya, layer 6 part A), scoring (Sharvani's package) and movement events.

Order: build state per MPID -> write snapshot rows -> score (writes scores_json) -> diff vs previous -> events.
"""
from __future__ import annotations

import json
import sys
import uuid
from collections import defaultdict
from datetime import datetime, timezone

from . import settings

RANK_JUMP_RATIO = 1.5        # rank improved or worsened by 1.5x or more
SPIKE_RATIO = 1.5            # an attention metric rose by 50% or more
QUALITY_DROP = 10.0          # quality score fell by 10 points or more
NOT_ATTENTION = {"tranco_rank", "tranco_rank_parent", "sellers_total"}


def iso_week(dt: datetime | None = None) -> str:
    d = dt or datetime.now(timezone.utc)
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def build_states(con) -> dict[str, dict]:
    st: dict[str, dict] = {}
    for mpid, name, ch, pt, attrs in con.execute(
            "SELECT mpid, display_name, channel, property_type, CAST(attributes AS VARCHAR) FROM media_property "
            "WHERE status='active'").fetchall():
        a = json.loads(attrs) if attrs else {}
        st[mpid] = {"name": name, "channel": ch, "property_type": pt, "category": a.get("category"),
                    "identifiers": [], "metrics": {}, "quality": {}, "sellers": [], "tech": [],
                    "ad_surfaces": {}, "advertisers": 0, "last_content_change": None}
    for mpid, kt, kv in con.execute("SELECT mpid, key_type, key_value FROM identifier ORDER BY key_type").fetchall():
        if mpid in st:
            st[mpid]["identifiers"].append(f"{kt}:{kv}")
    for mpid, n, v, u, m, t in con.execute(
            "SELECT mpid, metric_name, arg_max(value, observed_at), arg_max(unit, observed_at), "
            "arg_max(is_measured, observed_at), max(observed_at) FROM attention_metric GROUP BY 1, 2").fetchall():
        if mpid in st:
            st[mpid]["metrics"][n] = {"value": v, "unit": u, "measured": m, "at": str(t)}
    for mpid, n, v, lab, u, m in con.execute(
            "SELECT mpid, signal_name, arg_max(value, observed_at), arg_max(label, observed_at), "
            "arg_max(unit, observed_at), arg_max(is_measured, observed_at) FROM quality_signal GROUP BY 1, 2").fetchall():
        if mpid in st:
            st[mpid]["quality"][n] = {"value": v, "label": lab, "unit": u, "measured": m}
    for mpid, a, s, r in con.execute("SELECT mpid, ad_system_domain, seller_id, relationship FROM supply_edge "
                                     "ORDER BY 1, 2, 3").fetchall():
        if mpid in st:
            st[mpid]["sellers"].append(f"{a}|{s}|{r}")
    for mpid, n, c in con.execute("SELECT mpid, tech_name, category FROM tech_signal ORDER BY 1, 2").fetchall():
        if mpid in st:
            st[mpid]["tech"].append(f"{n}:{c}")
    for mpid, dev, n in con.execute("SELECT mpid, device, count(*) FROM ad_surface GROUP BY 1, 2").fetchall():
        if mpid in st:
            st[mpid]["ad_surfaces"][dev] = n
    for mpid, n in con.execute("SELECT mpid, count(*) FROM advertiser_observation WHERE mpid IS NOT NULL "
                               "GROUP BY 1").fetchall():
        if mpid in st:
            st[mpid]["advertisers"] = n
    for mpid, t in con.execute("SELECT mpid, max(valid_from) FROM observation WHERE mpid IS NOT NULL AND field IN "
                               "('content_changed','app_updated','venue_updated') GROUP BY 1").fetchall():
        if mpid in st:
            st[mpid]["last_content_change"] = str(t)
    for s in st.values():
        s["seller_count"] = len(s["sellers"])
        s["direct_sellers"] = sum(1 for x in s["sellers"] if x.endswith("|DIRECT"))
    return st


def score(con, week: str) -> dict:
    sys.path.insert(0, str(settings.ROOT / "scoring"))
    from atlas_scoring.pipeline import compute, write_scores

    graded = compute(con)
    return write_scores(con, graded, week)


def diff(prev_state: dict | None, prev_scores: dict | None, state: dict, scores: dict | None) -> list[dict]:
    if prev_state is None:
        return [{"type": "property_born", "detail": {"channel": state["channel"]}}]
    ev = []
    ps, cs = set(prev_state.get("sellers", [])), set(state["sellers"])
    prev_stack = bool(ps) or any(t.split(":")[1] in ("header_bidding", "ad_server", "sdk", "ad_network")
                                 for t in prev_state.get("tech", []))
    now_stack = bool(cs) or any(t.split(":")[1] in ("header_bidding", "ad_server", "sdk", "ad_network")
                                for t in state["tech"])
    if now_stack and not prev_stack:
        ev.append({"type": "monetization_on", "detail": {"sellers": len(cs)}})
    if cs - ps:
        ev.append({"type": "seller_added", "detail": {"count": len(cs - ps), "examples": sorted(cs - ps)[:10]}})
    if ps - cs:
        ev.append({"type": "seller_dropped", "detail": {"count": len(ps - cs), "examples": sorted(ps - cs)[:10]}})
    new_tech = set(state["tech"]) - set(prev_state.get("tech", []))
    for t in sorted(new_tech):
        name, cat = t.split(":", 1)
        ev.append({"type": "sdk_added" if cat == "sdk" else "tech_added", "detail": {"tech": name, "category": cat}})
    pm, cm = prev_state.get("metrics", {}), state["metrics"]
    for rk in ("tranco_rank",):
        a, b = (pm.get(rk) or {}).get("value"), (cm.get(rk) or {}).get("value")
        if a and b and (max(a, b) / min(a, b)) >= RANK_JUMP_RATIO and abs(a - b) >= 50:
            ev.append({"type": "rank_jump", "detail": {"metric": rk, "from": a, "to": b,
                                                       "direction": "up" if b < a else "down"}})
    for n, cur in cm.items():
        if n in NOT_ATTENTION:
            continue
        a, b = (pm.get(n) or {}).get("value"), cur.get("value")
        if a and b and a > 0 and b / a >= SPIKE_RATIO:
            ev.append({"type": "attention_spike", "detail": {"metric": n, "from": a, "to": b}})
    if prev_scores and scores and prev_scores.get("quality") is not None and scores.get("quality") is not None:
        if prev_scores["quality"] - scores["quality"] >= QUALITY_DROP:
            ev.append({"type": "quality_drop", "detail": {"from": prev_scores["quality"], "to": scores["quality"]}})
    return ev


def run(con, week: str | None = None, as_of: datetime | None = None, kind: str = "weekly") -> dict:
    week = week or iso_week(as_of)
    as_of = as_of or datetime.now(timezone.utc)
    states = build_states(con)
    prev = {}
    for mpid, sid, sj, sc in con.execute(
            """SELECT mpid, arg_max(snapshot_id, as_of), arg_max(CAST(state_json AS VARCHAR), as_of),
                      arg_max(CAST(scores_json AS VARCHAR), as_of)
               FROM snapshot WHERE snapshot_week < ? AND kind = 'weekly' GROUP BY mpid""", [week]).fetchall():
        prev[mpid] = (sid, json.loads(sj) if sj else None, json.loads(sc) if sc else None)
    con.execute("BEGIN")
    con.execute("DELETE FROM movement_event WHERE snapshot_week = ?", [week])
    for mpid, s in states.items():
        sid = f"snap_{week.replace('-', '').lower()}_{mpid}"
        con.execute("DELETE FROM snapshot WHERE snapshot_id = ?", [sid])
        con.execute("INSERT INTO snapshot (snapshot_id, mpid, snapshot_week, as_of, kind, state_json, prev_snapshot_id) "
                    "VALUES (?,?,?,?,?,?,?)", [sid, mpid, week, as_of, kind, json.dumps(s, default=str),
                                               prev.get(mpid, (None,))[0]])
    con.execute("COMMIT")
    rep = score(con, week)
    scores = {m: json.loads(s) for m, s in con.execute(
        "SELECT mpid, CAST(scores_json AS VARCHAR) FROM snapshot WHERE snapshot_week=? AND kind='weekly'",
        [week]).fetchall() if s}
    counts = defaultdict(int)
    con.execute("BEGIN")
    for mpid, s in states.items():
        sid = f"snap_{week.replace('-', '').lower()}_{mpid}"
        p = prev.get(mpid)
        events = diff(p[1] if p else None, p[2] if p else None, s, scores.get(mpid))
        con.execute("UPDATE snapshot SET events_json = ? WHERE snapshot_id = ?", [json.dumps(events), sid])
        for e in events:
            counts[e["type"]] += 1
            con.execute("INSERT INTO movement_event (event_id, mpid, snapshot_id, snapshot_week, event_type, detail) "
                        "VALUES (?,?,?,?,?,?)", [uuid.uuid4().hex, mpid, sid, week, e["type"], json.dumps(e["detail"])])
    con.execute("COMMIT")
    from . import memory          # layer 6: semantic memory over this week's snapshots

    try:
        mem = memory.index_week(con, week)
    except Exception as e:        # memory is derived data: never lose a snapshot because of it
        mem = {"error": f"{type(e).__name__}: {e}"}
    return {"week": week, "snapshots": len(states), "scoring": rep, "events": dict(counts), "memory": mem}
