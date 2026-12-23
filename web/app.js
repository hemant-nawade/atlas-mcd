/* Atlas terminal: one central screen for all 10 channels, a unique dashboard per channel tab. Vanilla JS + SVG. */
"use strict";
const S = { meta: null, week: null, tab: "all", rows: [], channels: [], sel: null, b: null, sort: "index",
            desc: true, filter: "", detailTab: "overview", reco: "cpft", detail: null };
const SC = ["reach", "attention", "quality", "monetization", "intent", "freshness"];
const SCL = { reach: "Reach", attention: "Attention", quality: "Quality", monetization: "Monetization",
              intent: "Intent", freshness: "Freshness" };
const COL = { reach: "#3b82f6", attention: "#a855f7", quality: "#22c55e", monetization: "#f59e0b",
              intent: "#ec4899", freshness: "#2dd4bf", index: "#e2e8f0" };
const MLABEL = { tranco_rank: "Tranco rank", seller_count: "Sellers", crux_lcp_p75: "LCP p75 ms",
  ad_slots_homepage_desktop: "Ad slots", feed_items_7d: "Posts 7d", wiki_pageviews_30d: "Wiki views 30d",
  connected_publishers: "Publishers", sellers_total: "Sellers.json", sellers_json_direct_share: "Direct %",
  sellers_json_completeness: "Complete %", news_mentions_7d: "News 7d", subscribers: "Subscribers",
  views_per_video: "Views/video", videos_per_month: "Videos/mo", avg_viewers: "Viewers", episode_count: "Episodes",
  trend_score: "Trend", avg_rating: "Rating", ratings_count: "Ratings", city: "City", kind: "Venue",
  venue_updated: "Updated", category: "Category" };
const EVL = { property_born: "new", monetization_on: "monetizing", seller_added: "+seller", seller_dropped: "−seller",
  sdk_added: "+SDK", tech_added: "+tech", rank_jump: "rank", attention_spike: "spike", quality_drop: "quality↓" };

const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const api = async (p, params = {}) => {
  const u = new URL(p, location.origin);
  Object.entries(params).forEach(([k, v]) => v != null && v !== "" && u.searchParams.set(k, v));
  const r = await fetch(u);
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.json();
};
function fmt(v, k) {
  if (v == null || v === "") return "–";
  if (typeof v !== "number") return esc(v);
  if (k && (k.endsWith("_share") || k.endsWith("completeness"))) return (v * 100).toFixed(0) + "%";
  if (k === "tranco_rank") return "#" + compact(v);
  if (k === "avg_rating") return v.toFixed(2);
  return compact(v);
}
function compact(v) {
  const a = Math.abs(v);
  if (a >= 1e9) return (v / 1e9).toFixed(1) + "B";
  if (a >= 1e6) return (v / 1e6).toFixed(1) + "M";
  if (a >= 1e4) return (v / 1e3).toFixed(0) + "K";
  if (a >= 1e3) return (v / 1e3).toFixed(1) + "K";
  return Number.isInteger(v) ? String(v) : v.toFixed(1);
}
function heat(v) {               // 0..100 -> red..amber..green background
  if (v == null) return "background:#1a2336;color:#6b7a94";
  const t = Math.max(0, Math.min(1, v / 100));
  const r = t < .5 ? 190 : Math.round(190 - (t - .5) * 2 * 160), g = t < .5 ? Math.round(60 + t * 2 * 110) : 170, b = 60;
  return `background:rgba(${r},${g},${b},.28);color:#eef4ff`;
}
const delta = (d) => d == null ? '<span class="muted">–</span>' :
  `<span class="${d > 0 ? "up" : d < 0 ? "down" : "muted"}">${d > 0 ? "▲" : d < 0 ? "▼" : ""}${Math.abs(d).toFixed(1)}</span>`;
const label = (code) => (S.meta.channels.find((c) => c.code === code) || {}).label || code;

