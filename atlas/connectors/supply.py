"""Supply chain: ads.txt, app-ads.txt (parsed by Hemant's parser) and sellers.json (streamed).

Events: seller_added / seller_dropped are written to the observation log when the seller set changes.
"""
from __future__ import annotations

import gzip
import re
from collections import Counter

from .. import settings
from ..storage import norm_domain, now_utc, save_shared_state, sha, shared_state
from .base import Connector

VARIABLES = {"CONTACT", "SUBDOMAIN", "OWNERDOMAIN", "MANAGERDOMAIN", "INVENTORYPARTNERDOMAIN"}


def looks_like_html(text: str) -> bool:
    head = text.lstrip()[:300].lower()
    return head.startswith("<") or "<html" in head or "<!doctype" in head


def parse_ads_txt(text: str) -> dict:
    """IAB ads.txt 1.1 parsing. Returns records, variables and line stats (for hygiene)."""
    records, variables, invalid = [], {}, 0
    for i, raw in enumerate(text.splitlines(), start=1):
        line = raw.split("#", 1)[0].strip().lstrip("\ufeff")
        if not line:
            continue
        if "=" in line and ("," not in line or line.index("=") < line.index(",")):
            k, v = line.split("=", 1)
            if k.strip().upper() in VARIABLES:
                variables.setdefault(k.strip().upper(), []).append(v.strip())
                continue
        parts = [p.strip() for p in line.split(";", 1)[0].split(",")]
        if len(parts) < 3:
            invalid += 1
            continue
        dom, sid, rel = norm_domain(parts[0]), parts[1], parts[2].upper()
        if not dom or "." not in dom or not sid or rel not in ("DIRECT", "RESELLER"):
            invalid += 1
            continue
        records.append({"ad_system_domain": dom, "seller_id": sid, "relationship": rel,
                        "cert_authority_id": parts[3] if len(parts) > 3 and parts[3] else None, "line_no": i})
    total = len(records) + invalid
    return {"records": records, "variables": variables, "valid": len(records), "invalid": invalid,
            "hygiene": (len(records) / total) if total else None}


def record_key(r: dict) -> str:
    return f"{r['ad_system_domain']}|{r['seller_id']}|{r['relationship']}"


class _AdsFileConnector(Connector):
    file_name = "ads.txt"
    workers = 12          # 12 different websites at a time, each site at most 1 request per second
    timeout = 12
    max_retries = 1

    def targets(self, seeds) -> list[tuple[tuple[str, str], str]]:
        raise NotImplementedError

    def fetch_file(self, domain: str):
        last = None
        for host in (domain, f"www.{domain}"):
            r = self.http.get(f"https://{host}/{self.file_name}", allow_redirects=True)
            last = r
            if r is not None and r.status_code == 200 and not looks_like_html(r.text):
                return r, f"https://{host}/{self.file_name}"
        return last, None

    def collect(self, seeds):
        self.parallel(self.one, self.take(self.targets(seeds)))

    def one(self, target):
        (kt, kv), domain = target
        if True:
            r, url = self.fetch_file(domain)
            entity = f"{kt}:{kv}"
            if url is None and (r is None or r.status_code not in (200, 404, 410)):
                # network error, 403, 5xx: we learned nothing, so the state (and the seller list) must not change
                self.log_fetch(kt, kv, "request_failed", getattr(r, "status_code", None))
                return
            if url is None:
                status = "missing"
                payload = {"present": False}
                changed, h, prev = self.state.check(entity, payload)
                self.log_fetch(kt, kv, status, getattr(r, "status_code", None), None, changed)
                if changed:
                    self.silver.obs(kt, kv, f"{self.source_id}_present", False, unit="bool")
                    if prev and prev.get("payload", {}).get("sellers"):
                        for s in prev["payload"]["sellers"]:
                            self.silver.obs(kt, kv, "event:seller_dropped", s, unit="event")
                    self.state.put(entity, h, payload)
                return
            content = r.content
            parsed = parse_ads_txt(r.text)
            sellers = sorted({record_key(x) for x in parsed["records"]})
            payload = {"present": True, "sellers": sellers, "variables": parsed["variables"]}
            changed, h, prev = self.state.check(entity, payload)
            self.log_fetch(kt, kv, "success", 200, sha(content), changed)
            if not changed:
                return
            bpath = self.bronze.save(f"{kv}_{self.file_name}", content, "txt")
            for rec in parsed["records"]:
                self.silver.add("supply_edge", kt, kv, source_file=self.file_name, **rec)
            self.silver.obs(kt, kv, f"{self.source_id}_present", True, unit="bool", bronze_path=bpath)
            self.silver.obs(kt, kv, f"{self.source_id}_lines", parsed["valid"], unit="count", bronze_path=bpath)
            if parsed["variables"]:
                self.silver.obs(kt, kv, f"{self.source_id}_variables", parsed["variables"], bronze_path=bpath)
            if parsed["hygiene"] is not None:
                self.silver.quality(kt, kv, "ads_txt_hygiene", parsed["hygiene"], "share")
            old = set((prev or {}).get("payload", {}).get("sellers") or [])
            if prev is not None:
                for s in sorted(set(sellers) - old):
                    self.silver.obs(kt, kv, "event:seller_added", s, unit="event", bronze_path=bpath)
                for s in sorted(old - set(sellers)):
                    self.silver.obs(kt, kv, "event:seller_dropped", s, unit="event", bronze_path=bpath)
            self.state.put(entity, h, payload)


