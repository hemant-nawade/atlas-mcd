"""OFFLINE DEMO: runs the real connectors, loader, snapshots and scoring against a FAKE internet.

Every number produced here is synthetic. It exists so the frontend and the pipeline can be tried without keys
or network, and so tests can check the full chain. It writes to data_demo/, never to data/.
Real data: `python -m atlas run` (see docs/RUNBOOK.md).
"""
from __future__ import annotations

import gzip
import hashlib
import io
import json
import re
import zipfile
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, unquote, urlparse

from . import settings, storage


def rnd(*parts) -> float:
    return int(hashlib.md5("|".join(map(str, parts)).encode()).hexdigest()[:8], 16) / 0xFFFFFFFF


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())[:20] or "x"


AD_SYSTEMS = ["google.com", "pubmatic.com", "rubiconproject.com", "openx.com", "appnexus.com", "indexexchange.com",
              "media.net", "criteo.com", "triplelift.com", "amazon-adsystem.com", "taboola.com", "outbrain.com",
              "inmobi.com", "unity3d.com", "applovin.com", "smaato.com", "teads.tv", "colombiaonline.com"]
TECHS = ["prebid.js", "pbjs.que", "securepubads.g.doubleclick.net/tag/js/gpt.js", "pagead2.googlesyndication.com",
         "cdn.taboola.com", "widgets.outbrain.com", "static.clmbtech.com", "cdn.cookielaw.org",
         "googletagmanager.com/gtag", "scorecardresearch.com", "imasdk.googleapis.com", "amazon-adsystem.com/aax2"]


class FakeResponse:
    def __init__(self, status=200, content=b"", url="", headers=None):
        self.status_code = status
        self.content = content if isinstance(content, bytes) else content.encode()
        self.url = url
        self.headers = headers or {}

    @property
    def text(self):
        return self.content.decode("utf-8", "replace")

    def json(self):
        return json.loads(self.content)

    def iter_content(self, n):
        for i in range(0, len(self.content), n):
            yield self.content[i:i + n]


