"""Open web: Tranco, Common Crawl, Chrome UX Report, homepage tech + feed discovery, RSS, Cloudflare Radar."""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from .. import text
from ..storage import norm_domain, now_utc, save_shared_state, sha, shared_state
from .base import Connector

MULTI_SUFFIX = ("co.in", "net.in", "org.in", "gov.in", "ac.in", "co.uk", "com.au")


def parent_domain(d: str) -> str:
    parts = d.split(".")
    n = 3 if any(d.endswith("." + s) for s in MULTI_SUFFIX) else 2
    return ".".join(parts[-n:])


def rank_band(rank: int) -> str:
    for lim, name in ((1_000, "top_1k"), (10_000, "top_10k"), (100_000, "top_100k")):
        if rank <= lim:
            return name
    return "top_1m"


# --------------------------------------------------------------------------- Tranco
class TrancoConnector(Connector):
    source_id = "tranco"
    discover_in = 300          # add the top N .in domains not in the seed list (open web discovery)

    def collect(self, seeds):
        list_id = None
        r = self.http.get("https://tranco-list.eu/top-1m-id")
        if r is not None and r.status_code == 200:
            list_id = r.text.strip()
        import hashlib
        seed_hash = hashlib.sha1("|".join(sorted(s.domain for s in seeds.rows if s.domain)).encode()).hexdigest()
        last = shared_state("tranco_last")
        if list_id and last.get("list_id") == list_id and last.get("seeds") == seed_hash:
            # V1: same daily list and same seed domains as the last run -> skip the 7 MB download
            self.log_fetch("source", "tranco", "not_modified", 304, detail=f"list {list_id} already processed")
            return
        r = self.http.get("https://tranco-list.eu/top-1m.csv.zip", timeout=120)
        if r is None or r.status_code != 200:
            self.log_fetch("source", "tranco", "request_failed", getattr(r, "status_code", None))
            return
        bpath = self.bronze.save(f"top-1m_{list_id or 'latest'}", r.content, "csv.zip", compress=False)
        with zipfile.ZipFile(io.BytesIO(r.content)) as z:
            text = z.read(z.namelist()[0]).decode("utf-8")
        ranks = {}
        for row in csv.reader(io.StringIO(text)):
            if len(row) >= 2 and row[0].isdigit():
                ranks.setdefault(row[1].strip().lower(), int(row[0]))
        self.log_fetch("source", "tranco", "success", 200, sha(r.content), True, detail=f"list {list_id}")

        # discovery: top .in domains not in the seed list
        known = {s.domain for s in seeds.rows if s.domain}
        disc = {d: {"rank": rk} for d, rk in sorted(ranks.items(), key=lambda x: x[1])
                if d.endswith(".in") and d not in known}
        disc = dict(list(disc.items())[: self.discover_in])
        old = shared_state("discovered_domains")
        old.update(disc)
        save_shared_state("discovered_domains", old)
        for d in disc:
            if d not in self.state.data:
                self.silver.add("property_hint", "domain", d, display_name=d, property_type="website",
                                channel="open_web", category=None, language=None, org_name=None,
                                attributes={"discovered": "tranco_in"})

        domains = list(dict.fromkeys([s.domain for s in seeds.web_domains()] + list(disc)))
        for d in self.take(domains):
            rk = ranks.get(d)
            payload = {"rank": rk}
            if rk is None:
                p = parent_domain(d)
                payload = {"parent": p, "parent_rank": ranks.get(p)} if p != d else {"rank": None}
            changed, h, _ = self.state.check(d, payload)
            if not changed:
                continue
            if rk is not None:
                self.silver.metric("domain", d, "tranco_rank", rk, "rank")
                self.silver.obs("domain", d, "tranco_rank_band", rank_band(rk), bronze_path=bpath)
            elif payload.get("parent_rank"):
                # the rank belongs to the parent domain: keep it under its own name, never as tranco_rank
                self.silver.metric("domain", d, "tranco_rank_parent", payload["parent_rank"], "rank")
            self.silver.obs("domain", d, "tranco_list_id", list_id, bronze_path=bpath)
            self.state.put(d, h, payload)
        if list_id and self.limit is None:
            save_shared_state("tranco_last", {"list_id": list_id, "seeds": seed_hash})


