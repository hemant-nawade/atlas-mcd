"""Task 5 – verify the 48 YouTube handles + 50 apps (with Sneha).

Checks every seed against the live source AND against our DB, and writes a
report you two go through together. It changes nothing in the DB.

    V1 (default): checks the REAL seed list seeds/india_seed.csv
        python -m atlas_storage.verify_seeds
      - YouTube: every yt_handle in the seed file, expected MPID = the seed's MPID in Atlas
      - iOS: every ios_bundle_id that Atlas linked to a seed, checked live with Apple lookup
      - Android: every android_package linked to a seed -> manual Play check (Play is under legal review)
    Arya's CSV mode still works:  --youtube seeds/youtube_handles.csv --apps seeds/apps.csv

Env:  YOUTUBE_API_KEY (same key as the pipeline; YT_API_KEY also accepted). channels.list = 1 unit per call.
Report: data/seed_verification.csv (and the verified column is NOT changed automatically: a person signs off).

Status per row
  ok              live source found, name matches, mapped to the expected MPID
  name_mismatch   live name looks different from the expected name (check by eye)
  domain_mismatch iOS developer website is not the expected domain
  not_found       handle / bundle does not exist on the live source
  not_in_db       exists live but no identifier row in Atlas yet
  wrong_mpid      identifier sits under a different property than expected
  manual_check    Android: Google Play scraping is under legal review, so a
                  person opens the Play link and confirms
"""
from __future__ import annotations

import argparse
import csv
import os
import time
from urllib.parse import urlparse

import httpx
from rapidfuzz import fuzz

from . import db
from .fuzzy import normalize_org

try:                                     # same honest User-Agent as every Atlas connector
    from atlas.settings import USER_AGENT as _UA
except Exception:  # pragma: no cover
    _UA = "Atlas-MCD-Collector/1.0"
UA = {"User-Agent": _UA}
NAME_OK = 80          # rapidfuzz score 0-100


