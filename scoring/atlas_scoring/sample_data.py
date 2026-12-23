"""Synthetic sample database (~50 properties per channel) in the real schema v1.

Lets Sharvani develop and demo WITHOUT anyone else's data. Everything is SYNTHETIC. A few well-known
names are used only as anchors and their numbers are ILLUSTRATIVE, not measured (attributes.synthetic=true).
Replace with Arya's real sample/gold tables by pointing --db at the real DuckDB file.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import numpy as np
import pandas as pd

from . import config as C
from .pipeline import connect, iso_week

SCHEMA = Path(__file__).with_name("schema_v1.sql")
DAY = 86400.0

CATS = {
    "open_web": ["news", "finance", "tech", "lifestyle", "sports", "entertainment", "shopping", "health"],
    "native_newsletter": ["finance", "tech", "news", "lifestyle", "education"],
    "programmatic": ["tech", "finance", "shopping"],
    "search_ai": ["tech", "shopping", "news", "education"],
    "social": ["entertainment", "tech", "lifestyle", "sports", "education", "finance"],
    "community_creator": ["gaming", "entertainment", "tech", "education", "sports"],
    "apps_games": ["gaming", "entertainment", "lifestyle", "tech", "education", "travel"],
    "video_ctv": ["entertainment", "news", "sports", "lifestyle"],
    "commerce_fintech": ["payments", "shopping", "finance", "ecommerce", "insurance"],
    "dooh": ["mall", "airport", "transit", "street"],
}
ANCHORS = {   # (display_name, identity key, size boost) - numbers are illustrative
    "open_web": [("moneycontrol.com", "moneycontrol.com", 60e6), ("ndtv.com", "ndtv.com", 80e6)],
    "commerce_fintech": [("PhonePe", "com.phonepe.app", 40e6), ("Meesho", "com.meesho.supply", 25e6)],
    "apps_games": [("Example Ludo Game", "com.example.ludo", 8e6)],
    "social": [("Example News YouTube Channel", "UCexample0001", 12e6)],
}
AD_SYSTEMS = ["google.com", "appnexus.com", "rubiconproject.com", "pubmatic.com", "openx.com", "indexexchange.com"]


class _Rows:
    def __init__(self):
        self.t: dict[str, list] = {}

    def add(self, table, **row):
        self.t.setdefault(table, []).append(row)


def _bulk(con, table, rows, ts_cols=()):
    if not rows:
        return
    df = pd.DataFrame(rows).astype(object)
    df = df.where(df.notna(), None)
    cols = list(df.columns)
    con.register("df_in", df)
    sel = ", ".join(f"to_timestamp({c})" if c in ts_cols else c for c in cols)
    con.execute(f"INSERT INTO {table} ({', '.join(cols)}) SELECT {sel} FROM df_in")
    con.unregister("df_in")


def make_sample(db_path: str, seed: int = 7, per_channel: int = 50, week: str | None = None) -> dict:
    rng = np.random.default_rng(seed)
    now = time.time()
    week = week or iso_week(now)
    if os.path.exists(db_path):
        os.remove(db_path)
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    con = connect(db_path)
    con.execute(SCHEMA.read_text())
    R = _Rows()
    uid = {"n": 0}

    def nid(prefix):
        uid["n"] += 1
        return f"{prefix}_{uid['n']:06d}"

    for sid, nm, cad in [("tranco", "Tranco list", "daily"), ("crux", "Chrome UX Report", "monthly"),
                         ("ads_txt", "ads.txt crawl", "daily"), ("playwright", "Playwright audits", "weekly"),
                         ("store", "App store listings", "daily"), ("sample_gen", "Synthetic sample", "daily")]:
        R.add("source_registry", source_id=sid, name=nm, access_code="O", licence="sample",
              commercial_ok=True, cadence=cad, priority="P1", status="use", owner="sample")

    def M(mpid, name, val, measured, unit="count", src="sample_gen"):
        R.add("attention_metric", metric_id=nid("am"), mpid=mpid, metric_name=name, value=float(val),
              unit=unit, is_measured=bool(measured), source_id=src, observed_at=now - rng.uniform(0, 2) * DAY)

    def Q(mpid, name, val, measured, unit="ratio", model=None, src="sample_gen"):
        R.add("quality_signal", signal_id=nid("qs"), mpid=mpid, signal_name=name, value=float(val), unit=unit,
              is_measured=bool(measured), model_version=model, source_id=src, observed_at=now - rng.uniform(0, 2) * DAY)

    def maybe(p):
        return rng.random() < p

    def supply(mpid, direct_p):
        for _ in range(int(np.clip(rng.poisson(6), 1, 25))):
            R.add("supply_edge", supply_id=nid("se"), mpid=mpid, ad_system_domain=str(rng.choice(AD_SYSTEMS)),
                  seller_id=f"pub-{rng.integers(10**6, 10**7)}", relationship="DIRECT" if rng.random() < direct_p else "RESELLER",
                  is_confidential=bool(rng.random() < 0.05), source_id="ads_txt",
                  first_seen_at=now - rng.uniform(3, 400) * DAY)

    def tech(mpid, n_trackers, hb_p=0.6):
        if maybe(hb_p):
            R.add("tech_signal", tech_id=nid("ts"), mpid=mpid, tech_name="prebid.js", category="header_bidding",
                  source_id="playwright", first_seen_at=now - 100 * DAY)
        if maybe(0.85):
            R.add("tech_signal", tech_id=nid("ts"), mpid=mpid, tech_name="gpt", category="ad_server",
                  source_id="playwright", first_seen_at=now - 100 * DAY)
        for i in range(int(n_trackers)):
            R.add("tech_signal", tech_id=nid("ts"), mpid=mpid, tech_name=f"tracker_{i}", category="tracker",
                  source_id="playwright", first_seen_at=now - 100 * DAY)

    def surfaces(mpid, stype, pages=("homepage", "article"), devices=("desktop", "mobile")):
        for pt in pages:
            for dev in devices:
                for _ in range(int(rng.integers(1, 5))):
                    R.add("ad_surface", surface_id=nid("sf"), mpid=mpid, surface_type=stype, page_type=pt, device=dev,
                          position=str(rng.choice(["above_fold", "in_content", "below_fold", "sticky_bottom"])),
                          source_id="playwright", observed_at=now - rng.uniform(0, 7) * DAY)

    def obs(mpid, key_type, key_value, field, days_ago):
        R.add("observation", obs_id=nid("ob"), mpid=mpid, key_type=key_type, key_value=key_value, field=field,
              value_num=1.0, is_measured=True, observed_at=now - rng.uniform(0, 1) * DAY,
              valid_from=now - days_ago * DAY, content_hash=nid("h"), source_id="sample_gen")

    def beta(a, b):
        return float(rng.beta(a, b))

    org_of: dict[str, str] = {}
    for ch in C.CHANNELS:
        for i in range(per_channel):
            anchors = ANCHORS.get(ch, [])
            if i < len(anchors):
                name, key, boost = anchors[i]
            else:
                key = f"{ch[:5]}_{i:03d}"
                name = key + (".in" if ch in ("open_web", "native_newsletter", "search_ai", "video_ctv") else "")
                key = name if "." in name else key
                boost = None
            mpid = f"mp_{C.CHANNEL_NUMBER[ch]:02d}{i:04d}"
            ptype = {"open_web": "website", "native_newsletter": "newsletter", "programmatic": "website",
                     "search_ai": "website", "social": "yt_channel", "community_creator": "creator",
                     "apps_games": "app", "video_ctv": "app", "commerce_fintech": "app", "dooh": "screen"}[ch]
            cat = str(rng.choice(CATS[ch]))
            if ch == "commerce_fintech" and i == 0:
                cat = "payments"
            if ch == "open_web" and i == 0:
                cat = "finance"
            # bridge: first 8 web sites share an org with first 8 apps (web + app of same company)
            org = f"org_{ch[:3]}_{i:03d}"
            if ch == "apps_games" and i < 8:
                org = f"org_ope_{i:03d}"
            R.add("organization", org_id=org, name=name, normalized_name=name.lower()) if org not in org_of else None
            org_of[org] = org
            R.add("media_property", mpid=mpid, org_id=org, display_name=name, property_type=ptype, channel=ch,
                  first_seen_at=now - 200 * DAY,
                  attributes=json.dumps({"category": cat, "synthetic": True,
                                         **({"illustrative_numbers": True} if boost else {})}))
            ktype = {"app": "ios_bundle_id", "yt_channel": "yt_channel_id", "creator": "handle", "screen": "osm_id"}.get(ptype, "domain")
            R.add("identifier", identifier_id=nid("id"), mpid=mpid, key_type=ktype, key_value=key.lower(),
                  source_id="sample_gen", first_seen_at=now - 200 * DAY)

            if ch in ("open_web", "native_newsletter", "search_ai", "commerce_fintech") and ptype in ("website", "newsletter"):
                pass
            # ---------------- channel specific data ----------------
            if ch == "open_web":
                visits = boost or 10 ** rng.normal(6.2, 0.9)
                rank = (2.0e9 / visits) ** (1 / 0.8) * rng.uniform(0.8, 1.25)   # SYNTHETIC dev generator only
                M(mpid, "tranco_rank", rank, True, "rank", "tranco")
                M(mpid, "crux_rank_bucket", 10 ** np.ceil(np.log10(rank)), True, "rank", "crux")
                M(mpid, "referring_domains", visits ** 0.5 * rng.uniform(0.5, 2), True)
                if maybe(0.7):
                    M(mpid, "est_monthly_visits", visits, False)
                if maybe(0.8):
                    M(mpid, "pages_per_session", float(np.clip(rng.lognormal(0.85, 0.35), 1.2, 6)), False)
                Q(mpid, "brand_safety", beta(8, 1), False, model="qwen3guard-stub")
                if maybe(0.85):
                    Q(mpid, "ads_txt_hygiene", beta(6, 1.5), True)
                Q(mpid, "commercial_content_share", beta(2, 2), False)
                supply(mpid, beta(3, 2)); tech(mpid, min(45, rng.gamma(4, 5))); surfaces(mpid, "display_slot")
                obs(mpid, "domain", key.lower(), "content_changed", float(rng.exponential(6)))
            elif ch == "native_newsletter":
                M(mpid, "est_monthly_readers", 10 ** rng.normal(5.3, 0.8), False)
                M(mpid, "tranco_rank", 10 ** rng.normal(5.0, 0.6), True, "rank", "tranco")
                M(mpid, "items_per_visit", float(np.clip(rng.normal(1.8, 0.6), 1, 4)), False)
                Q(mpid, "brand_safety", beta(8, 1), False, model="qwen3guard-stub")
                Q(mpid, "ads_txt_hygiene", beta(5, 2), True)
                Q(mpid, "sponsored_label_ok", beta(5, 1.5), False, model="qwen3-vl-stub")
                Q(mpid, "commercial_content_share", beta(2, 2), False)
                supply(mpid, beta(3, 3)); surfaces(mpid, "native_card", pages=("article",)); tech(mpid, rng.gamma(2, 3), 0.2)
                obs(mpid, "feed_url", f"https://{key}/rss", "content_changed", float(rng.exponential(5)))
            elif ch == "programmatic":
                pubs = 10 ** rng.normal(3.0, 0.7)
                M(mpid, "connected_publishers", pubs, True)
                M(mpid, "active_advertisers", 10 ** rng.normal(2.0, 0.6), True)
                M(mpid, "format_count", int(rng.integers(1, 6)), True)
                if maybe(0.6):
                    M(mpid, "est_monthly_impressions", pubs * 10 ** rng.normal(6.3, 0.5), False)
                Q(mpid, "sellers_json_direct_share", beta(3, 3), True)
                Q(mpid, "sellers_json_completeness", beta(6, 2), True)
                Q(mpid, "ads_txt_hygiene", beta(6, 2), True)
                if maybe(0.6):
                    Q(mpid, "ctr_prior_index", beta(2, 4), False, model="priors_v0.1_baseline")
                supply(mpid, 0.5)
                obs(mpid, "seller_id", f"sell-{i}", "content_changed", float(rng.exponential(20)))
            elif ch == "search_ai":
                M(mpid, "est_monthly_visits", 10 ** rng.normal(6.0, 1.0), False)
                M(mpid, "tranco_rank", 10 ** rng.normal(4.5, 0.8), True, "rank", "tranco")
                if maybe(0.7):
                    M(mpid, "queries_per_user", float(np.clip(rng.normal(5, 2), 1, 15)), False)
                Q(mpid, "brand_safety", beta(8, 1.5), False, model="qwen3guard-stub")
                Q(mpid, "source_trust", beta(5, 2), False)
                Q(mpid, "ads_txt_hygiene", beta(5, 2), True)
                Q(mpid, "commercial_query_share", beta(2, 3), False)
                supply(mpid, 0.5); surfaces(mpid, "display_slot", pages=("homepage",)); tech(mpid, rng.gamma(3, 4))
                obs(mpid, "domain", key, "content_changed", float(rng.exponential(10)))
            elif ch == "social":
                subs = boost or 10 ** rng.normal(5.3, 0.9)
                M(mpid, "subscribers", subs, True)
                M(mpid, "total_views", subs * rng.uniform(20, 300), True)
                M(mpid, "views_per_video", subs * rng.uniform(0.05, 0.4), True)
                M(mpid, "videos_per_month", float(rng.integers(2, 30)), True)
                M(mpid, "engagement_rate", float(rng.uniform(0.005, 0.12)), True, "ratio")
                Q(mpid, "brand_safety", beta(7, 1.5), False, model="qwen3guard-stub")
                Q(mpid, "upload_consistency", beta(4, 2), True)
                Q(mpid, "sponsor_mention_share", beta(1.5, 6), False)
                for _ in range(int(rng.integers(0, 8))):
                    R.add("advertiser_observation", adv_obs_id=nid("ao"), mpid=mpid, advertiser_name=f"adv_{rng.integers(1, 99)}",
                          format="video", source_id="sample_gen", observed_at=now)
                obs(mpid, "yt_channel_id", key.lower(), "content_changed", float(rng.exponential(4)))
            elif ch == "community_creator":
                followers = 10 ** rng.normal(4.8, 0.8)
                M(mpid, "followers", followers, True)
                if i % 3 == 0:                                  # podcast
                    M(mpid, "qualified_downloads", followers * rng.uniform(0.5, 4), False)
                    M(mpid, "eligible_ad_slots", float(rng.integers(1, 5)), True)
                else:                                           # stream
                    M(mpid, "avg_viewers", followers * rng.uniform(0.005, 0.08), True)
                    M(mpid, "streams_per_month", float(rng.integers(4, 30)), True)
                    M(mpid, "avg_stream_hours", float(rng.uniform(1, 5)), True)
                if maybe(0.5):
                    M(mpid, "engagement_rate", float(rng.uniform(0.005, 0.1)), False, "ratio")
                Q(mpid, "brand_safety", beta(6, 2), False, model="qwen3guard-stub")
                Q(mpid, "upload_consistency", beta(4, 2), True)
                Q(mpid, "sponsor_mention_share", beta(1.5, 5), False)
                obs(mpid, "handle", key.lower(), "content_changed", float(rng.exponential(6)))
            elif ch in ("apps_games", "commerce_fintech"):
                dau_ = boost or 10 ** rng.normal(5.0, 0.9)
                installs = dau_ / rng.uniform(0.02, 0.1)
                M(mpid, "installs_bucket", 10 ** np.floor(np.log10(installs)), True, "count", "store")
                M(mpid, "ratings_count", installs * rng.uniform(0.005, 0.03), True, "count", "store")
                M(mpid, "avg_rating", float(rng.uniform(3.4, 4.7)), True, "stars", "store")
                if maybe(0.7):
                    M(mpid, "dau", dau_, False)
                if maybe(0.7):
                    M(mpid, "sessions_per_user_day", float(rng.uniform(1, 5)), False)
                if maybe(0.5):
                    M(mpid, "ad_triggers_per_session", float(rng.uniform(0.1, 1.5) * (0.4 if ch == "commerce_fintech" else 1)), False)
                Q(mpid, "brand_safety", beta(9, 1), False, model="qwen3guard-stub")
                Q(mpid, "ads_txt_hygiene", beta(5, 2), True)
                Q(mpid, "transaction_flow_share", beta(5, 2) if ch == "commerce_fintech" else beta(1.5, 5), False)
                supply(mpid, beta(3, 2))
                for _ in range(int(np.clip(rng.gamma(3, 4), 0, 30))):
                    R.add("tech_signal", tech_id=nid("ts"), mpid=mpid, tech_name=f"sdk_{rng.integers(1, 80)}", category="sdk",
                          source_id="playwright", first_seen_at=now - 90 * DAY)
                surfaces(mpid, "interstitial", pages=("app_screen",), devices=("mobile",))
                obs(mpid, "ios_bundle_id", key.lower(), "app_updated", float(rng.exponential(10)))
            elif ch == "video_ctv":
                M(mpid, "est_monthly_viewers", 10 ** rng.normal(5.8, 0.9), False)
                M(mpid, "avg_minutes_per_session", float(rng.uniform(8, 45)), False)
                if maybe(0.6):
                    M(mpid, "sessions_per_user_month", float(rng.uniform(3, 20)), False)
                Q(mpid, "brand_safety", beta(7, 1.5), False, model="qwen3guard-stub")
                Q(mpid, "ads_txt_hygiene", beta(5, 2), True)
                Q(mpid, "vast_omid_ok", float(rng.random() < 0.8), True)
                Q(mpid, "commercial_content_share", beta(2, 3), False)
                supply(mpid, beta(3, 2)); surfaces(mpid, "preroll", pages=("app_screen",), devices=("ctv",)); tech(mpid, rng.gamma(2, 3))
                obs(mpid, "domain", key, "content_changed", float(rng.exponential(9)))
            elif ch == "dooh":
                M(mpid, "screen_count", float(max(1, int(10 ** rng.normal(1.2, 0.6)))), True, "count", "sample_gen")
                M(mpid, "plays_per_day", float(rng.uniform(100, 600)), True)
                M(mpid, "audience_per_play", float(rng.uniform(5, 120)), False)
                M(mpid, "population_in_radius", 10 ** rng.normal(5.0, 0.5), True)
                if maybe(0.5):
                    M(mpid, "monthly_footfall", 10 ** rng.normal(5.2, 0.7), False)
                M(mpid, "dwell_seconds", float(rng.uniform(3, 40)), False, "seconds")
                Q(mpid, "venue_quality", beta(4, 2), False)
                Q(mpid, "brand_safety", beta(9, 1), False, model="venue-rules")
                surfaces(mpid, "screen_play", pages=("app_screen",), devices=("ctv",))
                obs(mpid, "osm_id", key, "venue_updated", float(rng.exponential(40)))
            R.add("snapshot", snapshot_id=f"snap_{week.replace('-', '').lower()}_{mpid}", mpid=mpid, snapshot_week=week,
                  as_of=now, kind="weekly", state_json="{}")

    order = ["source_registry", "organization", "media_property", "identifier", "attention_metric", "quality_signal",
             "supply_edge", "tech_signal", "ad_surface", "advertiser_observation", "observation", "snapshot"]
    ts = {"attention_metric": ("observed_at",), "quality_signal": ("observed_at",), "supply_edge": ("first_seen_at",),
          "tech_signal": ("first_seen_at",), "ad_surface": ("observed_at",), "advertiser_observation": ("observed_at",),
          "observation": ("observed_at", "valid_from"), "media_property": ("first_seen_at",),
          "identifier": ("first_seen_at",), "snapshot": ("as_of",)}
    for t in order:
        _bulk(con, t, R.t.get(t, []), ts.get(t, ()))
    counts = {t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in order}
    con.close()
    return {"db": db_path, "week": week, "rows": counts}