/* ------------------------------------------------------------------ svg charts */
function spark(vals, w = 70, h = 18) {
  const v = vals.filter((x) => x != null);
  if (v.length < 2) return "";
  const mn = Math.min(...v), mx = Math.max(...v), r = mx - mn || 1;
  const pts = v.map((x, i) => `${(i / (v.length - 1)) * w},${h - 2 - ((x - mn) / r) * (h - 4)}`).join(" ");
  const c = v[v.length - 1] >= v[0] ? "#22c55e" : "#f43f5e";
  return `<svg width="${w}" height="${h}"><polyline fill="none" stroke="${c}" stroke-width="1.5" points="${pts}"/></svg>`;
}
function radar(scores, other, size = 190) {
  const c = size / 2, R = c - 26, n = SC.length;
  const pt = (i, v) => { const a = -Math.PI / 2 + (i * 2 * Math.PI) / n; return [c + Math.cos(a) * R * v / 100, c + Math.sin(a) * R * v / 100]; };
  let g = "";
  [25, 50, 75, 100].forEach((lv) => { g += `<polygon points="${SC.map((_, i) => pt(i, lv).join(",")).join(" ")}" fill="none" stroke="#1f2b42"/>`; });
  SC.forEach((k, i) => { const [x, y] = pt(i, 118); g += `<line x1="${c}" y1="${c}" x2="${pt(i, 100)[0]}" y2="${pt(i, 100)[1]}" stroke="#1f2b42"/><text x="${x}" y="${y + 3}" fill="#7f8ea8" font-size="10" text-anchor="middle">${SCL[k].slice(0, 5)}</text>`; });
  const poly = (s, col, op) => `<polygon points="${SC.map((k, i) => pt(i, s[k] ?? 50).join(",")).join(" ")}" fill="${col}" fill-opacity="${op}" stroke="${col}" stroke-width="1.5"/>`;
  if (other) g += poly(other, "#f59e0b", .12);
  g += poly(scores, "#2dd4bf", .25);
  return `<svg width="${size}" height="${size}">${g}</svg>`;
}
function lineChart(series, labels, { w = 380, h = 170, hidden = {} } = {}) {
  const pad = { l: 28, r: 8, t: 8, b: 18 };
  const all = series.filter((s) => !hidden[s.key]).flatMap((s) => s.values.filter((v) => v != null));
  if (!all.length || labels.length < 1) return '<div class="empty">Not enough history yet: snapshots build weekly.</div>';
  let mn = Math.min(...all), mx = Math.max(...all);
  if (mx - mn < 10) { mn -= 5; mx += 5; }
  mn = Math.max(0, Math.floor(mn / 10) * 10); mx = Math.min(100, Math.ceil(mx / 10) * 10);
  const X = (i) => pad.l + (labels.length === 1 ? (w - pad.l - pad.r) / 2 : (i / (labels.length - 1)) * (w - pad.l - pad.r));
  const Y = (v) => pad.t + (1 - (v - mn) / (mx - mn || 1)) * (h - pad.t - pad.b);
  let g = "";
  for (let v = mn; v <= mx; v += (mx - mn) / 4) g += `<line x1="${pad.l}" x2="${w - pad.r}" y1="${Y(v)}" y2="${Y(v)}" stroke="#18243a"/><text x="${pad.l - 4}" y="${Y(v) + 3}" fill="#6b7a94" font-size="9" text-anchor="end">${v.toFixed(0)}</text>`;
  labels.forEach((l, i) => { if (labels.length <= 8 || i % Math.ceil(labels.length / 8) === 0) g += `<text x="${X(i)}" y="${h - 4}" fill="#6b7a94" font-size="9" text-anchor="middle">${esc(l.slice(5))}</text>`; });
  series.forEach((s) => {
    if (hidden[s.key]) return;
    const pts = s.values.map((v, i) => (v == null ? null : `${X(i)},${Y(v)}`)).filter(Boolean);
    g += `<polyline fill="none" stroke="${s.color}" stroke-width="${s.key === "index" ? 2.4 : 1.4}" points="${pts.join(" ")}"/>`;
    s.values.forEach((v, i) => { if (v != null) g += `<circle cx="${X(i)}" cy="${Y(v)}" r="2.2" fill="${s.color}"><title>${s.name} ${labels[i]}: ${v}</title></circle>`; });
  });
  return `<svg width="100%" viewBox="0 0 ${w} ${h}">${g}</svg>`;
}
function bars(items, max = 100) {
  return `<div class="bars">${items.map((it) => `<div class="row"><span>${esc(it.label)}</span><div class="bar"><i style="width:${Math.max(0, Math.min(100, (it.value ?? 0) / max * 100))}%;background:${it.color || "#3b82f6"}"></i></div><span class="num">${it.value == null ? "–" : it.value.toFixed ? it.value.toFixed(1) : it.value}</span></div>`).join("")}</div>`;
}
function hist(vals) {
  const bins = new Array(10).fill(0);
  vals.forEach((v) => { if (v != null) bins[Math.min(9, Math.floor(v / 10))]++; });
  const mx = Math.max(...bins, 1), w = 260, h = 60;
  return `<svg width="100%" viewBox="0 0 ${w} ${h + 12}">${bins.map((b, i) => `<rect x="${i * 26 + 1}" y="${h - (b / mx) * h}" width="24" height="${(b / mx) * h}" fill="#2dd4bf" opacity=".55"><title>${i * 10}-${i * 10 + 10}: ${b}</title></rect><text x="${i * 26 + 13}" y="${h + 10}" fill="#6b7a94" font-size="8" text-anchor="middle">${i * 10}</text>`).join("")}</svg>`;
}