def _domain(url: str | None) -> str:
    if not url:
        return ""
    host = urlparse(url if "//" in url else "//" + url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def _db_lookup(con, key_type: str, key_value: str):
    if con is None:
        return None
    return con.execute(
        """SELECT p.mpid, p.display_name FROM identifier i
           JOIN media_property p ON p.mpid = i.mpid
           WHERE i.key_type = ? AND lower(i.key_value) = lower(?)""",
        [key_type, key_value]).fetchone()


def _judge(live_name, expected_name, db_row, expected_mpid):
    if db_row is None:
        return "not_in_db"
    if expected_mpid and db_row[0] != expected_mpid:
        return "wrong_mpid"
    if expected_name and fuzz.token_set_ratio(normalize_org(live_name or ""),
                                              normalize_org(expected_name)) < NAME_OK:
        return "name_mismatch"
    return "ok"


def check_youtube(client, con, row, key):
    handle = row["handle"].strip()
    handle = handle if handle.startswith("@") else "@" + handle
    r = client.get("https://www.googleapis.com/youtube/v3/channels",
                   params={"part": "snippet,statistics", "forHandle": handle, "key": key})
    r.raise_for_status()
    items = r.json().get("items", [])
    if not items:
        return {**row, "status": "not_found"}
    ch = items[0]
    db_row = (_db_lookup(con, "handle", handle) or
              _db_lookup(con, "yt_channel_id", ch["id"]))
    return {**row, "live_name": ch["snippet"]["title"], "live_id": ch["id"],
            "subscribers": ch["statistics"].get("subscriberCount", ""),
            "db_mpid": db_row[0] if db_row else "",
            "status": _judge(ch["snippet"]["title"], row.get("expected_name"),
                             db_row, row.get("expected_mpid"))}


def check_ios(client, con, row):
    r = client.get("https://itunes.apple.com/lookup",
                   params={"bundleId": row["app_id"], "country": "in"})
    r.raise_for_status()
    res = r.json().get("results", [])
    time.sleep(3.2)                       # Apple Search API ~20 calls/min
    if not res:
        return {**row, "status": "not_found"}
    app = res[0]
    db_row = _db_lookup(con, "ios_bundle_id", row["app_id"])
    status = _judge(app.get("sellerName"), row.get("expected_name"), db_row,
                    row.get("expected_mpid"))
    exp_dom = _domain(row.get("expected_domain"))
    if status == "ok" and exp_dom and _domain(app.get("sellerUrl")) != exp_dom:
        status = "domain_mismatch"
    return {**row, "live_name": app.get("trackName"), "live_id": app.get("trackId"),
            "developer_site": app.get("sellerUrl", ""),
            "db_mpid": db_row[0] if db_row else "", "status": status}


def check_android(con, row):
    db_row = _db_lookup(con, "android_package", row["app_id"])
    return {**row, "play_url": f"https://play.google.com/store/apps/details?id={row['app_id']}&gl=IN",
            "db_mpid": db_row[0] if db_row else "",
            "status": "manual_check" if db_row else "not_in_db"}


def seed_rows(con, seed_csv: str):
    """Rows for the YouTube and app checks, built from the real seed file + what Atlas linked to each seed."""
    yt, apps = [], []
    for r in csv.DictReader(open(seed_csv, encoding="utf-8")):
        seed = _db_lookup(con, "seed", r["seed_id"]) if con is not None else None
        mpid = seed[0] if seed else ""
        if (r.get("yt_handle") or "").strip():
            yt.append({"seed_id": r["seed_id"], "handle": r["yt_handle"].strip(), "expected_name": r["name"],
                       "expected_mpid": mpid})
        if con is not None and mpid:
            for kt, kv in con.execute("SELECT key_type, key_value FROM identifier WHERE mpid = ? AND key_type IN "
                                      "('ios_bundle_id', 'android_package')", [mpid]).fetchall():
                apps.append({"seed_id": r["seed_id"], "platform": "ios" if kt == "ios_bundle_id" else "android",
                             "app_id": kv, "expected_name": r["name"], "expected_domain": r.get("domain") or "",
                             "expected_mpid": mpid})
    return yt, apps


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", default="seeds/india_seed.csv", help="real seed file (V1 default)")
    ap.add_argument("--youtube", default=None, help="Arya's handle CSV (optional, instead of --seeds)")
    ap.add_argument("--apps", default=None, help="Arya's apps CSV (optional, instead of --seeds)")
    ap.add_argument("--out", default=str(db.DATA_DIR / "seed_verification.csv"))
    a = ap.parse_args()

    key = os.environ.get("YOUTUBE_API_KEY") or os.environ.get("YT_API_KEY")
    results = []
    try:
        ctx = db.read_conn()
        con = ctx.__enter__()
    except FileNotFoundError:
        ctx, con = None, None
        print("No read DB yet: live checks only, DB columns stay empty")

    yt_rows = app_rows = None
    if not a.youtube and not a.apps:
        yt_rows, app_rows = seed_rows(con, a.seeds)
        print(f"{a.seeds}: {len(yt_rows)} YouTube handles, {len(app_rows)} linked apps to check")
    with httpx.Client(headers=UA, timeout=20) as client:
        if yt_rows is not None:
            if not key:
                print("YOUTUBE_API_KEY not set: skipping YouTube")
            else:
                for row in yt_rows:
                    try:
                        results.append({"kind": "youtube", **check_youtube(client, con, row, key)})
                    except httpx.HTTPError as e:
                        results.append({"kind": "youtube", **row, "status": f"error: {e}"[:80]})
            for row in app_rows:
                try:
                    res = check_ios(client, con, row) if row["platform"] == "ios" else check_android(con, row)
                except httpx.HTTPError as e:
                    res = {**row, "status": f"error: {e}"[:80]}
                results.append({"kind": "app", **res})
        if a.youtube and os.path.exists(a.youtube):
            if not key:
                print("YT_API_KEY not set: skipping YouTube")
            else:
                for row in csv.DictReader(open(a.youtube, encoding="utf-8")):
                    results.append({"kind": "youtube", **check_youtube(client, con, row, key)})
        if a.apps and os.path.exists(a.apps):
            for row in csv.DictReader(open(a.apps, encoding="utf-8")):
                fn = check_ios if row["platform"].lower() == "ios" else None
                res = fn(client, con, row) if fn else check_android(con, row)
                results.append({"kind": "app", **res})
    if ctx:
        ctx.__exit__(None, None, None)

    fields = sorted({k for r in results for k in r}, key=lambda k: (k != "kind", k != "status", k))
    with open(a.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(results)
    counts: dict = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print(f"{len(results)} seeds checked -> {a.out}")
    for s, n in sorted(counts.items()):
        print(f"  {s}: {n}")


if __name__ == "__main__":
    main()