# --------------------------------------------------------------------------- Common Crawl
class CommonCrawlConnector(Connector):
    source_id = "commoncrawl"
    sample_limit = 500
    max_retries = 2          # the public index is slow and often 503: do not wait minutes per domain
    timeout = 60

    def collect(self, seeds):
        r = self.http.get("https://index.commoncrawl.org/collinfo.json")
        if r is None or r.status_code != 200:
            self.log_fetch("source", "commoncrawl", "request_failed")
            return
        crawl = r.json()[0]["id"]
        for s in self.take([x for x in seeds.named() if x.domain]):
            d = s.domain
            r = self.http.get(f"https://index.commoncrawl.org/{crawl}-index",
                              params={"url": f"{d}/*", "output": "json", "limit": self.sample_limit,
                                      "fl": "url,timestamp,status,languages"}, timeout=90)
            if r is None:
                self.log_fetch("domain", d, "request_failed")
                continue
            lines = []
            if r.status_code == 200:
                for x in r.text.splitlines():
                    try:
                        lines.append(json.loads(x))
                    except ValueError:      # a cut-off line at the end of a slow response
                        pass
            langs = {}
            for x in lines:
                for lg in (x.get("languages") or "").split(","):
                    if lg:
                        langs[lg] = langs.get(lg, 0) + 1
            payload = {"crawl": crawl, "n": len(lines), "langs": langs}
            changed, h, _ = self.state.check(d, payload)
            self.log_fetch("domain", d, "success" if lines else "no_captures", r.status_code, h, changed)
            if not changed:
                continue
            self.silver.metric("domain", d, "cc_urls_sampled", len(lines), "count")
            self.silver.obs("domain", d, "cc_crawl", crawl)
            if langs:
                self.silver.obs("domain", d, "cc_languages", dict(sorted(langs.items(), key=lambda x: -x[1])[:5]))
            self.state.put(d, h, keep_payload=False)


# --------------------------------------------------------------------------- CrUX
class CruxConnector(Connector):
    source_id = "crux"

    def collect(self, seeds):
        (key,) = self.need("CRUX_API_KEY")
        url = "https://chromeuxreport.googleapis.com/v1/records:queryRecord"
        for s in self.take(seeds.web_domains()):
            d = s.domain
            rec, not_found = None, 0
            for origin in (f"https://www.{d}", f"https://{d}"):
                r = self.http.post(url, params={"key": key}, json={"origin": origin, "formFactor": "PHONE"})
                if r is not None and r.status_code == 200:
                    rec = r.json().get("record", {})
                    break
                not_found += r is not None and r.status_code == 404
            if rec is None and not_found < 2:            # network/quota error: learn nothing
                self.log_fetch("domain", d, "request_failed", getattr(r, "status_code", None))
                continue
            if rec is None:  # 404 = too little Chrome traffic: store as empty, do not retry
                changed, h, _ = self.state.check(d, {"none": True})
                self.log_fetch("domain", d, "no_data", 404, None, changed)
                if changed:
                    self.silver.obs("domain", d, "crux_available", False, unit="bool")
                    self.state.put(d, h, keep_payload=False)
                continue
            m = rec.get("metrics", {})
            p75 = lambda k: (m.get(k, {}).get("percentiles") or {}).get("p75")
            vals = {"crux_lcp_p75": (p75("largest_contentful_paint"), "ms"),
                    "crux_inp_p75": (p75("interaction_to_next_paint"), "ms"),
                    "crux_cls_p75": (p75("cumulative_layout_shift"), "score"),
                    "crux_ttfb_p75": (p75("experimental_time_to_first_byte"), "ms")}
            changed, h, _ = self.state.check(d, vals)
            self.log_fetch("domain", d, "success", 200, h, changed)
            if not changed:
                continue
            for name, (v, unit) in vals.items():
                if v is not None:
                    self.silver.quality("domain", d, name, float(v), unit)
            good = (p75("largest_contentful_paint") or 1e9) <= 2500
            self.silver.quality("domain", d, "crux_good_lcp", 1.0 if good else 0.0, "bool")
            self.silver.obs("domain", d, "crux_available", True, unit="bool")
            self.state.put(d, h, keep_payload=False)