/* ------------------------------------------------------------------ boot */
async function boot() {
  S.meta = await api("/api/meta");
  if (S.meta.demo) { $("demoBadge").hidden = false; $("demoBadge").title = S.meta.demo; }
  $("week").innerHTML = S.meta.weeks.slice().reverse().map((w) => `<option>${w}</option>`).join("");
  S.week = S.meta.latest;
  $("week").onchange = (e) => { S.week = e.target.value; refresh(); };
  renderTabs();
  bind();
  await refresh();
  loadTicker();
  setInterval(() => ($("clock").textContent = new Date().toLocaleTimeString()), 1000);
  $("footInfo").textContent = `${S.meta.channels.reduce((a, c) => a + c.count, 0)} properties · ${S.meta.sources.filter((s) => s.status === "use").length} active sources · Atlas Index = ` +
    Object.entries(S.meta.index_weights).map(([k, v]) => `${v * 100}% ${k}`).join(" + ");
}
function renderTabs() {
  const t = [{ code: "all", label: "All Media", count: S.meta.channels.reduce((a, c) => a + c.count, 0) }, ...S.meta.channels];
  $("tabs").innerHTML = t.map((c) => `<button data-t="${c.code}" class="${S.tab === c.code ? "on" : ""}">${c.number ? c.number + ". " : ""}${esc(c.label)}<i>${c.count}</i></button>`).join("");
  $("tabs").querySelectorAll("button").forEach((b) => (b.onclick = () => { S.tab = b.dataset.t; renderTabs(); refresh(); }));
}
async function refresh() {
  const wb = document.querySelector(".p-watch .pb"); if (wb) { wb.scrollLeft = 0; wb.scrollTop = 0; }
  const [p, ch] = await Promise.all([api("/api/properties", { channel: S.tab === "all" ? null : S.tab, week: S.week, limit: 2000 }),
                                     api("/api/channels", { week: S.week })]);
  S.rows = p.rows; S.channels = ch.channels;
  const fi = $("footInfo"); if (fi && p.hidden_no_data != null) {
    fi.dataset.base = fi.dataset.base || fi.textContent;
    fi.textContent = fi.dataset.base + ` · ${p.hidden_no_data} not ranked yet (not enough real data)`;
  }
  renderOverview(); renderWatch(); loadReco();
  if (!S.sel && S.rows.length) select(S.rows[0].mpid);
}
async function loadTicker() {
  const ev = await api("/api/ticker", { limit: 80 });
  $("tickerTrack").innerHTML = ev.length ? ev.map((e) => {
    const d = e.detail || {}; let txt = EVL[e.event_type] || e.event_type, cls = "up";
    if (e.event_type === "rank_jump") { txt = `rank ${compact(d.from)}→${compact(d.to)}`; cls = d.direction === "up" ? "up" : "down"; }
    if (e.event_type === "seller_dropped" || e.event_type === "quality_drop") cls = "down";
    if (e.event_type === "attention_spike") txt = `${(MLABEL[d.metric] || d.metric)} +${Math.round((d.to / d.from - 1) * 100)}%`;
    if (e.event_type.startsWith("seller")) txt += ` ×${d.count}`;
    return `<span data-m="${e.mpid}"><b>${esc(e.display_name)}</b> <span class="${cls}">${esc(txt)}</span></span>`;
  }).join("") : '<span class="muted">No movement events yet: they appear from the second weekly snapshot.</span>';
  $("tickerTrack").querySelectorAll("span[data-m]").forEach((s) => (s.onclick = () => select(s.dataset.m)));
}