class AdsTxtConnector(_AdsFileConnector):
    source_id = "ads_txt"
    file_name = "ads.txt"

    def targets(self, seeds):
        return [(("domain", s.domain), s.domain) for s in seeds.web_domains()]


class AppAdsTxtConnector(_AdsFileConnector):
    """app-ads.txt lives on the developer website taken from the store listing (Apple connector)."""
    source_id = "app_ads_txt"
    file_name = "app-ads.txt"

    def targets(self, seeds):
        apps = shared_state("apple_apps")
        out = [(("ios_bundle_id", b), a["dev_domain"]) for b, a in apps.items() if a.get("dev_domain")]
        if not out:
            self.notes.append("no apps yet: run the apple connector first")
        return out


# --------------------------------------------------------------------------- sellers.json
SELLERS_URL = {
    "google.com": "https://realtimebidding.google.com/sellers.json",
}


class SellersJsonConnector(Connector):
    source_id = "sellers_json"
    max_bytes = int(400e6)
    top_n = 30

    def wanted(self, seeds):
        refs: dict[str, set] = {}
        count = Counter()
        for src in ("ads_txt", "app_ads_txt"):
            p = settings.STATE / f"{src}.json"
            if not p.exists():
                continue
            from ..storage import read_json
            for rec in read_json(p).values():
                for s in (rec.get("payload") or {}).get("sellers") or []:
                    dom, sid, _ = s.split("|")
                    refs.setdefault(dom, set()).add(sid)
                    count[dom] += 1
        systems = [s.ad_system for s in seeds.ad_systems()] + [d for d, _ in count.most_common(self.top_n)]
        seen, ordered = set(), []
        for d in systems:
            if d not in seen:
                seen.add(d)
                ordered.append(d)
        return ordered, refs

    def download(self, domain: str):
        urls = [SELLERS_URL[domain]] if domain in SELLERS_URL else [f"https://{domain}/sellers.json",
                                                                    f"https://www.{domain}/sellers.json"]
        for url in urls:
            r = self.http.get_if_changed(url, stream=True, allow_redirects=True)
            if r is not None and r.status_code == 304:      # V1: same file as last run, skip the download
                self._resp = {}
                return None, "not_modified"
            if r is None or r.status_code != 200:
                continue
            self._resp = {"url": url, "r": r}
            target = self.bronze.path_for(f"{domain}_sellers", "json.gz")
            size = 0
            with gzip.open(target, "wb") as out:
                for chunk in r.iter_content(1 << 16):
                    size += len(chunk)
                    if size > self.max_bytes:
                        break
                    out.write(chunk)
            self.http.stats["bytes"] += size
            if size > self.max_bytes:
                target.unlink(missing_ok=True)
                self.notes.append(f"{domain}: sellers.json larger than {self.max_bytes} bytes, skipped")
                return None, url
            return target, url
        return None, None

    def collect(self, seeds):
        import ijson

        systems, refs = self.wanted(seeds)
        for dom in self.take(systems):
            key = ("ad_system", dom)
            path, url = self.download(dom)
            if path is None:
                self.log_fetch(*key, "not_modified" if url == "not_modified" else
                               "missing" if url is None else "too_large")
                continue
            want = refs.get(dom, set())
            n = pub = complete = conf = 0
            found = []
            try:
                with gzip.open(path, "rb") as fh:
                    for s in ijson.items(fh, "sellers.item"):
                        n += 1
                        stype = str(s.get("seller_type", "")).upper()
                        is_conf = bool(s.get("is_confidential")) or str(s.get("is_confidential")) == "1"
                        pub += stype in ("PUBLISHER", "BOTH")
                        conf += is_conf
                        complete += bool(s.get("name") and s.get("domain") and not is_conf)
                        sid = str(s.get("seller_id", ""))
                        if sid in want:
                            found.append((sid, s.get("name"), stype, norm_domain(s.get("domain")), is_conf))
            except Exception as e:  # malformed file
                self.log_fetch(*key, "parse_error", detail=str(e)[:200])
                continue
            resp = getattr(self, "_resp", {}) or {}
            if resp.get("r") is not None:
                self.http.commit_validators(resp["url"], resp["r"])
            payload = {"n": n, "pub": pub, "complete": complete, "found": sorted(map(str, found))}
            changed, h, _ = self.state.check(dom, payload)
            self.log_fetch(*key, "success", 200, h, changed)
            if not changed or n == 0:
                continue
            bpath = str(path.relative_to(settings.DATA))
            self.silver.metric(*key, "connected_publishers", pub, "count")
            self.silver.metric(*key, "sellers_total", n, "count")
            self.silver.quality(*key, "sellers_json_direct_share", pub / n, "share")
            self.silver.quality(*key, "sellers_json_completeness", complete / n, "share")
            self.silver.obs(*key, "sellers_json_entries", n, unit="count", bronze_path=bpath)
            for sid, name, stype, sdom, is_conf in found:
                self.silver.add("seller_info", "seller_id", f"{dom}:{sid}", ad_system_domain=dom, seller_id=sid,
                                seller_name=name, seller_type=stype, seller_domain=sdom, is_confidential=is_conf)
                if sdom and stype in ("PUBLISHER", "BOTH") and not is_conf:
                    # join key #1: seller ID in sellers.json matched to the publisher's domain
                    self.silver.add("identity_hint", "seller_id", f"{dom}:{sid}", to_key_type="domain",
                                    to_key_value=sdom, match_key="seller_ads_txt", confidence=1.0)
            self.state.put(dom, h, keep_payload=False)