class FakeInternet:
    """A requests.Session stand-in. `week` (0..n) makes the numbers move between runs."""

    def __init__(self, seeds, week: int):
        self.headers = {}
        self.week = week
        self.seeds = seeds
        self.domains = sorted({s.domain for s in seeds.rows if s.domain})

    # ------------------------------------------------------------------ helpers
    def sellers_for(self, domain, file="ads"):
        out = []
        n = 4 + int(rnd(domain, file, "n") * 10)
        for i, a in enumerate(AD_SYSTEMS):
            if rnd(domain, file, a) < n / len(AD_SYSTEMS):
                rel = "DIRECT" if rnd(domain, a, "rel") < 0.45 else "RESELLER"
                sid = f"pub-{int(rnd(domain, a) * 1e9)}"
                out.append((a, sid, rel))
        # movement: one seller added in week 2 for a third of sites, one dropped in week 3 for a sixth
        if self.week >= 2 and rnd(domain, "add") < 0.33:
            out.append(("vdo.ai", f"vd-{int(rnd(domain, 'vdo') * 1e6)}", "DIRECT"))
        if self.week >= 3 and rnd(domain, "drop") < 0.17 and len(out) > 2:
            out = out[1:]
        return out

    def rank(self, domain):
        base = int(10 ** (2 + rnd(domain, "rank") * 3.5))
        jump = 0.45 if (self.week >= 3 and rnd(domain, "jump") < 0.08) else 1.0
        return max(1, int(base * jump * (1 + 0.08 * (rnd(domain, self.week) - 0.5))))

    # ------------------------------------------------------------------ router
    def request(self, method, url, params=None, data=None, json=None, headers=None, **kw):
        u = urlparse(url)
        host, path = u.netloc.lower(), u.path
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if isinstance(params, dict):
            q.update({k: str(v) for k, v in params.items()})
        elif isinstance(params, list):
            for k, v in params:
                q.setdefault(k, str(v))
        R = lambda body, st=200: FakeResponse(st, body if isinstance(body, (bytes, str)) else
                                              __import__("json").dumps(body), url)
        if path.endswith("/robots.txt"):
            return R("", 404)
        if host == "tranco-list.eu":
            if path == "/top-1m-id":
                return R(f"DEMO{self.week}")
            buf = io.BytesIO()
            ranks = sorted(((self.rank(d), d) for d in self.domains))
            extra = [(5000 + i * 37, f"demo-discovered-{i}.in") for i in range(12)]
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr("top-1m.csv", "\n".join(f"{r},{d}" for r, d in sorted(ranks + extra)))
            return R(buf.getvalue())
        if path.endswith("/ads.txt") or path.endswith("/app-ads.txt"):
            d = storage.norm_domain(host)
            kind = "app" if "app-ads" in path else "ads"
            if rnd(d, kind, "missing") < 0.12:
                return R("not found", 404)
            lines = [f"{a}, {s}, {r}" + (", f08c47fec0942fa0" if a == "google.com" else "")
                     for a, s, r in self.sellers_for(d, kind)]
            lines.insert(0, f"OWNERDOMAIN={d}")
            if rnd(d, "bad") < 0.3:
                lines.append("this line is broken")
            return R("\n".join(lines))
        if path.endswith("/sellers.json"):
            a = storage.norm_domain(host)
            a = "google.com" if "google" in a else a
            sellers = []
            for d in self.domains:
                for kind in ("ads", "app"):
                    for aa, sid, rel in self.sellers_for(d, kind):
                        if aa == a:
                            sellers.append({"seller_id": sid, "name": d.split(".")[0].title() + " Media",
                                            "domain": d, "seller_type": "PUBLISHER" if rel == "DIRECT" else "INTERMEDIARY"})
            sellers += [{"seller_id": f"x{i}", "seller_type": "PUBLISHER", "is_confidential": 1} for i in range(40)]
            return R({"version": "1.0", "sellers": sellers})
        if host.endswith("commoncrawl.org"):
            if "collinfo" in path:
                return R([{"id": "CC-MAIN-2026-49"}])
            d = q.get("url", "").split("/")[0]
            n = int(rnd(d, "cc") * 500)
            return R("\n".join(__import__("json").dumps({"url": f"https://{d}/p{i}", "languages": "eng,hin"
                                                          if i % 3 else "hin"}) for i in range(n)))
        if host == "chromeuxreport.googleapis.com":
            d = storage.norm_domain(json["origin"])
            if rnd(d, "crux") < 0.15:
                return R({"error": "not found"}, 404)
            return R({"record": {"metrics": {
                "largest_contentful_paint": {"percentiles": {"p75": int(1500 + rnd(d, "lcp", self.week) * 3500)}},
                "interaction_to_next_paint": {"percentiles": {"p75": int(100 + rnd(d, "inp") * 400)}},
                "cumulative_layout_shift": {"percentiles": {"p75": f"{rnd(d, 'cls') * 0.3:.2f}"}}}}})
        if host == "rss.marketingtools.apple.com":
            return R({"feed": {"results": [{"id": str(9000 + i), "name": f"India Pod {i}"} for i in range(12)]}})
        if host == "itunes.apple.com" and (q.get("media") == "podcast" or path.endswith("/lookup")):
            ids = q.get("id", "").split(",") if q.get("id") else [str(int(rnd(q.get("term", "")) * 1e6))]
            names = [f"India Pod {int(i) - 9000}" if q.get("id") else q.get("term", "pod") for i in ids]
            return R({"results": [{"kind": "podcast", "collectionId": int(i), "collectionName": n,
                                   "artistName": f"{n} Media", "feedUrl": f"https://feeds.example-pod.in/{slug(n)}.xml",
                                   "trackCount": int(20 + rnd(n) * 400) + self.week, "primaryGenreName": "News",
                                   "releaseDate": (storage.now_utc() - timedelta(days=int(rnd(n, self.week) * 10))).isoformat()}
                                  for i, n in zip(ids, names)]})
        if host == "itunes.apple.com":
            term = q.get("term", "app")
            s = slug(term)
            seed = next((x for x in self.seeds.rows if x.app_name == term), None)
            dev = (seed.domain if seed and seed.domain else f"{s}.in")
            return R({"results": [{"trackId": int(rnd(s) * 1e9), "bundleId": f"com.{s}.ios", "trackName": term,
                                   "sellerName": f"{term} Pvt Ltd", "sellerUrl": f"https://www.{dev}",
                                   "primaryGenreName": "Games" if seed and seed.category == "gaming" else "Lifestyle",
                                   "averageUserRating": round(3.4 + rnd(s, "r") * 1.5, 2),
                                   "userRatingCount": int(rnd(s, "c") * 2e6 * (1 + 0.05 * self.week)),
                                   "version": f"{1 + int(rnd(s) * 9)}.{self.week}",
                                   "currentVersionReleaseDate": (storage.now_utc() - timedelta(days=int(rnd(s, self.week) * 20))).isoformat()}]})
        if host == "www.googleapis.com" and path.endswith("/channels"):
            h = q.get("forHandle", "")
            if rnd(h, "yt404") < 0.05:
                return R({"items": []})
            cid = "UC" + hashlib.md5(h.encode()).hexdigest()[:22]
            subs = int(10 ** (5 + rnd(h) * 3) * (1 + 0.02 * self.week))
            if self.week >= 3 and rnd(h, "viral") < 0.1:
                subs = int(subs * 1.7)
            vids = int(200 + rnd(h, "v") * 5000)
            return R({"items": [{"id": cid, "snippet": {"title": h.strip("@"), "country": "IN"},
                                 "statistics": {"subscriberCount": str(subs), "viewCount": str(subs * 180),
                                                "videoCount": str(vids)},
                                 "contentDetails": {"relatedPlaylists": {"uploads": "UU" + cid[2:]}}}]})
        if host == "www.googleapis.com" and path.endswith("/playlistItems"):
            return R({"items": [{"contentDetails": {"videoPublishedAt": (storage.now_utc() - timedelta(days=i * 3 + 1)).isoformat()}}
                                for i in range(10)]})
        if host == "id.twitch.tv":
            return R({"access_token": "demo", "expires_in": 3600})
        if host == "api.twitch.tv":
            return R({"data": [{"user_login": f"desi_streamer_{i}", "user_name": f"DesiStreamer{i}",
                                "viewer_count": int(200 + rnd(i, self.week) * 9000), "game_name": "BGMI",
                                "language": "hi", "started_at": storage.now_utc().isoformat()} for i in range(30)]})
        if host == "api.podcastindex.org":
            if "trending" in path:
                return R({"feeds": [{"id": 1000 + i, "url": f"https://feeds.demo/hi{i}.xml", "title": f"Hindi Show {i}",
                                     "language": "hi", "categories": {"1": "Society"}, "trendScore": 9 - i % 9,
                                     "newestItemPublishTime": int((storage.now_utc() - timedelta(days=i % 9)).timestamp()),
                                     "episodeCount": 20 + i * 3} for i in range(15)]})
            term = q.get("q", "")
            return R({"feeds": [{"id": int(rnd(term) * 1e6), "url": f"https://feeds.demo/{slug(term)}.xml", "title": term,
                                 "language": "en", "categories": {"1": "Business"}, "episodeCount": int(50 + rnd(term) * 400),
                                 "newestItemPublishTime": int((storage.now_utc() - timedelta(days=int(rnd(term, 'n') * 10))).timestamp()),
                                 "link": f"https://{slug(term)}.in"}]})
        if host == "wikimedia.org":
            title = unquote(path.split("/user/")[1].split("/")[0])
            if rnd(title, "wiki") < 0.2:
                return R({"type": "not_found"}, 404)
            base = int(10 ** (2 + rnd(title) * 3))
            return R({"items": [{"views": int(base * (1 + 0.04 * self.week))} for _ in range(30)]})
        if host == "api.gdeltproject.org":
            qq = q.get("query", "")
            return R({"timeline": [{"data": [{"value": int(rnd(qq, d, self.week) * 60)} for d in range(7)]}]})
        if host == "overpass-api.de":
            city = re.search(r'area\["name"="([^"]+)"', (data or {}).get("data", "")).group(1)
            els = []
            for k, tag in (("mall", {"shop": "mall"}), ("cinema", {"amenity": "cinema"}),
                           ("metro_station", {"station": "subway"})):
                for i in range(3):
                    els.append({"type": "way", "id": int(rnd(city, k, i) * 1e9), "center": {"lat": 19, "lon": 72},
                                "timestamp": "2026-10-01T00:00:00Z", "version": 3,
                                "tags": {**tag, "name": f"{city} {k.replace('_', ' ').title()} {i + 1}"}})
            return R({"elements": els})
        if host in ("easylist.to", "easylist-downloads.adblockplus.org"):
            return R("[Adblock Plus 2.0]\n! demo list\n||doubleclick.net^\n||googlesyndication.com^\n"
                     "||adnxs.com^$third-party\n||taboola.com^\n||amazon-adsystem.com^\n@@||example.com^\n"
                     "##.ad-banner\n||onlyhere.com^$domain=x.in\n")
        if path in ("", "/") or path.endswith("/"):
            d = storage.norm_domain(host)
            name = d.split(".")[0].title()
            body = (f"<html lang='en'><head><title>{name} – latest news and updates</title>"
                    f"<meta name='description' content='{name} brings you breaking news, business and sports.'>")
            for i, t in enumerate(TECHS):
                if rnd(d, t) < (0.55 if i < 4 else 0.3) or (self.week >= 2 and i == 0 and rnd(d, "pb") < 0.2):
                    body += f"<script src='https://{t}'></script>"
            if rnd(d, "rss") < 0.7:
                body += f"<link rel='alternate' type='application/rss+xml' href='/feed.xml'>"
            return R(body + "</head><body>news</body></html>")
        if path.endswith(".xml"):
            items = "".join(f"<item><pubDate>{(storage.now_utc() - timedelta(hours=i * 7)).strftime('%a, %d %b %Y %H:%M:%S +0000')}</pubDate></item>"
                            for i in range(int(5 + rnd(host) * 40)))
            return R(f"<rss><channel>{items}</channel></rss>")
        return R("", 404)

    def get(self, url, **kw):
        return self.request("GET", url, **kw)