/* ------------------------------------------------------------------ overview (central vs per channel) */
function renderOverview() {
  const el = $("overview");
  if (S.tab === "all") {
    $("ovTitle").textContent = "Market overview · all channels"; $("ovHint").textContent = "avg score per channel";
    const cols = ["index", ...SC];
    let h = `<div class="heat"><div></div>${cols.map((c) => `<div class="hh">${c === "index" ? "Idx" : SCL[c].slice(0, 4)}</div>`).join("")}`;
    S.channels.forEach((c) => {
      h += `<div class="hl" data-t="${c.code}">${c.number}. ${esc(c.label)} <span class="muted">(${c.count})</span></div>`;
      cols.forEach((k) => { const v = k === "index" ? c.index : c.avg[k]; h += `<div class="hcell" data-t="${c.code}" style="${heat(v)}">${v == null ? "–" : v.toFixed(0)}</div>`; });
    });
    h += "</div>";
    const movers = S.rows.filter((r) => r.delta != null).sort((a, b) => b.delta - a.delta);
    h += `<h4>Top gainers</h4><div class="list">${movers.slice(0, 6).map(li).join("")}</div>`;
    h += `<h4>Top losers</h4><div class="list">${movers.slice(-6).reverse().map(li).join("")}</div>`;
    h += `<h4>Atlas Index distribution</h4>${hist(S.rows.map((r) => r.index))}`;
    el.innerHTML = h;
    el.querySelectorAll("[data-t]").forEach((x) => (x.onclick = () => { S.tab = x.dataset.t; renderTabs(); refresh(); }));
  } else {
    const c = S.channels.find((x) => x.code === S.tab) || { avg: {} };
    const meta = S.meta.channels.find((x) => x.code === S.tab);
    $("ovTitle").textContent = `${c.number}. ${c.label} dashboard`; $("ovHint").textContent = `owner: ${meta.owner}`;
    const keys = S.meta.key_metrics[S.tab] || [];
    const agg = keys.map((k) => {
      const v = S.rows.map((r) => r.key[k]).filter((x) => typeof x === "number");
      if (!v.length) return { k, v: null, n: 0 };
      v.sort((a, b) => a - b);
      const med = v[Math.floor(v.length / 2)];
      return { k, v: med, n: v.length };
    });
    let h = `<div class="kpis">
      <div class="kpi"><div class="k">Properties</div><div class="v">${c.count}</div></div>
      <div class="kpi"><div class="k">Avg Atlas Index</div><div class="v">${c.index ?? "–"} ${delta(c.delta)}</div></div>
      <div class="kpi"><div class="k">Avg confidence</div><div class="v">${c.confidence ?? "–"}</div></div>
      <div class="kpi"><div class="k">Events this week</div><div class="v">${c.events ?? 0}</div></div>
      ${agg.map((a) => `<div class="kpi"><div class="k">Median ${esc(MLABEL[a.k] || a.k)} <span class="muted">(${a.n})</span></div><div class="v">${fmt(a.v, a.k)}</div></div>`).join("")}
    </div>`;
    h += `<h4>Average six scores</h4>` + bars(SC.map((k) => ({ label: SCL[k], value: c.avg[k], color: COL[k] })));
    h += `<h4>Leaders</h4><div class="list">${S.rows.slice().sort((a, b) => (b.index ?? 0) - (a.index ?? 0)).slice(0, 5).map(li).join("")}</div>`;
    const mv = S.rows.filter((r) => r.delta != null).sort((a, b) => Math.abs(b.delta) - Math.abs(a.delta));
    h += `<h4>Biggest movers</h4><div class="list">${mv.slice(0, 5).map(li).join("")}</div>`;
    h += `<h4>Index distribution</h4>${hist(S.rows.map((r) => r.index))}`;
    el.innerHTML = h;
  }
  el.querySelectorAll(".list [data-m]").forEach((x) => (x.onclick = () => select(x.dataset.m)));
}
const li = (r) => `<div data-m="${r.mpid}"><span>${esc(r.name)} <span class="muted small">${esc(label(r.channel))}</span></span><span class="num">${r.index ?? "–"} ${delta(r.delta)}</span></div>`;

/* ------------------------------------------------------------------ watchlist */
function renderWatch() {
  const keys = S.tab === "all" ? [] : (S.meta.key_metrics[S.tab] || []);
  const f = S.filter.toLowerCase();
  let rows = S.rows.filter((r) => !f || r.name.toLowerCase().includes(f) || (r.category || "").includes(f));
  const kf = { name: (r) => r.name.toLowerCase(), index: (r) => r.index ?? -1, delta: (r) => r.delta ?? -999,
               confidence: (r) => r.confidence ?? -1 };
  const get = kf[S.sort] || (SC.includes(S.sort) ? (r) => r.scores[S.sort] ?? -1 : (r) => (typeof r.key[S.sort] === "number" ? r.key[S.sort] : -1));
  rows = rows.slice().sort((a, b) => (get(a) > get(b) ? 1 : get(a) < get(b) ? -1 : 0) * (S.desc ? -1 : 1));
  $("watchCount").textContent = `${rows.length} · ${S.week}`;
  const th = (k, t, cls = "") => `<th data-s="${k}" class="${cls}">${t}${S.sort === k ? (S.desc ? " ▾" : " ▴") : ""}</th>`;
  let h = `<thead><tr>${th("name", "Property", "l")}${S.tab === "all" ? '<th class="l">Channel</th>' : ""}${th("index", "Index")}${th("delta", "Δ wk")}<th>Trend</th>${SC.map((k) => th(k, SCL[k].slice(0, 4))).join("")}${th("confidence", "Conf")}${keys.map((k) => th(k, MLABEL[k] || k)).join("")}<th class="l">Events</th><th></th></tr></thead><tbody>`;
  rows.forEach((r) => {
    h += `<tr data-m="${r.mpid}" class="${S.sel === r.mpid ? "sel" : ""}"><td class="l" title="${esc(r.name)}">${esc(r.name)}${r.category ? ` <span class="muted small">${esc(r.category)}</span>` : ""}</td>`;
    if (S.tab === "all") h += `<td class="l muted">${esc(label(r.channel))}</td>`;
    h += `<td class="num"><b>${r.index ?? "–"}</b></td><td class="num">${delta(r.delta)}</td><td>${spark(r.spark)}</td>`;
    h += SC.map((k) => `<td><span class="sc" style="${heat(r.scores[k])}">${r.scores[k] == null ? "–" : r.scores[k].toFixed(0)}</span></td>`).join("");
    h += `<td class="num muted">${r.confidence ?? "–"}</td>${keys.map((k) => `<td class="num">${fmt(r.key[k], k)}</td>`).join("")}`;
    h += `<td class="l">${r.events.filter((e) => e !== "property_born").slice(0, 3).map((e) => `<span class="chip ev">${EVL[e] || e}</span>`).join("")}</td>`;
    h += `<td><button class="cmp" data-b="${r.mpid}" title="Compare as B">⇄</button></td></tr>`;
  });
  $("watch").innerHTML = h + "</tbody>";
  $("watch").querySelectorAll("th[data-s]").forEach((t) => (t.onclick = () => { const k = t.dataset.s; S.desc = S.sort === k ? !S.desc : k !== "name"; S.sort = k; renderWatch(); }));
  $("watch").querySelectorAll("tr[data-m]").forEach((tr) => (tr.onclick = (e) => { if (!e.target.dataset.b) select(tr.dataset.m); }));
  $("watch").querySelectorAll("[data-b]").forEach((b) => (b.onclick = () => setB(b.dataset.b)));
}

