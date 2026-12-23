"""Group B entry point (reference implementation for Arya): Silver Parquet -> schema v1 tables.

1. new silver files only (loaded_file)          4. facts written with their MPID
2. identity hints + property hints stored       5. observation.valid_to closed (bitemporal)
3. MPID resolution (union-find, exact keys only) 6. seller_dropped / tech_removed applied

MPID rules (Layer Ownership PDF): join keys strongest first, only exact keys merge automatically, fuzzy or
low-confidence links go to review (identity_edge.decision = 'pending_review').
"""
from __future__ import annotations

import hashlib
import json
import uuid
from collections import defaultdict
from pathlib import Path

import pandas as pd

from . import settings
from .storage import SILVER_COLUMNS

AUTO_MERGE = {"human_review": 0, "seed_curated": 1, "same_record": 2, "seller_ads_txt": 3, "dev_website": 4,
              "seed_handle_lookup": 5, "shared_domain": 6, "seed_store_search": 7, "seed_podcast_search": 8}
PLATFORM_SQL = ("CASE WHEN key_type = 'domain' THEN 'web' "
                "WHEN key_type IN ('ios_bundle_id', 'app_store_id') THEN 'ios' "
                "WHEN key_type = 'android_package' THEN 'android' ELSE 'other' END")
HINT_PRIORITY = {"seed": 0}          # the curated seed hint names the property when present
DEV_WEBSITE_MAX_APPS = 2             # a developer domain linking more apps is an organization, not one property


def _h(*parts) -> str:
    return hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest()[:16]


def new_files(con) -> dict[str, list[str]]:
    done = {r[0] for r in con.execute("SELECT path FROM loaded_file").fetchall()}
    out = {}
    for table in SILVER_COLUMNS:
        files = sorted(str(p) for p in (settings.SILVER / table).glob("*/*/*.parquet") if str(p) not in done)
        if files:
            out[table] = files
    return out


def read(con, files: list[str]) -> pd.DataFrame:
    if not files:
        return pd.DataFrame()
    lst = ",".join("'" + f.replace("'", "''") + "'" for f in files)
    return con.execute(f"SELECT * FROM read_parquet([{lst}], union_by_name=true)").df()


# ------------------------------------------------------------------------------ resolution
class UF:
    def __init__(self):
        self.p = {}

    def find(self, x):
        self.p.setdefault(x, x)
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[rb] = ra
        return self.find(a)


