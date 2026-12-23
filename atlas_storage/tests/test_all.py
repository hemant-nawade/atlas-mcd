"""End-to-end check of tasks 1-5 on a throwaway DB.  Run: python -m pytest atlas_storage/tests -q"""
import importlib
import json
import multiprocessing as mp
import os
import time
from pathlib import Path

import duckdb
import httpx
import pytest

HERE = Path(__file__).resolve().parents[1]


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("ATLAS_DATA_DIR", str(tmp_path))
    import atlas_storage.db as db
    importlib.reload(db)
    import atlas_storage.review_app as ra
    importlib.reload(ra)
    db.init_write_db()
    with db.write_conn() as con:
        seed(con)
    db.publish()
    return db, ra


def seed(con):
    con.execute("""
    INSERT INTO source_registry VALUES
      ('tranco','Tranco','open_web','O','CC BY 4.0',true,'daily','P0','use','hemant',NULL,NULL,now()),
      ('apple','Apple Search API','apps','F','ToS',true,'weekly','P1','use','sneha',NULL,NULL,now());
    INSERT INTO organization VALUES
      ('org_1','ExampleNews Media Pvt Ltd','examplenews','IN','examplenews.in',NULL,now()),
      ('org_2','Example News Network','example news network','IN',NULL,NULL,now());
    INSERT INTO media_property VALUES
      ('mp_001','org_1','examplenews.in','website','open_web','IN','hi','active',NULL,'2026-12-01',NULL,now()),
      ('mp_002','org_2','ExampleNews (YouTube)','yt_channel','social','IN','hi','active',NULL,'2026-12-10',NULL,now());
    INSERT INTO identifier (identifier_id,mpid,key_type,key_value,platform,source_id,first_seen_at) VALUES
      ('id_web','mp_001','domain','examplenews.in','web','tranco','2026-12-01'),
      ('id_ios','mp_001','ios_bundle_id','com.examplenews.ios','ios','apple','2026-12-01'),
      ('id_and','mp_001','android_package','com.examplenews.android','android','apple','2026-12-01'),
      ('id_yt','mp_002','handle','@examplenews','other','tranco','2026-12-10');
    """)
    from atlas_storage.platform_metrics import add_metric
    add_metric(con, "mp_001", "domain", "tranco_rank", 8421, "rank", True, "tranco")
    add_metric(con, "mp_001", "ios_bundle_id", "user_rating_count", 15200, "count", True, "apple")
    add_metric(con, "mp_001", "android_package", "installs_band", 1_000_000, "count", False, "apple")
    add_metric(con, "mp_002", "handle", "yt_subscribers", 1_200_000, "count", True, "tranco")


def _hold_lock(path, secs):
    con = duckdb.connect(path)
    con.execute("CREATE TABLE IF NOT EXISTS _lock(x INT)")
    time.sleep(secs)
    con.close()


# ---- Task 1 -------------------------------------------------------------
def test_dashboard_reads_while_run_writes(env):
    db, _ = env
    p = mp.get_context("spawn").Process(target=_hold_lock, args=(str(db.WRITE_DB), 4))
    p.start(); time.sleep(1.5)                         # "nightly run" holds the lock
    with db.read_conn() as con:                        # dashboard still works
        assert con.execute("SELECT count(*) FROM media_property").fetchone()[0] == 2
    with pytest.raises(db.WriteBusy):
        with db.write_conn(retries=1, wait_s=0):
            pass
    p.join()
    db.publish(); db.publish(); db.publish()
    assert len(list(db.DATA_DIR.glob("atlas_read_*.duckdb"))) <= db.KEEP_COPIES


# ---- Task 2 -------------------------------------------------------------
def test_platform_metrics_inside_one_mpid(env):
    db, _ = env
    from atlas_storage.platform_metrics import metrics_by_platform
    with db.read_conn() as con:
        m = metrics_by_platform(con, "mp_001")
    assert set(m) == {"web", "ios", "android"}
    assert m["web"]["tranco_rank"] == (8421, "rank")


def test_migration_v1_to_v1_1(tmp_path):
    con = duckdb.connect(str(tmp_path / "old.duckdb"))
    con.execute((HERE / "schema_v1.sql").read_text())
    con.execute((HERE / "migrations" / "002_platform.sql").read_text())
    con.execute((HERE / "migrations" / "002_platform.sql").read_text())   # re-run safe
    cols = [r[0] for r in con.execute("DESCRIBE attention_metric").fetchall()]
    assert "platform" in cols