/* ------------------------------------------------------------------ property detail */
async function select(mpid) {
  S.sel = mpid;
  document.querySelectorAll("#watch tr").forEach((tr) => tr.classList.toggle("sel", tr.dataset.m === mpid));
  try { S.detail = await api(`/api/property/${mpid}`); } catch (e) { $("detail").innerHTML = `<div class="empty">${esc(e.message)}</div>`; return; }
  renderDetail(); renderCompare();
}
function renderDetail() {
  const d = S.detail; if (!d) return;
  $("dTitle").textContent = `${d.name} · ${d.channel_label}`;
  $("dProof").innerHTML = `proof: <span class="num">${esc(d.snapshot_id || "–")}</span>`;
  const tabs = [["overview", "Overview"], ["chart", "Chart"], ["sellers", `Sellers (${d.sellers.length})`], ["events", `Events (${d.events.length})`],
                ["identity", `Identity (${d.identifiers.length})`], ["facts", "Raw facts"]];
  $("dTabs").innerHTML = tabs.map(([k, t]) => `<button data-k="${k}" class="${S.detailTab === k ? "on" : ""}">${t}</button>`).join("");
  $("dTabs").querySelectorAll("button").forEach((b) => (b.onclick = () => { S.detailTab = b.dataset.k; renderDetail(); }));
  const prev = d.history.length > 1 ? d.history[d.history.length - 2].index : null;
  const dd = prev != null && d.index != null ? d.index - prev : null;
  let h = `<div class="dhead"><div><h2>${esc(d.name)}</h2><div class="muted">${esc(d.channel_label)} · ${esc(d.type)}${d.category ? " · " + esc(d.category) : ""} · <span class="num">${esc(d.mpid)}</span></div></div>
    <div class="px">${d.index ?? "–"}<small>${delta(dd)} <span class="muted">Atlas Index · conf ${d.scores?.confidence ?? "–"}</span></small></div></div>`;
  const t = S.detailTab;
  if (t === "overview") {
    h += `<div class="two"><div>${radar(d.scores || {})}</div><div>${bars(SC.map((k) => ({ label: SCL[k], value: d.scores?.[k], color: COL[k] })))}
      <div class="muted small">model ${esc(d.scores?.model_version || "–")} · week ${esc(d.week || "–")}</div></div></div>`;
    h += `<h4>Key data</h4><div class="kv">${Object.entries(d.key).map(([k, v]) => `<div><span>${esc(MLABEL[k] || k)}</span><span class="num">${fmt(v, k)}</span></div>`).join("")}
      <div><span>Direct sellers</span><span class="num">${d.state.direct_sellers ?? "–"} / ${d.state.seller_count ?? "–"}</span></div>
      <div><span>Ad slots (desktop / mobile)</span><span class="num">${d.state.ad_surfaces?.desktop ?? "–"} / ${d.state.ad_surfaces?.mobile ?? "–"}</span></div>
      <div><span>Last content change</span><span class="num">${esc((d.state.last_content_change || "–").slice(0, 10))}</span></div>
      <div><span>First seen</span><span class="num">${esc(String(d.first_seen_at).slice(0, 10))}</span></div></div>`;
    h += `<h4>Ad tech</h4>${d.tech.length ? d.tech.map((x) => `<span class="chip">${esc(x.tech_name)} <span class="muted">${esc(x.category)}</span></span>`).join(" ") : '<span class="muted">none detected</span>'}`;
    const PL = { web: "Web", ios: "iOS", android: "Android", other: "Other" };
    h += `<h4>Metrics</h4><table class="mini"><tr><th>Surface</th><th>Metric</th><th>Value</th><th>Unit</th><th>Type</th><th>Source</th></tr>${[...d.metrics, ...d.quality].map((m) => `<tr><td class="muted">${esc(PL[m.platform] || m.platform || "")}</td><td>${esc(MLABEL[m.name] || m.name)}</td><td class="num">${fmt(m.value, m.name)}</td><td class="muted">${esc(m.unit)}</td><td>${m.measured ? '<span class="chip ok">measured</span>' : '<span class="chip ev">modeled</span>'}</td><td class="muted">${esc(m.source)}</td></tr>`).join("")}</table>`;
    h += `<h4>Peers (same channel, closest index)</h4><div class="list">${d.peers.map((p) => `<div data-m="${p.mpid}"><span>${esc(p.name)}</span><span class="num">${p.index} ${delta(p.delta)}</span></div>`).join("")}</div>`;
  } else if (t === "chart") {
    S.hidden = S.hidden || { attention: true, intent: true, freshness: true };
    const labels = d.history.map((x) => x.week);
    const series = [{ key: "index", name: "Atlas Index", color: COL.index, values: d.history.map((x) => x.index) },
      ...SC.map((k) => ({ key: k, name: SCL[k], color: COL[k], values: d.history.map((x) => x.scores?.[k] ?? null) }))];
    h += `<div class="legend">${series.map((s) => `<span data-k="${s.key}" class="${S.hidden[s.key] ? "off" : ""}" style="color:${s.color}">■ ${s.name}</span>`).join("")}</div>`;
    h += lineChart(series, labels, { hidden: S.hidden });
    h += `<h4>Weekly snapshots</h4><table class="mini"><tr><th>Week</th><th>Index</th>${SC.map((k) => `<th>${SCL[k].slice(0, 4)}</th>`).join("")}<th>Snapshot</th></tr>${d.history.slice().reverse().map((x) => `<tr><td>${x.week}</td><td class="num">${x.index ?? "–"}</td>${SC.map((k) => `<td class="num">${x.scores?.[k] ?? "–"}</td>`).join("")}<td class="muted small">${esc(x.snapshot_id)}</td></tr>`).join("")}</table>`;
  } else if (t === "sellers") {
    h += d.sellers.length ? `<table class="mini"><tr><th>Ad system</th><th>Seller ID</th><th>Type</th><th>Seller name</th><th>File</th><th>Since</th></tr>${d.sellers.map((s) => `<tr><td>${esc(s.ad_system_domain)}</td><td class="num small">${esc(s.seller_id)}</td><td><span class="chip ${s.relationship === "DIRECT" ? "ok" : ""}">${s.relationship}</span></td><td>${esc(s.seller_name || "")} <span class="muted small">${esc(s.seller_type || "")}</span></td><td class="muted">${esc(s.source_file || "")}</td><td class="muted small">${esc(String(s.first_seen_at).slice(0, 10))}</td></tr>`).join("")}</table>` : '<div class="empty">No ads.txt / app-ads.txt sellers found.</div>';
  } else if (t === "events") {
    h += d.events.length ? `<div class="tl">${d.events.map((e) => `<div><b>${esc(e.type)}</b> <span class="muted">${esc(e.week)}</span><br><span class="small">${esc(JSON.stringify(e.detail))}</span><br><span class="muted small">${esc(e.snapshot_id)}</span></div>`).join("")}</div>` : '<div class="empty">No events.</div>';
  } else if (t === "identity") {
    h += `<h4>Identifiers (one MPID)</h4><table class="mini">${d.identifiers.map((i) => `<tr><td class="muted">${esc(i.key_type)}</td><td class="num small">${esc(i.key_value)}</td></tr>`).join("")}</table>`;
    h += `<h4>Identity links</h4><table class="mini"><tr><th>Rule</th><th>From</th><th>To</th><th>Conf</th><th>Decision</th></tr>${d.identity_edges.map((e) => `<tr><td>${esc(e.match_key)}</td><td class="small">${esc(e.a)}</td><td class="small">${esc(e.b)}</td><td class="num">${e.confidence}</td><td><span class="chip ${e.decision === "auto_merged" ? "ok" : "ev"}">${esc(e.decision)}</span></td></tr>`).join("")}</table>`;
  } else {
    h += `<table class="mini"><tr><th>Field</th><th>Value</th><th>Valid from → to</th><th>Source</th><th>Raw file</th></tr>${d.observations.map((o) => `<tr><td>${esc(o.field)}</td><td class="small" title="${esc(o.value)}">${esc(String(o.value ?? "").slice(0, 40))} <span class="muted">${esc(o.unit || "")}</span></td><td class="small muted">${esc(String(o.valid_from).slice(0, 10))} → ${esc(o.valid_to ? String(o.valid_to).slice(0, 10) : "now")}</td><td class="muted">${esc(o.source_id)}${o.commercial_ok === false ? ' <span class="chip bad">non-commercial</span>' : ""}</td><td class="muted small">${esc((o.bronze_path || "").split("/").slice(-2).join("/"))}</td></tr>`).join("")}</table>`;
  }
  $("detail").innerHTML = h;
  $("detail").querySelectorAll(".legend span").forEach((s) => (s.onclick = () => { S.hidden[s.dataset.k] = !S.hidden[s.dataset.k]; renderDetail(); }));
  $("detail").querySelectorAll(".list [data-m]").forEach((x) => (x.onclick = () => select(x.dataset.m)));
}