# --------------------------------------------------------------------------- Homepage tech + feed discovery
TECH_PATTERNS = [
    ("prebid.js", "header_bidding", r"prebid(\.min)?\.js|pbjs\.que|pbjs\s*="),
    ("amazon_tam", "header_bidding", r"amazon-adsystem\.com/aax2|apstag\."),
    ("google_gpt", "ad_server", r"securepubads\.g\.doubleclick\.net/tag/js/gpt\.js|googletag\.cmd"),
    ("google_adsense", "ad_network", r"pagead2\.googlesyndication\.com|adsbygoogle"),
    ("ima_sdk", "video_ad", r"imasdk\.googleapis\.com"),
    ("jwplayer", "video_player", r"jwplayer|jwpcdn\.com"),
    ("taboola", "native_widget", r"cdn\.taboola\.com|_taboola"),
    ("outbrain", "native_widget", r"widgets\.outbrain\.com|outbrain\.com/outbrain\.js"),
    ("colombia", "native_widget", r"static\.clmbtech\.com|colombiaonline"),
    ("mgid", "native_widget", r"jsc\.mgid\.com"),
    ("izooto", "push", r"izooto"),
    ("onetrust", "cmp", r"cdn\.cookielaw\.org|onetrust"),
    ("didomi", "cmp", r"didomi"),
    ("quantcast_choice", "cmp", r"quantcast\.mgr\.consensu|cmp\.quantcast"),
    ("cookiebot", "cmp", r"consent\.cookiebot\.com"),
    ("google_analytics", "tracker", r"googletagmanager\.com/gtag|google-analytics\.com"),
    ("google_tag_manager", "tracker", r"googletagmanager\.com/gtm\.js"),
    ("comscore", "tracker", r"scorecardresearch\.com"),
    ("facebook_pixel", "tracker", r"connect\.facebook\.net/[a-z_]+/fbevents\.js"),
    ("chartbeat", "tracker", r"static\.chartbeat\.com"),
]
FEED_RE = re.compile(r"<link[^>]+type=[\"']application/(?:rss|atom)\+xml[\"'][^>]*>", re.I)
HREF_RE = re.compile(r"href=[\"']([^\"']+)[\"']", re.I)
LANG_RE = re.compile(r"<html[^>]*\blang=[\"']([a-zA-Z-]+)[\"']", re.I)


def detect_tech(html: str) -> list[tuple[str, str]]:
    return sorted({(n, c) for n, c, p in TECH_PATTERNS if re.search(p, html, re.I)})


def find_feeds(html: str, base: str) -> list[str]:
    out = []
    for tag in FEED_RE.findall(html):
        m = HREF_RE.search(tag)
        if m:
            href = m.group(1)
            if href.startswith("//"):
                href = "https:" + href
            elif href.startswith("/"):
                href = base.rstrip("/") + href
            out.append(href)
    return out[:3]