def build(weeks: int = 4, out_dir=None) -> dict:
    """Simulate `weeks` weekly runs ending this week. Returns a summary."""
    import os
    import shutil

    from . import db, load, snapshot
    from .connectors import ORDER, PlaywrightAuditConnector
    from .seeds import Seeds

    base = out_dir or (settings.ROOT / "data_demo")
    if os.path.exists(base):
        shutil.rmtree(base)
    for name, sub in (("DATA", ""), ("BRONZE", "bronze"), ("SILVER", "silver"), ("STATE", "state"), ("LOGS", "logs")):
        setattr(settings, name, (base / sub) if sub else base)
    settings.DB_PATH = base / "atlas.duckdb"
    settings.ensure_dirs()
    for k in ("CRUX_API_KEY", "YOUTUBE_API_KEY", "TWITCH_CLIENT_ID", "TWITCH_CLIENT_SECRET", "PODCASTINDEX_KEY",
              "PODCASTINDEX_SECRET"):
        os.environ.setdefault(k, "demo")
    from .connectors.web import TrancoConnector
    TrancoConnector.discover_in = 12

    import time as _t
    sleep = _t.sleep
    _t.sleep = lambda s: None                         # no rate-limit waiting against the fake internet
    con = db.connect()
    db.init(con)
    today = datetime.now(timezone.utc)
    summary = []
    try:
        for w in range(weeks):
            storage.CLOCK = today - timedelta(weeks=weeks - 1 - w)
            seeds = Seeds.load()
            for C in ORDER:
                if C.source_id in ("playwright_audit", "fdroid", "cloudflare_radar"):
                    continue
                c = C(session=FakeInternet(seeds, w))
                c.http.min_interval = 0
                c.run(seeds)
                if C.source_id == "tranco":
                    seeds = Seeds.load()
            _fake_audit(seeds, w)
            ld = load.run(con)
            sn = snapshot.run(con, as_of=storage.CLOCK)
            summary.append({"week": sn["week"], "properties": ld.get("properties_total"), "events": sn["events"]})
    finally:
        storage.CLOCK = None
        _t.sleep = sleep
    con.execute("INSERT INTO schema_meta VALUES ('demo', 'SYNTHETIC DEMO DATA - not real observations') "
                "ON CONFLICT DO UPDATE SET v = excluded.v")
    con.close()
    _env = os.environ.get("ATLAS_DB")
    os.environ["ATLAS_DB"] = str(settings.DB_PATH)
    try:
        published, _ = db.publish(force=True)          # same write -> publish -> read path as the real run
    finally:
        if _env is None:
            os.environ.pop("ATLAS_DB", None)
        else:
            os.environ["ATLAS_DB"] = _env
    return {"data_dir": str(base), "weeks": summary, "published": str(published),
            "next": "python -m atlas serve --demo   then open http://127.0.0.1:8000"}