/* ------------------------------------------------------------------ compare */
async function setB(mpid) { S.b = await api(`/api/property/${mpid}`); renderCompare(); }
function renderCompare() {
  const A = S.detail, B = S.b;
  if (!A || !B) { $("compare").innerHTML = `<div class="empty">A: ${esc(A?.name || "select a row")} · B: click ⇄ on another row</div>`; return; }
  const rowsHtml = SC.map((k) => {
    const a = A.scores?.[k], b = B.scores?.[k];
    return `<div class="row" style="grid-template-columns:90px 1fr 1fr 70px"><span>${SCL[k]}</span>
      <div class="bar"><i style="width:${a ?? 0}%;background:#2dd4bf"></i></div><div class="bar"><i style="width:${b ?? 0}%;background:#f59e0b"></i></div>
      <span class="num">${a?.toFixed?.(0) ?? "–"} / ${b?.toFixed?.(0) ?? "–"}</span></div>`;
  }).join("");
  const keys = [...new Set([...Object.keys(A.key), ...Object.keys(B.key)])];
  $("compare").innerHTML = `<div class="two" style="grid-template-columns:150px 1fr">
     <div>${radar(A.scores || {}, B.scores || {}, 150)}</div>
     <div><div class="small"><span style="color:#2dd4bf">■ ${esc(A.name)}</span> (${A.index}) vs <span style="color:#f59e0b">■ ${esc(B.name)}</span> (${B.index})</div>
       <div class="bars">${rowsHtml}</div>
       <table class="mini">${keys.map((k) => `<tr><td class="muted">${esc(MLABEL[k] || k)}</td><td class="num">${fmt(A.key[k], k)}</td><td class="num">${fmt(B.key[k], k)}</td></tr>`).join("")}</table>
       <div class="muted small">proof: ${esc(A.snapshot_id)} · ${esc(B.snapshot_id)}</div></div></div>`;
}