class HomepageConnector(Connector):
    source_id = "homepage"
    workers = 8
    timeout = 15
    max_retries = 1

    def collect(self, seeds):
        feeds = shared_state("feeds")
        try:
            self._collect(seeds, feeds)
        finally:
            save_shared_state("feeds", feeds)

    def _collect(self, seeds, feeds):
        from ..easylist import AdResourceClassifier

        self._feeds = feeds
        self._easylist = AdResourceClassifier()
        self.parallel(self._one, self.take(seeds.web_domains()))

    def _one(self, s):
        feeds = self._feeds
        if True:
            d = s.domain
            url = f"https://www.{d}/" if d.count(".") == 1 else f"https://{d}/"
            r = self.http.get(url, check_robots=True, allow_redirects=True, timeout=30)
            if r is None or r.status_code != 200:
                self.log_fetch("domain", d, "robots_or_failed" if r is None else "http_error",
                               getattr(r, "status_code", None))
                return
            html = r.text[:3_000_000]
            techs = detect_tech(html)
            found = find_feeds(html, f"https://{re.sub(r'^https?://', '', r.url).split('/')[0]}")
            lang = (LANG_RE.search(html) or [None, None])[1]
            page = text.extract(html, r.url)
            detected = text.detect_language(" ".join(x for x in (page["title"], page["description"], page["text"])
                                                     if x))
            ads = self._easylist.classify(html, r.url) if self._easylist.ready else None
            payload = {"tech": techs, "feeds": found, "lang": lang, "detected_lang": detected["lang"],
                       "text_hash": sha(page["text"])[:16], "ad_hosts": ads["ad_hosts"] if ads else None}
            changed, h, prev = self.state.check(d, payload)
            self.log_fetch("domain", d, "success", 200, sha(r.content), changed)
            if not changed:
                return
            bpath = self.bronze.save(f"{d}_home", r.content, "html")
            for name, cat in techs:
                self.silver.add("tech_signal", "domain", d, tech_name=name, category=cat, version=None,
                                is_measured=True, attributes={"page": "homepage", "method": "html_regex_v1"})
            old = {tuple(x) for x in ((prev or {}).get("payload", {}).get("tech") or [])}
            if prev is not None:
                for name, cat in sorted(set(techs) - old):
                    ev = "event:sdk_added" if cat == "sdk" else "event:tech_added"
                    self.silver.obs("domain", d, ev, name, unit="event", bronze_path=bpath)
                for name, cat in sorted(old - set(techs)):
                    self.silver.obs("domain", d, "event:tech_removed", name, unit="event", bronze_path=bpath)
            if lang:
                self.silver.obs("domain", d, "page_language", lang.lower(), bronze_path=bpath)
            if detected["lang"]:
                self.silver.obs("domain", d, "content_language", f"{detected['lang']}_{detected['script']}",
                                unit=detected["method"], measured=False, bronze_path=bpath)
            if page["title"]:
                self.silver.obs("domain", d, "page_title", page["title"][:300], bronze_path=bpath)
            if page["description"]:
                self.silver.obs("domain", d, "page_description", page["description"][:600], bronze_path=bpath)
            if page["chars"]:
                self.silver.quality("domain", d, "main_text_chars", page["chars"], "chars",
                                    model_version=page["method"])
            if ads is not None:
                self.silver.quality("domain", d, "ad_resource_hosts", ads["ad_host_count"], "hosts",
                                    model_version="easylist_hosts_v1")
                self.silver.quality("domain", d, "ad_resource_share", ads["ad_share"], "ratio",
                                    model_version="easylist_hosts_v1")
                if ads["ad_hosts"]:
                    self.silver.obs("domain", d, "ad_resource_hosts", ads["ad_hosts"][:50], unit="hosts",
                                    bronze_path=bpath)
            if any(c == "header_bidding" for _, c in techs):
                self.silver.obs("domain", d, "header_bidding", True, unit="bool", bronze_path=bpath)
            for f in found:
                self.silver.obs("domain", d, "feed_url", f, bronze_path=bpath)
                feeds[d] = f
            self.state.put(d, h, payload)


# --------------------------------------------------------------------------- RSS
def _parse_date(s: str | None):
    if not s:
        return None
    s = s.strip()
    try:
        dt = parsedate_to_datetime(s)
    except Exception:
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except Exception:
            return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