def _fake_audit(seeds, week):
    """The browser audit needs Chromium; in the demo we write the same silver rows it would write."""
    from .storage import Silver
    from .connectors.audit import position_of

    s = Silver("playwright_audit", storage.now_utc().strftime("%Y%m%dT%H%M%SZ"), "public page", True)
    for d in [x.domain for x in seeds.with_domain(["open_web", "native_newsletter", "video_ctv", "commerce_fintech"])][:60]:
        for dev, vh, w0 in (("desktop", 768, 1366), ("mobile", 844, 390)):
            n = 2 + int(rnd(d, dev) * 7)
            for i in range(n):
                slot = {"w": [728, 300, 970, 320, 300][i % 5] if dev == "desktop" else [320, 300, 336][i % 3],
                        "h": [90, 250, 250, 50, 600][i % 5] if dev == "desktop" else [50, 250, 280][i % 3],
                        "top": int(rnd(d, dev, i) * vh * 5), "viewTop": int(rnd(d, dev, i, "v") * vh),
                        "fixed": i == 0 and rnd(d, "sticky") < 0.4, "vh": vh, "native": i == n - 1 and rnd(d, "nat") < 0.4}
                s.add("ad_surface", "domain", d, surface_type="native_card" if slot["native"] else "display_slot",
                      page_type="homepage", device=dev, width_px=slot["w"], height_px=slot["h"],
                      position=position_of(slot), is_measured=True, model_version="dom_heuristic_v1",
                      attributes={"demo": True})
            s.metric("domain", d, f"ad_slots_homepage_{dev}", n, "count")
    s.flush()