/* ------------------------------------------------------------------ recommendation */
async function loadReco() {
  const r = await api("/api/recommend", { metric: S.reco, channel: S.tab === "all" ? null : S.tab, limit: 10 });
  let h = `<div class="muted small">${esc(r.method)}</div>`;
  if (S.tab === "all") h += `<h4>Best channels</h4>` + bars(r.channels.slice(0, 5).map((c) => ({ label: c.label, value: c.fit, color: "#a855f7" })));
  h += `<h4>Best properties</h4><table class="mini"><tr><th>#</th><th>Property</th><th>Fit</th><th>Why</th></tr>${r.properties.map((p, i) => `<tr data-m="${p.mpid}" style="cursor:pointer"><td>${i + 1}</td><td>${esc(p.name)} <span class="muted small">${esc(label(p.channel))}</span></td><td class="num">${p.fit}</td><td class="small muted">${p.why.join(", ")}</td></tr>`).join("")}</table>`;
  if (r.supply_paths.length) h += `<h4>Supply paths (SSP / exchange) reaching the best fits</h4><table class="mini"><tr><th>Ad system</th><th>Properties</th><th>Direct</th><th>Fit</th></tr>${r.supply_paths.slice(0, 6).map((s) => `<tr><td>${esc(s.ad_system)}</td><td class="num">${s.properties}</td><td class="num">${Math.round(s.direct_share * 100)}%</td><td class="num">${s.fit}</td></tr>`).join("")}</table>`;
  h += `<h4>Simulate this plan (Mesa)</h4><div class="small">Top <select id="simN"><option>3</option><option selected>5</option><option>10</option></select> properties ·
    ₹<input id="simBudget" value="200000" size="8"> each · CPM ₹<input id="simCpm" placeholder="rate card" size="6"> · conv. rate <input id="simCr" placeholder="e.g. 0.002" size="6"> · <input id="simDays" value="14" size="2"> days <button id="simBtn">Simulate</button></div><div class="muted small">CPM and conversion rate are your real numbers (no built-in guesses).</div><div id="simOut"></div>`;
  $("reco").innerHTML = h;
  $("reco").querySelectorAll("[data-m]").forEach((x) => (x.onclick = () => select(x.dataset.m)));
  $("simBtn").onclick = () => runSim(r.properties);
}