class RssConnector(Connector):
    source_id = "rss"
    workers = 8
    timeout = 15
    max_retries = 1

    def collect(self, seeds):
        self.parallel(self._one, self.take(sorted(shared_state("feeds").items())))

    def _one(self, item):
        d, url = item
        if True:
            r = self.http.get(url, allow_redirects=True)
            if r is None or r.status_code != 200:
                self.log_fetch("domain", d, "http_error", getattr(r, "status_code", None))
                return
            dates = [x for x in (_parse_date(m) for m in re.findall(
                r"<(?:pubDate|published|updated|dc:date)>([^<]+)<", r.text, re.I)) if x]
            week_ago = now_utc() - timedelta(days=7)
            n7 = sum(1 for x in dates if x >= week_ago)
            latest = max(dates) if dates else None
            payload = {"n7": n7, "latest": latest.isoformat() if latest else None}
            changed, h, _ = self.state.check(d, payload)
            self.log_fetch("domain", d, "success", 200, sha(r.content), changed)
            if not changed:
                return
            bpath = self.bronze.save(f"{d}_feed", r.content, "xml")
            self.silver.add("identity_hint", "domain", d, to_key_type="feed_url", to_key_value=url,
                            match_key="shared_domain", confidence=1.0)
            self.silver.metric("domain", d, "feed_items_7d", n7, "count")
            if latest:
                self.silver.obs("domain", d, "content_changed", latest.isoformat(), valid_from=latest.isoformat(),
                                bronze_path=bpath)
            self.state.put(d, h, keep_payload=False)


# --------------------------------------------------------------------------- Cloudflare Radar (prototype only)
class CloudflareRadarConnector(Connector):
    """CC BY-NC data: prototype only, never in client output. Rows carry commercial_ok = false."""
    source_id = "cloudflare_radar"

    def collect(self, seeds):
        (token,) = self.need("CLOUDFLARE_API_TOKEN")
        h = {"Authorization": f"Bearer {token}"}
        for s in self.take(seeds.web_domains()):
            r = self.http.get(f"https://api.cloudflare.com/client/v4/radar/ranking/domain/{s.domain}", headers=h)
            if r is None or r.status_code != 200:
                self.log_fetch("domain", s.domain, "http_error", getattr(r, "status_code", None))
                continue
            det = (r.json().get("result") or {}).get("details_0") or {}
            bucket, rank = det.get("bucket"), det.get("rank")
            changed, hh, _ = self.state.check(s.domain, {"b": bucket, "r": rank})
            if not changed:
                continue
            self.silver.obs("domain", s.domain, "radar_rank_bucket", str(bucket) if bucket else None)
            if rank:
                self.silver.obs("domain", s.domain, "radar_rank", rank, unit="rank")
            self.state.put(s.domain, hh, keep_payload=False)


# --------------------------------------------------------------------------- EasyList (layer 2 classifier rules)
class EasyListConnector(Connector):
    """Downloads EasyList + EasyList India weekly (bronze) and stores their host rules for the homepage connector."""
    source_id = "easylist"

    def collect(self, seeds):
        from ..easylist import LISTS, parse_rules

        hosts, per_list = set(), {}
        for name, url in LISTS.items():
            r = self.http.get(url, timeout=60)
            if r is None or r.status_code != 200:
                self.log_fetch("source", name, "request_failed", getattr(r, "status_code", None))
                continue
            self.bronze.save(name, r.content, "txt")
            rules = parse_rules(r.text)
            per_list[name] = len(rules)
            hosts |= rules
            changed, h, _ = self.state.check(name, sorted(rules))
            self.log_fetch("source", name, "success", 200, sha(r.content), changed, detail=f"{len(rules)} host rules")
            self.state.put(name, h, keep_payload=False)
        if hosts:
            save_shared_state("easylist", {"hosts": sorted(hosts), "lists": per_list, "at": now_utc().isoformat()})
