"""Apps: Apple Search API (store identity, rating, developer website for app-ads.txt) and F-Droid."""
from __future__ import annotations

import gzip
import json
import re

from ..storage import norm_domain, save_shared_state, shared_state
from .base import Connector


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def best_match(name: str, results: list[dict]) -> tuple[dict | None, float]:
    """Exact / prefix name match = confident; otherwise the top result goes to review (0.7)."""
    n = _norm(name)
    for r in results:
        t = _norm(r.get("trackName", ""))
        if t == n or t.startswith(n) or n.startswith(t) and len(t) >= 4:
            return r, 1.0
    return (results[0], 0.7) if results else (None, 0.0)


class AppleConnector(Connector):
    source_id = "apple"

    def collect(self, seeds):
        apps = shared_state("apple_apps")
        for s in self.take(seeds.apps()):
            r = self.http.get("https://itunes.apple.com/search",
                              params={"term": s.app_name, "entity": "software", "country": "in", "limit": 5})
            if r is None or r.status_code != 200:
                self.log_fetch("seed", s.seed_id, "http_error", getattr(r, "status_code", None))
                continue
            res, conf = best_match(s.app_name, r.json().get("results", []))
            if not res:
                self.log_fetch("seed", s.seed_id, "not_found")
                continue
            bid = res["bundleId"]
            dev = norm_domain(res.get("sellerUrl"))
            core = {k: res.get(k) for k in ("trackId", "bundleId", "trackName", "sellerName", "sellerUrl",
                                             "primaryGenreName", "averageUserRating", "userRatingCount",
                                             "version", "currentVersionReleaseDate", "releaseDate",
                                             "contentAdvisoryRating", "price", "languageCodesISO2A")}
            changed, h, _ = self.state.check(bid, core)
            self.log_fetch("ios_bundle_id", bid, "success", 200, h, changed)
            apps[bid] = {"dev_domain": dev, "seed_id": s.seed_id, "name": res.get("trackName")}
            if not changed:
                continue
            bpath = self.bronze.save(f"{bid}", json.dumps(res).encode(), "json")
            key = ("ios_bundle_id", bid)
            self.silver.add("property_hint", *key, display_name=res.get("trackName"), property_type="app",
                            channel=s.channel, category=s.category or res.get("primaryGenreName"),
                            language=None, org_name=res.get("sellerName"),
                            attributes={"genre": res.get("primaryGenreName"), "store": "apple_in"})
            self.silver.add("identity_hint", "seed", s.seed_id, to_key_type="ios_bundle_id", to_key_value=bid,
                            match_key="seed_store_search", confidence=conf)
            self.silver.add("identity_hint", *key, to_key_type="app_store_id", to_key_value=str(res["trackId"]),
                            match_key="same_record", confidence=1.0)
            if dev:  # join key #2: store developer website -> domain
                self.silver.add("identity_hint", *key, to_key_type="domain", to_key_value=dev,
                                match_key="dev_website", confidence=1.0)
            self.silver.metric(*key, "avg_rating", res.get("averageUserRating"), "stars_0_5")
            self.silver.metric(*key, "ratings_count", res.get("userRatingCount"), "count")
            # V1: no installs estimate (the MVP "ratings x 50" was an invented factor). ratings_count itself
            # is the real reach signal for apps until a licensed panel (DAU/installs) is added.
            self.silver.obs(*key, "app_version", res.get("version"), bronze_path=bpath)
            if res.get("currentVersionReleaseDate"):
                self.silver.obs(*key, "app_updated", res.get("version"),
                                valid_from=res["currentVersionReleaseDate"], bronze_path=bpath)
            self.silver.obs(*key, "store_genre", res.get("primaryGenreName"), bronze_path=bpath)
            self.silver.obs(*key, "developer", res.get("sellerName"), bronze_path=bpath)
            self.state.put(bid, h, keep_payload=False)
        save_shared_state("apple_apps", apps)


class FDroidConnector(Connector):
    """Open-source Android apps. Matches seed app names; most commercial Indian apps are not on F-Droid."""
    source_id = "fdroid"

    def collect(self, seeds):
        import hashlib
        url = "https://f-droid.org/repo/index-v2.json"
        seed_hash = hashlib.sha1("|".join(sorted(_norm(s.app_name) for s in seeds.apps())).encode()).hexdigest()
        same_seeds = shared_state("fdroid_last").get("seeds") == seed_hash
        r = self.http.get_if_changed(url, timeout=180) if same_seeds else self.http.get(url, timeout=180)
        if r is not None and r.status_code == 304:          # V1: index unchanged and same seeds -> no download
            self.log_fetch("source", "fdroid", "not_modified", 304)
            return
        if r is None or r.status_code != 200:
            self.log_fetch("source", "fdroid", "http_error", getattr(r, "status_code", None))
            return
        bpath = self.bronze.save("index-v2", r.content, "json")
        names = {_norm(s.app_name): s for s in seeds.apps()}
        for pkg, info in (r.json().get("packages") or {}).items():
            meta = info.get("metadata", {})
            nm = meta.get("name") or {}
            title = nm.get("en-US") if isinstance(nm, dict) else nm
            s = names.get(_norm(title or ""))
            if not s:
                continue
            key = ("android_package", pkg)
            payload = {"cats": meta.get("categories"), "updated": meta.get("lastUpdated")}
            changed, h, _ = self.state.check(pkg, payload)
            if not changed:
                continue
            self.silver.add("property_hint", *key, display_name=title, property_type="app", channel=s.channel,
                            category=s.category, language=None, org_name=None, attributes={"store": "fdroid"})
            self.silver.add("identity_hint", "seed", s.seed_id, to_key_type="android_package", to_key_value=pkg,
                            match_key="seed_name_match", confidence=0.7)
            self.silver.obs(*key, "fdroid_categories", meta.get("categories"), bronze_path=bpath)
            self.state.put(pkg, h, keep_payload=False)
        self.http.commit_validators(url, r)
        save_shared_state("fdroid_last", {"seeds": seed_hash})