# ---- Task 3 + 4 ---------------------------------------------------------
def test_fuzzy_suggests_only_then_review_merges(env):
    db, ra = env
    from atlas_storage.fuzzy import suggest_for
    with db.write_conn() as con:
        out = suggest_for(con, "id_yt", "ExampleNews Media")
        assert out and out[0]["to_mpid"] == "mp_001"
        # suggestion only: nothing merged
        assert con.execute("SELECT mpid FROM identifier WHERE identifier_id='id_yt'").fetchone()[0] == "mp_002"
        assert con.execute("SELECT decision FROM identity_edge").fetchone()[0] == "pending_review"
        again = suggest_for(con, "id_yt", "ExampleNews Media")
        assert again == []                                  # no duplicate suggestion

    from fastapi.testclient import TestClient
    c = TestClient(ra.app)
    assert c.get("/review").status_code == 200
    pending = c.get("/api/identity/pending").json()
    assert len(pending) == 1
    edge = pending[0]["edge_id"]
    r = c.post(f"/api/identity/{edge}/accept", json={"reviewer": "arya"})
    assert r.status_code == 200, r.text
    assert r.json()["merged"] == {"keep": "mp_001", "dropped": "mp_002"}
    assert c.post(f"/api/identity/{edge}/reject", json={"reviewer": "arya"}).status_code == 409

    with db.write_conn() as con:
        assert con.execute("SELECT mpid FROM identifier WHERE identifier_id='id_yt'").fetchone()[0] == "mp_001"
        assert con.execute("SELECT status, merged_into FROM media_property WHERE mpid='mp_002'").fetchone() == ("merged", "mp_001")
        plats = {r[0] for r in con.execute("SELECT DISTINCT platform FROM attention_metric WHERE mpid='mp_001'").fetchall()}
        assert plats == {"web", "ios", "android", "other"}


def test_reject_keeps_properties_apart(env):
    db, ra = env
    from atlas_storage.fuzzy import suggest_for
    with db.write_conn() as con:
        suggest_for(con, "id_yt", "ExampleNews Media")
    from fastapi.testclient import TestClient
    c = TestClient(ra.app)
    edge = c.get("/api/identity/pending").json()[0]["edge_id"]
    assert c.post(f"/api/identity/{edge}/reject", json={"reviewer": "arya"}).json()["merged"] is None
    assert c.get("/api/identity/pending").json() == []


# ---- Task 5 -------------------------------------------------------------
def test_verify_seeds(env):
    db, _ = env
    from atlas_storage import verify_seeds as vs

    def handler(req):
        if "youtube" in req.url.path:
            return httpx.Response(200, json={"items": [{"id": "UCx", "snippet": {"title": "ExampleNews"},
                                                        "statistics": {"subscriberCount": "1200000"}}]})
        return httpx.Response(200, json={"results": [{"trackName": "ExampleNews", "trackId": 1,
                                                      "sellerName": "ExampleNews Media Pvt Ltd",
                                                      "sellerUrl": "https://www.examplenews.in"}]})
    vs.time.sleep = lambda s: None
    client = httpx.Client(transport=httpx.MockTransport(handler))
    with db.read_conn() as con:
        yt = vs.check_youtube(client, con, {"handle": "examplenews", "expected_name": "ExampleNews",
                                            "expected_mpid": "mp_002"}, "KEY")
        ios = vs.check_ios(client, con, {"platform": "ios", "app_id": "com.examplenews.ios",
                                         "expected_name": "ExampleNews Media",
                                         "expected_domain": "examplenews.in", "expected_mpid": "mp_001"})
        andr = vs.check_android(con, {"platform": "android", "app_id": "com.examplenews.android"})
        wrong = vs.check_ios(client, con, {"platform": "ios", "app_id": "com.examplenews.ios",
                                           "expected_name": "ExampleNews", "expected_domain": "other.in",
                                           "expected_mpid": "mp_001"})
    assert yt["status"] == "ok"
    assert ios["status"] == "ok"
    assert andr["status"] == "manual_check" and "play.google.com" in andr["play_url"]
    assert wrong["status"] == "domain_mismatch"


def test_integrity_check(env):
    db, _ = env
    with db.write_conn() as con:
        assert db.integrity_check(con) == {}
        con.execute("INSERT INTO identifier (identifier_id,mpid,key_type,key_value,first_seen_at) VALUES ('x','mp_missing','domain','x.in',now())")
        assert db.integrity_check(con) == {"identifier.mpid -> media_property": 1}
