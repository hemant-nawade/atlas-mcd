"""Task 4 – identity review screen: accept or reject pending links.

Run:   uvicorn atlas_storage.review_app:app --port 8010
Open:  http://localhost:8010/review

Reads the list from the READ db (never blocked). Accept/Reject write to the
WRITE db; if the nightly run holds the lock, the button answers "run in
progress, try again in a few minutes" instead of hanging.
Login is added by Anuradha's API layer (task: API login) – mount this router
behind it.
"""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from . import db

app = FastAPI(title="Atlas identity review")

PENDING_SQL = """
SELECT e.edge_id, e.match_key, e.confidence, e.model_version, e.created_at,
       fi.key_type AS from_type, fi.key_value AS from_value, fp.mpid AS from_mpid,
       fp.display_name AS from_name,
       ti.key_type AS to_type, ti.key_value AS to_value, tp.mpid AS to_mpid,
       tp.display_name AS to_name
FROM identity_edge e
JOIN identifier fi ON fi.identifier_id = e.from_identifier
JOIN identifier ti ON ti.identifier_id = e.to_identifier
LEFT JOIN media_property fp ON fp.mpid = fi.mpid
LEFT JOIN media_property tp ON tp.mpid = ti.mpid
WHERE e.decision = 'pending_review'
ORDER BY e.confidence DESC
"""


class Decision(BaseModel):
    reviewer: str


def list_pending(con) -> list[dict]:
    cur = con.execute(PENDING_SQL)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def merge_mpids(con, keep: str, drop: str) -> None:
    """Move everything of `drop` under `keep`. Platform columns stay as they were."""
    for table in ("identifier", "ad_surface", "supply_edge", "tech_signal",
                  "attention_metric", "quality_signal", "advertiser_observation",
                  "observation"):
        con.execute(f"UPDATE {table} SET mpid = ? WHERE mpid = ?", [keep, drop])
    con.execute("UPDATE media_property SET status='merged', merged_into=? WHERE mpid=?",
                [keep, drop])


def decide(con, edge_id: str, accept: bool, reviewer: str) -> dict:
    row = con.execute(
        """SELECT e.decision, fi.mpid, ti.mpid
           FROM identity_edge e
           JOIN identifier fi ON fi.identifier_id = e.from_identifier
           JOIN identifier ti ON ti.identifier_id = e.to_identifier
           WHERE e.edge_id = ?""", [edge_id]).fetchone()
    if not row:
        raise HTTPException(404, "link not found")
    status, from_mpid, to_mpid = row
    if status != "pending_review":
        raise HTTPException(409, f"already {status}")
    con.execute("BEGIN")
    con.execute("UPDATE identity_edge SET decision=?, reviewed_by=? WHERE edge_id=?",
                ["approved" if accept else "rejected", reviewer, edge_id])
    merged = None
    if accept and from_mpid and to_mpid and from_mpid != to_mpid:
        first = dict(con.execute(
            "SELECT mpid, first_seen_at FROM media_property WHERE mpid IN (?, ?)",
            [from_mpid, to_mpid]).fetchall())
        keep, drop = sorted([from_mpid, to_mpid], key=lambda m: (first[m], m))
        merge_mpids(con, keep, drop)
        merged = {"keep": keep, "dropped": drop}
    con.execute("COMMIT")
    return {"edge_id": edge_id, "decision": "approved" if accept else "rejected",
            "merged": merged, "at": datetime.now(timezone.utc).isoformat()}


@app.get("/api/identity/pending")
def api_pending():
    """Freshest list from the write DB; the read copy while the run holds the lock."""
    try:
        with db.write_conn(retries=1, wait_s=0) as con:
            return list_pending(con)
    except db.WriteBusy:
        pass
    try:
        with db.read_conn() as con:
            return list_pending(con)
    except FileNotFoundError as e:
        raise HTTPException(503, str(e))


def _write(edge_id: str, accept: bool, d: Decision):
    try:
        with db.write_conn(retries=1) as con:
            result = decide(con, edge_id, accept, d.reviewer)
    except db.WriteBusy:
        raise HTTPException(423, "Nightly run in progress, try again in a few minutes")
    return result


@app.post("/api/identity/{edge_id}/accept")
def api_accept(edge_id: str, d: Decision):
    return _write(edge_id, True, d)


@app.post("/api/identity/{edge_id}/reject")
def api_reject(edge_id: str, d: Decision):
    return _write(edge_id, False, d)


PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Atlas · Identity review</title>
<style>
 body{font-family:system-ui,sans-serif;margin:24px;background:#0f1115;color:#e6e6e6}
 h1{font-size:20px} .muted{color:#9aa0a6;font-size:13px}
 table{border-collapse:collapse;width:100%;margin-top:12px}
 th,td{padding:8px 10px;border-bottom:1px solid #2a2e35;text-align:left;font-size:14px}
 th{color:#9aa0a6;font-weight:500} .conf{font-variant-numeric:tabular-nums}
 button{padding:6px 12px;border-radius:6px;border:0;cursor:pointer;margin-right:6px}
 .ok{background:#1f7a4d;color:#fff}.no{background:#8a2c2c;color:#fff}
 #msg{margin-top:10px;font-size:13px}
</style></head><body>
<h1>Identity review</h1>
<div class="muted">Pending fuzzy links. Accept merges the two MPIDs (older one is kept). Reject removes the suggestion.</div>
<label class="muted">Your name <input id="who" value=""></label>
<div id="msg"></div>
<table><thead><tr><th>Confidence</th><th>From</th><th>To</th><th>Key</th><th>Model</th><th></th></tr></thead>
<tbody id="rows"><tr><td colspan="6" class="muted">Loading…</td></tr></tbody></table>
<script>
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
async function load(){
  const r=await fetch('/api/identity/pending'); const tb=document.getElementById('rows');
  if(!r.ok){tb.innerHTML='<tr><td colspan=6>'+esc((await r.json()).detail)+'</td></tr>';return}
  const data=await r.json();
  if(!data.length){tb.innerHTML='<tr><td colspan=6 class=muted>Nothing pending.</td></tr>';return}
  tb.innerHTML=data.map(e=>`<tr><td class=conf>${(+e.confidence).toFixed(2)}</td>
   <td>${esc(e.from_name)}<div class=muted>${esc(e.from_type)}: ${esc(e.from_value)} · ${esc(e.from_mpid)}</div></td>
   <td>${esc(e.to_name)}<div class=muted>${esc(e.to_type)}: ${esc(e.to_value)} · ${esc(e.to_mpid)}</div></td>
   <td>${esc(e.match_key)}</td><td class=muted>${esc(e.model_version)}</td>
   <td><button class=ok onclick="act('${e.edge_id}','accept')">Accept</button>
       <button class=no onclick="act('${e.edge_id}','reject')">Reject</button></td></tr>`).join('');
}
async function act(id,what){
  const who=document.getElementById('who').value.trim(); const m=document.getElementById('msg');
  if(!who){m.textContent='Enter your name first.';return}
  const r=await fetch(`/api/identity/${id}/${what}`,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({reviewer:who})});
  const j=await r.json(); m.textContent=r.ok?`${what}ed ${id}. Shows on the dashboard after the next publish.`:j.detail;
  if(r.ok) document.querySelector(`button[onclick*="${id}"]`).closest('tr').remove();
}
load();
</script></body></html>"""


@app.get("/review", response_class=HTMLResponse)
def review_page():
    return PAGE