def resolve(con) -> dict:
    """Recompute components from every stored hint. Returns {(key_type,key_value): mpid}."""
    hints = con.execute("SELECT key_type, key_value, to_key_type, to_key_value, match_key, confidence "
                        "FROM identity_hint").fetchall()
    props = con.execute("SELECT key_type, key_value, display_name, property_type, channel, category, language, "
                        "org_name, CAST(attributes AS VARCHAR), observed_at FROM property_hint").fetchall()

    # degree guard for developer websites
    dev_apps = defaultdict(set)
    for kt, kv, tkt, tkv, mk, c in hints:
        if mk == "dev_website":
            dev_apps[(tkt, tkv)].add((kt, kv))

    def decision(kt, kv, tkt, tkv, mk, c):
        if mk not in AUTO_MERGE or (c or 0) < 1.0:
            return "pending_review", "low_confidence_or_fuzzy"
        if mk == "dev_website" and len(dev_apps[(tkt, tkv)]) > DEV_WEBSITE_MAX_APPS:
            return "pending_review", "developer_domain_shared_by_many_apps"
        return "auto_merged", None

    # human review decisions survive rebuilds: seeds/identity_overrides.csv
    overrides = {}
    ov = settings.ROOT / "seeds" / "identity_overrides.csv"
    if ov.exists():
        import csv
        with open(ov, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                a, b = (r["key_type"], r["key_value"]), (r["to_key_type"], r["to_key_value"])
                overrides[(a, b)] = overrides[(b, a)] = r["decision"].strip()
                if r["decision"].strip() == "approved":
                    hints.append((*a, *b, "human_review", 1.0))

    # review-screen decisions stored in the DB (Arya V1) count the same as the overrides file
    try:
        for a1, a2, b1, b2, dec in con.execute(
                """SELECT fi.key_type, fi.key_value, ti.key_type, ti.key_value, e.decision FROM identity_edge e
                   JOIN identifier fi ON fi.identifier_id = e.from_identifier
                   JOIN identifier ti ON ti.identifier_id = e.to_identifier
                   WHERE e.decision IN ('approved', 'rejected') AND e.reviewed_by IS NOT NULL""").fetchall():
            a, b = (a1, a2), (b1, b2)
            overrides.setdefault((a, b), dec)
            overrides.setdefault((b, a), dec)
            if dec == "approved":
                hints.append((*a, *b, "human_review", 1.0))
    except Exception:
        pass

    uf = UF()
    seed_of = {}                          # component root -> seed key (two different seeds never merge)
    decisions = {}
    for kt, kv, tkt, tkv, mk, c in sorted(hints, key=lambda h: AUTO_MERGE.get(h[4], 99)):
        a, b = (kt, kv), (tkt, tkv)
        d, why = decision(kt, kv, tkt, tkv, mk, c)
        if overrides.get((a, b)) == "rejected":
            d, why = "rejected", "human_review"
        elif overrides.get((a, b)) == "approved":
            d, why = "auto_merged", "human_review"
        if d == "auto_merged":
            ra, rb = uf.find(a), uf.find(b)
            sa = seed_of.get(ra) or (a if kt == "seed" else None)
            sb = seed_of.get(rb) or (b if tkt == "seed" else None)
            if sa and sb and sa != sb:
                d, why = "pending_review", "would_merge_two_seeds"
            else:
                r = uf.union(a, b)
                if sa or sb:
                    seed_of[r] = sa or sb
        decisions[(a, b, mk)] = (d, why, c)

    hint_of = defaultdict(list)
    for row in props:
        k = (row[0], row[1])
        uf.find(k)
        hint_of[uf.find(k)].append(row)

    existing = dict(((kt, kv), m) for kt, kv, m in con.execute(
        "SELECT key_type, key_value, mpid FROM identifier WHERE mpid IS NOT NULL").fetchall())
    merged_into = dict(con.execute("SELECT mpid, merged_into FROM media_property WHERE merged_into IS NOT NULL").fetchall())

    def live(m):
        seen = set()
        while m in merged_into and m not in seen:
            seen.add(m)
            m = merged_into[m]
        return m

    members = defaultdict(list)
    for k in list(uf.p):
        members[uf.find(k)].append(k)

    key_mpid, new_props, merges = {}, [], []
    for root, keys in members.items():
        hs = hint_of.get(root)
        if not hs:
            continue                      # keys with no property hint (e.g. a reseller's seller id) stay unresolved
        old = sorted({live(existing[k]) for k in keys if k in existing})
        anchor = next((k for k in sorted(keys) if k[0] == "seed"), sorted(keys)[0])
        mpid = old[0] if old else "mp_" + _h(*anchor)[:12]
        for o in old[1:]:
            merges.append((o, mpid))
        hs.sort(key=lambda r: (HINT_PRIORITY.get(r[0], 1), str(r[9])))
        best = hs[0]
        attrs = {}
        for r in reversed(hs):
            try:
                attrs.update(json.loads(r[8]) if r[8] else {})
            except Exception:
                pass
        cat = next((r[5] for r in hs if r[5]), None)
        if cat:
            attrs["category"] = cat
        attrs["identity_keys"] = len(keys)
        new_props.append(dict(mpid=mpid, name=best[2] or best[1], ptype=best[3] or "website", channel=best[4],
                              lang=next((r[6] for r in hs if r[6]), None), org=next((r[7] for r in hs if r[7]), None),
                              attrs=attrs, first=min(str(r[9]) for r in hs), was_new=not old))
        for k in keys:
            key_mpid[k] = mpid
    return {"key_mpid": key_mpid, "props": new_props, "merges": merges, "decisions": decisions,
            "existing": existing}


def apply_resolution(con, res) -> dict:
    stats = defaultdict(int)
    for p in res["props"]:
        org_id = None
        if p["org"]:
            org_id = "org_" + _h(p["org"].lower())
            con.execute("INSERT INTO organization (org_id, name, normalized_name) VALUES (?,?,?) "
                        "ON CONFLICT (org_id) DO NOTHING", [org_id, p["org"], p["org"].lower().strip()])
        if p["was_new"]:
            con.execute("INSERT INTO media_property (mpid, org_id, display_name, property_type, channel, "
                        "primary_language, first_seen_at, attributes) VALUES (?,?,?,?,?,?,?,?) "
                        "ON CONFLICT (mpid) DO NOTHING",
                        [p["mpid"], org_id, p["name"], p["ptype"], p["channel"], p["lang"], p["first"],
                         json.dumps(p["attrs"], default=str)])
            stats["properties_new"] += 1
        else:
            con.execute("UPDATE media_property SET display_name=?, channel=?, attributes=? WHERE mpid=?",
                        [p["name"], p["channel"], json.dumps(p["attrs"], default=str), p["mpid"]])
    for old, new in res["merges"]:
        con.execute("UPDATE media_property SET status='merged', merged_into=? WHERE mpid=?", [new, old])
        stats["properties_merged"] += 1
    # identifiers: written once, with their final MPID
    for (kt, kv), mpid in res["key_mpid"].items():
        if (kt, kv) in res["existing"]:
            continue
        plat = {"domain": "web", "ios_bundle_id": "ios", "app_store_id": "ios", "android_package": "android"}.get(kt, "other")
        con.execute("INSERT INTO identifier (identifier_id, mpid, key_type, key_value, platform, source_id, first_seen_at) "
                    "VALUES (?,?,?,?,?,NULL,now()) ON CONFLICT DO NOTHING", ["id_" + _h(kt, kv), mpid, kt, kv, plat])
        stats["identifiers_new"] += 1
    ids = dict(((kt, kv), i) for i, kt, kv in con.execute(
        "SELECT identifier_id, key_type, key_value FROM identifier").fetchall())
    have = {r[0] for r in con.execute("SELECT edge_id FROM identity_edge").fetchall()}
    for (a, b, mk), (d, why, c) in res["decisions"].items():
        if a not in ids or b not in ids:
            continue
        eid = "edge_" + _h(*a, *b, mk)
        if eid in have:
            con.execute("UPDATE identity_edge SET decision=?, confidence=? WHERE edge_id=? AND decision NOT IN "
                        "('approved','rejected')", [d, c or 0.0, eid])
        else:
            con.execute("INSERT INTO identity_edge (edge_id, from_identifier, to_identifier, match_key, confidence, "
                        "decision, model_version) VALUES (?,?,?,?,?,?,?)",
                        [eid, ids[a], ids[b], mk, c or 0.0, d, "rules-v1" + (f" ({why})" if why else "")])
            stats["edges_new"] += 1
            stats[f"edges_{d}"] += 1
    return dict(stats)


def suggest_new(con, mpids) -> int:
    """Arya V1 fuzzy matching: for each NEW property, suggest possible same-organisation properties.
    Only writes identity_edge rows with decision='pending_review' - nothing is merged without a person."""
    if not mpids:
        return 0
    try:
        from atlas_storage import fuzzy
    except Exception:            # rapidfuzz not installed -> skip, never break the load
        return 0
    n = 0
    for mpid in mpids:
        row = con.execute("""SELECT i.identifier_id, p.display_name FROM identifier i JOIN media_property p USING (mpid)
                             WHERE p.mpid = ? AND p.status = 'active' AND i.key_type <> 'seed'
                             ORDER BY i.key_type LIMIT 1""", [mpid]).fetchone()
        if not row or not row[1]:
            continue
        try:
            n += len(fuzzy.suggest_for(con, row[0], row[1]))
        except Exception:
            continue
    return n


# ------------------------------------------------------------------------------ facts
def _mpid_col(df, key_mpid):
    return [key_mpid.get((kt, kv)) for kt, kv in zip(df["key_type"], df["key_value"])]


def load_facts(con, frames: dict[str, pd.DataFrame], key_mpid: dict) -> dict:
    stats = defaultdict(int)

    def prep(name):
        df = frames.get(name)
        if df is None or df.empty:
            return None
        df = df.copy()
        df["mpid"] = _mpid_col(df, key_mpid)
        stats[f"{name}_unresolved"] += int(df["mpid"].isna().sum())
        return df

    df = prep("attention_metric")
    if df is not None:
        df = df[df["mpid"].notna()].copy()
        df["metric_id"] = [uuid.uuid4().hex for _ in range(len(df))]
        con.register("t_att", df)
        con.execute("INSERT INTO attention_metric (metric_id, mpid, metric_name, value, unit, platform, is_measured, "
                    "period_start, period_end, source_id, observed_at) "
                    f"SELECT metric_id, mpid, metric_name, value, unit, {PLATFORM_SQL}, is_measured, "
                    "TRY_CAST(period_start AS DATE), TRY_CAST(period_end AS DATE), source_id, "
                    "CAST(observed_at AS TIMESTAMPTZ) FROM t_att")
        stats["attention_metric"] += len(df)

    df = prep("quality_signal")
    if df is not None:
        df = df[df["mpid"].notna()].copy()
        df["signal_id"] = [uuid.uuid4().hex for _ in range(len(df))]
        con.register("t_q", df)
        con.execute("INSERT INTO quality_signal (signal_id, mpid, signal_name, value, label, unit, platform, "
                    "is_measured, model_version, source_id, observed_at) "
                    f"SELECT signal_id, mpid, signal_name, value, label, unit, {PLATFORM_SQL}, is_measured, "
                    "model_version, source_id, CAST(observed_at AS TIMESTAMPTZ) FROM t_q")
        stats["quality_signal"] += len(df)

    df = prep("supply_edge")
    if df is not None:
        df = df[df["mpid"].notna()].copy()
        df["supply_id"] = ["sup_" + _h(m, a, s, r) for m, a, s, r in
                           zip(df["mpid"], df["ad_system_domain"], df["seller_id"], df["relationship"])]
        df = df.drop_duplicates(subset=["mpid", "ad_system_domain", "seller_id", "relationship"], keep="last")
        con.register("t_sup", df)
        con.execute("""INSERT INTO supply_edge (supply_id, mpid, ad_system_domain, seller_id, relationship,
                           cert_authority_id, source_id, first_seen_at, last_seen_at, source_file)
                       SELECT supply_id, mpid, ad_system_domain, seller_id, relationship, cert_authority_id, source_id,
                              CAST(observed_at AS TIMESTAMPTZ), CAST(observed_at AS TIMESTAMPTZ), source_file FROM t_sup
                       ON CONFLICT (mpid, ad_system_domain, seller_id, relationship)
                       DO UPDATE SET last_seen_at = excluded.last_seen_at""")
        stats["supply_edge"] += len(df)

    df = frames.get("seller_info")
    if df is not None and not df.empty:
        con.register("t_si", df)
        con.execute("""UPDATE supply_edge s SET seller_name = t.seller_name, seller_type = t.seller_type,
                          is_confidential = t.is_confidential
                       FROM (SELECT ad_system_domain, seller_id, arg_max(seller_name, observed_at) AS seller_name,
                                    arg_max(seller_type, observed_at) AS seller_type,
                                    arg_max(is_confidential, observed_at) AS is_confidential
                             FROM t_si GROUP BY 1, 2) t
                       WHERE s.ad_system_domain = t.ad_system_domain AND s.seller_id = t.seller_id""")
        stats["seller_info"] += len(df)

    df = prep("tech_signal")
    if df is not None:
        df = df[df["mpid"].notna()].drop_duplicates(subset=["mpid", "tech_name"], keep="last").copy()
        df["tech_id"] = ["tech_" + _h(m, t) for m, t in zip(df["mpid"], df["tech_name"])]
        con.register("t_tech", df)
        con.execute(f"""INSERT INTO tech_signal (tech_id, mpid, tech_name, category, version, source_id, first_seen_at,
                           last_seen_at, attributes, is_measured, platform)
                       SELECT tech_id, mpid, tech_name, category, version, source_id, CAST(observed_at AS TIMESTAMPTZ),
                              CAST(observed_at AS TIMESTAMPTZ), CAST(attributes AS JSON), is_measured, {PLATFORM_SQL}
                       FROM t_tech
                       ON CONFLICT (tech_id) DO UPDATE SET last_seen_at = excluded.last_seen_at""")
        stats["tech_signal"] += len(df)

    df = prep("ad_surface")
    if df is not None:
        df = df[df["mpid"].notna()].copy()
        for (m, dev, pt) in df[["mpid", "device", "page_type"]].drop_duplicates().itertuples(index=False):
            con.execute("DELETE FROM ad_surface WHERE mpid=? AND device=? AND page_type=?", [m, dev, pt])
        df["surface_id"] = [uuid.uuid4().hex for _ in range(len(df))]
        con.register("t_ads", df)
        con.execute(f"""INSERT INTO ad_surface (surface_id, mpid, surface_type, page_type, device, width_px, height_px,
                           position, platform, source_id, observed_at, attributes, is_measured, model_version)
                       SELECT surface_id, mpid, surface_type, page_type, device, width_px, height_px, position,
                              {PLATFORM_SQL}, source_id, CAST(observed_at AS TIMESTAMPTZ), CAST(attributes AS JSON),
                              is_measured, model_version
                       FROM t_ads""")
        stats["ad_surface"] += len(df)

    df = prep("advertiser_observation")
    if df is not None:
        df["adv_obs_id"] = [uuid.uuid4().hex for _ in range(len(df))]
        con.register("t_adv", df)
        con.execute("""INSERT INTO advertiser_observation (adv_obs_id, mpid, advertiser_name, advertiser_ext_id,
                           creative_id, format, first_shown, last_shown, region, source_id, observed_at, attributes)
                       SELECT adv_obs_id, mpid, advertiser_name, advertiser_ext_id,
                           creative_id, format, TRY_CAST(first_shown AS DATE), TRY_CAST(last_shown AS DATE), region,
                           source_id, CAST(observed_at AS TIMESTAMPTZ), CAST(attributes AS JSON) FROM t_adv""")
        stats["advertiser_observation"] += len(df)

    df = prep("observation")
    if df is not None:
        df["obs_id"] = [uuid.uuid4().hex for _ in range(len(df))]
        con.register("t_obs", df)
        con.execute(f"""INSERT INTO observation (obs_id, mpid, key_type, key_value, platform, field, value_num,
                           value_text, value_json, unit, is_measured, observed_at, valid_from, valid_to, content_hash,
                           source_id, bronze_path, request_cost, licence, commercial_ok)
                       SELECT obs_id, mpid, key_type, key_value, {PLATFORM_SQL}, field, value_num, value_text,
                           CAST(value_json AS JSON), unit, coalesce(is_measured, true), CAST(observed_at AS TIMESTAMPTZ),
                           TRY_CAST(valid_from AS TIMESTAMPTZ), NULL, content_hash, source_id, bronze_path,
                           request_cost, licence, commercial_ok FROM t_obs""")
        con.execute("UPDATE observation SET valid_from = observed_at WHERE valid_from IS NULL")
        stats["observation"] += len(df)
        # dropped sellers / removed tech leave the current-state tables (history stays in observation + snapshots)
        for m, field, val in df[df["field"].isin(["event:seller_dropped", "event:tech_removed"])][
                ["mpid", "field", "value_text"]].itertuples(index=False):
            if m is None or val is None:
                continue
            if field == "event:seller_dropped":
                a, s, r = val.split("|")
                con.execute("DELETE FROM supply_edge WHERE mpid=? AND ad_system_domain=? AND seller_id=? "
                            "AND relationship=?", [m, a, s, r])
            else:
                con.execute("DELETE FROM tech_signal WHERE mpid=? AND tech_name=?", [m, val])

    # bitemporal: close the previous version of each (key, field)
    con.execute("""UPDATE observation o SET valid_to = n.next_from
                   FROM (SELECT obs_id, lead(valid_from) OVER (PARTITION BY key_type, key_value, field
                                                               ORDER BY valid_from, observed_at) AS next_from
                         FROM observation WHERE field NOT LIKE 'event:%') AS n
                   WHERE o.obs_id = n.obs_id AND o.valid_to IS NULL AND n.next_from IS NOT NULL""")

    df = frames.get("fetch_log")
    if df is not None and not df.empty:
        con.register("t_fl", df)
        con.execute("INSERT INTO fetch_log SELECT source_id, key_type, key_value, status, http_status, content_hash, "
                    "changed, detail, CAST(observed_at AS TIMESTAMPTZ) FROM t_fl")
        stats["fetch_log"] += len(df)
    return dict(stats)


def run(con) -> dict:
    files = new_files(con)
    if not files:
        return {"files": 0}
    frames = {t: read(con, f) for t, f in files.items()}
    con.execute("BEGIN")
    try:
        if "identity_hint" in frames:
            con.register("t_ih", frames["identity_hint"])
            con.execute("""INSERT INTO identity_hint SELECT key_type, key_value, to_key_type, to_key_value, match_key,
                               confidence, source_id, CAST(observed_at AS TIMESTAMPTZ) FROM t_ih
                           ON CONFLICT DO UPDATE SET confidence = excluded.confidence, observed_at = excluded.observed_at""")
        if "property_hint" in frames:
            ph = frames["property_hint"].drop_duplicates(subset=["key_type", "key_value", "source_id"], keep="last")
            con.register("t_ph", ph)
            con.execute("""INSERT INTO property_hint SELECT key_type, key_value, display_name, property_type, channel,
                               category, language, org_name, CAST(attributes AS JSON), source_id,
                               CAST(observed_at AS TIMESTAMPTZ) FROM t_ph
                           ON CONFLICT DO UPDATE SET display_name = excluded.display_name, channel = excluded.channel,
                               category = excluded.category, attributes = excluded.attributes,
                               observed_at = excluded.observed_at""")
        res = resolve(con)
        stats = apply_resolution(con, res)
        live = dict(con.execute("SELECT mpid, coalesce(merged_into, mpid) FROM media_property").fetchall())
        key_mpid = {k: live.get(m, m) for k, m in res["key_mpid"].items()}
        stats.update(load_facts(con, frames, key_mpid))
        # observations that arrived before their key belonged to a property
        con.execute("""UPDATE observation o SET mpid = coalesce(p.merged_into, i.mpid)
                       FROM identifier i JOIN media_property p ON p.mpid = i.mpid
                       WHERE o.mpid IS NULL AND o.key_type = i.key_type AND o.key_value = i.key_value""")
        for t, fl in files.items():
            for f in fl:
                con.execute("INSERT INTO loaded_file (path, rows) VALUES (?, ?)", [f, 0])
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    stats["files"] = sum(len(v) for v in files.values())
    stats["fuzzy_suggestions"] = suggest_new(con, [p["mpid"] for p in res["props"] if p["was_new"]])
    stats["properties_total"] = con.execute("SELECT count(*) FROM media_property WHERE status='active'").fetchone()[0]
    return stats
