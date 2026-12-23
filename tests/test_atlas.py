"""Offline tests (no internet). Run: python -m pytest -q"""
import json
import sys
from pathlib import Path

import duckdb
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from atlas.connectors.supply import looks_like_html, parse_ads_txt  # noqa: E402
from atlas.connectors.web import detect_tech, find_feeds, parent_domain, rank_band  # noqa: E402
from atlas.storage import norm_domain  # noqa: E402


def test_ads_txt_parser():
    txt = """# comment
OWNERDOMAIN=example.in
google.com, pub-123, DIRECT, f08c47fec0942fa0
pubmatic.com, 156, RESELLER # inline comment
broken line
appnexus.com, 99, PARTNER
"""
    p = parse_ads_txt(txt)
    assert p["valid"] == 2 and p["invalid"] == 2
    assert p["variables"]["OWNERDOMAIN"] == ["example.in"]
    assert p["records"][0]["cert_authority_id"] == "f08c47fec0942fa0"
    assert p["hygiene"] == 0.5


def test_html_is_not_ads_txt():
    assert looks_like_html("<!DOCTYPE html><html>")
    assert not looks_like_html("google.com, pub-1, DIRECT")


def test_domains_and_ranks():
    assert norm_domain("https://www.NDTV.com/path?x=1") == "ndtv.com"
    assert parent_domain("timesofindia.indiatimes.com") == "indiatimes.com"
    assert parent_domain("onlinesbi.sbi") == "onlinesbi.sbi"
    assert parent_domain("foo.bar.co.in") == "bar.co.in"
    assert rank_band(500) == "top_1k" and rank_band(250_000) == "top_1m"


def test_tech_and_feeds():
    html = ("<script src='https://securepubads.g.doubleclick.net/tag/js/gpt.js'></script><script>pbjs.que=[]</script>"
            "<link rel='alternate' type='application/rss+xml' href='/rss'>")
    names = {n for n, _ in detect_tech(html)}
    assert {"google_gpt", "prebid.js"} <= names
    assert find_feeds(html, "https://x.in") == ["https://x.in/rss"]


def _resolve_with(hints, props):
    from atlas.load import resolve

    con = duckdb.connect()
    con.execute((ROOT / "db/schema_v1.sql").read_text(encoding="utf-8"))
    con.execute((ROOT / "db/schema_v1_patch.sql").read_text(encoding="utf-8"))
    for h in hints:
        con.execute("INSERT INTO identity_hint VALUES (?,?,?,?,?,?, 'test', now())", list(h))
    for p in props:
        con.execute("INSERT INTO property_hint VALUES (?,?,?,?,?,NULL,NULL,NULL,NULL,'test',now())", list(p))
    return resolve(con)


def test_mpid_joins_web_app_youtube_but_not_two_seeds():
    hints = [("seed", "s1", "domain", "ndtv.com", "seed_curated", 1.0),
             ("ios_bundle_id", "com.ndtv", "domain", "ndtv.com", "dev_website", 1.0),
             ("seed", "s1", "yt_channel_id", "UC1", "seed_handle_lookup", 1.0),
             ("seed", "s2", "domain", "other.in", "seed_curated", 1.0),
             ("ios_bundle_id", "com.other", "domain", "other.in", "dev_website", 1.0),
             ("seed", "s2", "ios_bundle_id", "com.ndtv", "seed_store_search", 1.0)]   # would merge two seeds
    props = [("seed", "s1", "NDTV", "website", "open_web"), ("seed", "s2", "Other", "website", "open_web")]
    r = _resolve_with(hints, props)
    km = r["key_mpid"]
    assert km[("seed", "s1")] == km[("domain", "ndtv.com")] == km[("ios_bundle_id", "com.ndtv")] == km[("yt_channel_id", "UC1")]
    assert km[("seed", "s2")] != km[("seed", "s1")]
    assert r["decisions"][(("seed", "s2"), ("ios_bundle_id", "com.ndtv"), "seed_store_search")][0] == "pending_review"


def test_fuzzy_and_shared_developer_domains_go_to_review():
    hints = [("seed", "a", "ios_bundle_id", "b1", "seed_store_search", 0.7)] + \
            [("ios_bundle_id", f"g{i}", "domain", "studio.com", "dev_website", 1.0) for i in range(4)]
    props = [("seed", "a", "A", "app", "apps_games")] + [("ios_bundle_id", f"g{i}", f"G{i}", "app", "apps_games")
                                                         for i in range(4)]
    r = _resolve_with(hints, props)
    assert r["key_mpid"].get(("ios_bundle_id", "b1")) is None or r["key_mpid"][("ios_bundle_id", "b1")] != r["key_mpid"][("seed", "a")]
    assert len({r["key_mpid"][("ios_bundle_id", f"g{i}")] for i in range(4)}) == 4       # not merged into one


@pytest.mark.slow
def test_end_to_end_demo(tmp_path):
    from atlas import demo

    out = demo.build(weeks=2, out_dir=tmp_path / "demo")
    assert out["weeks"][0]["properties"] > 400
    con = duckdb.connect(str(tmp_path / "demo" / "atlas.duckdb"), read_only=True)
    n, scored = con.execute("SELECT count(*), count(scores_json) FROM snapshot WHERE snapshot_week = ?",
                            [out["weeks"][-1]["week"]]).fetchone()
    assert n == scored > 400
    sys.path.insert(0, str(ROOT / "scoring"))
    from atlas_scoring import contract

    for (s,) in con.execute("SELECT CAST(scores_json AS VARCHAR) FROM snapshot LIMIT 50").fetchall():
        contract.validate(json.loads(s))
    # every typed fact has an identity key path back to its raw source
    assert con.execute("SELECT count(*) FROM observation WHERE content_hash IS NULL").fetchone()[0] == 0
    # cross-platform seed joined website + app + YouTube under one MPID
    kinds = {r[0] for r in con.execute("""SELECT i.key_type FROM identifier i JOIN identifier s ON s.mpid = i.mpid
                                          WHERE s.key_type = 'seed' AND s.key_value = 's0001'""").fetchall()}
    assert {"domain", "ios_bundle_id", "yt_channel_id"} <= kinds


def test_blocked_host_does_not_stop_other_hosts():
    from atlas.demo import FakeResponse
    from atlas.http import HttpClient

    class S:
        headers = {}

        def request(self, method, url, **kw):
            return FakeResponse(403 if "bad.in" in url else 200, b"ok", url)

    c = HttpClient("t", per_minute=10_000, session=S())
    for _ in range(4):
        c.get("https://bad.in/ads.txt")
    assert "bad.in" in c.blocked_hosts and c.get("https://bad.in/x") is None
    assert c.get("https://good.in/ads.txt").status_code == 200


def test_state_written_in_cp1252_still_reads(tmp_path):
    from atlas.storage import read_json

    p = tmp_path / "s.json"
    p.write_bytes('{"a": "Real Cricket\u2122 24"}'.encode("cp1252"))
    assert read_json(p)["a"].startswith("Real Cricket")