async function runSim(props) {
  const n = +$("simN").value, budget = +$("simBudget").value || 200000, days = +$("simDays").value || 14;
  const cpm = +$("simCpm").value, cr = +$("simCr").value;
  if (!cpm || !cr) { $("simOut").innerHTML = '<div class="muted small">Enter the real CPM (₹) and conversion rate first.</div>'; return; }
  $("simOut").innerHTML = '<div class="muted small">simulating…</div>';
  try {
    const res = await fetch("/api/simulate", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ days, conversion_rate: cr, plan: props.slice(0, n).map((p) => ({ mpid: p.mpid, budget_inr: budget, cpm_inr: cpm })) }) });
    const r = await res.json();
    if (!res.ok || r.error) throw new Error(r.detail || r.error || res.statusText);
    const t = r.totals, inr = (v) => (v == null ? "–" : "₹" + compact(v));
    $("simOut").innerHTML = `<table class="mini"><tr><th>Spent</th><th>Impr.</th><th>Reach</th><th>Freq</th><th>Conv.</th><th>₹/conv</th></tr>
      <tr><td class="num">${inr(t.spent_inr)}</td><td class="num">${compact(t.impressions)}</td><td class="num">${t.reach_pct}%</td><td class="num">${t.avg_frequency}</td><td class="num">${compact(t.conversions)}</td><td class="num">${inr(t.cost_per_conversion_inr)}</td></tr></table>
      <table class="mini"><tr><th>Property</th><th>Spent</th><th>Impr.</th><th>Conv.</th><th>₹/conv</th></tr>${r.properties.map((p) => `<tr><td>${esc(p.name)}</td><td class="num">${inr(p.spent_inr)}</td><td class="num">${compact(p.impressions)}</td><td class="num">${compact(p.conversions)}</td><td class="num">${inr(p.cost_per_conversion_inr)}</td></tr>`).join("")}</table>
      <div class="muted small">${esc(r.assumptions.note)} · ${esc(r.assumptions.engine)} · population ${compact(r.population)}</div>`;
  } catch (e) { $("simOut").innerHTML = `<div class="muted small">${esc(e.message)}</div>`; }
}

/* ------------------------------------------------------------------ ask */
async function ask(qtext) {
  const log = $("chatLog");
  log.insertAdjacentHTML("beforeend", `<div class="q">› ${esc(qtext)}</div>`);
  try {
    const r = await api("/api/ask", { q: qtext });
    log.insertAdjacentHTML("beforeend", `<div class="a">${esc(r.answer)}<div class="muted small">${esc(r.method || "")}</div>${r.citations.length ? `<div class="cit">${r.citations.slice(0, 12).map((c) => `<span class="chip" data-s="${esc(c)}">${esc(c)}</span>`).join("")}</div>` : ""}</div>`);
    log.querySelectorAll(".cit [data-s]").forEach((c) => (c.onclick = () => select(c.dataset.s.replace(/^snap_\d+w\d+_/, ""))));
    if (r.mpid) select(r.mpid);
  } catch (e) { log.insertAdjacentHTML("beforeend", `<div class="a">${esc(e.message)}</div>`); }
  log.scrollTop = log.scrollHeight;
}

/* ------------------------------------------------------------------ bindings */
function bind() {
  $("filter").oninput = (e) => { S.filter = e.target.value; renderWatch(); };
  $("askForm").onsubmit = (e) => { e.preventDefault(); const v = $("askInput").value.trim(); if (v) { ask(v); $("askInput").value = ""; } };
  $("recoSeg").querySelectorAll("button").forEach((b) => (b.onclick = () => {
    S.reco = b.dataset.m; $("recoSeg").querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b)); loadReco(); }));
  $("csvBtn").onclick = () => {
    const keys = S.tab === "all" ? [] : (S.meta.key_metrics[S.tab] || []);
    const head = ["mpid", "name", "channel", "index", "delta", ...SC, "confidence", ...keys, "snapshot_id"];
    const lines = [head.join(",")].concat(S.rows.map((r) => [r.mpid, `"${r.name.replace(/"/g, '""')}"`, r.channel, r.index, r.delta,
      ...SC.map((k) => r.scores[k]), r.confidence, ...keys.map((k) => r.key[k]), r.snapshot_id].join(",")));
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" }));
    a.download = `atlas_${S.tab}_${S.week}.csv`; a.click();
  };
  const sug = $("suggest");
  $("search").oninput = async (e) => {
    const v = e.target.value.trim();
    if (v.length < 2) { sug.style.display = "none"; return; }
    const r = await api("/api/properties", { search: v, week: S.week, limit: 12 });
    sug.innerHTML = r.rows.map((x) => `<div data-m="${x.mpid}">${esc(x.name)} <span class="muted small">${esc(label(x.channel))} · ${x.index}</span></div>`).join("") || '<div class="muted">no match</div>';
    sug.style.display = "block";
    sug.querySelectorAll("[data-m]").forEach((d) => (d.onclick = () => { sug.style.display = "none"; $("search").value = ""; select(d.dataset.m); }));
  };
  document.addEventListener("keydown", (e) => { if (e.key === "/" && document.activeElement.tagName !== "INPUT") { e.preventDefault(); $("search").focus(); } });
  document.addEventListener("click", (e) => { if (!e.target.closest(".search")) sug.style.display = "none"; });
  ["top 10 apps", "which news sites added sellers", "rank jumps in open web", "hindi news sites using prebid"].forEach((x) =>
    $("chatLog").insertAdjacentHTML("beforeend", `<span class="chip" style="cursor:pointer" data-q="${x}">${x}</span> `));
  $("chatLog").querySelectorAll("[data-q]").forEach((c) => (c.onclick = () => ask(c.dataset.q)));
}
boot().catch((e) => { document.querySelector(".grid").innerHTML = `<div class="empty" style="grid-column:1/-1">Could not load Atlas: ${esc(e.message)}</div>`; });
