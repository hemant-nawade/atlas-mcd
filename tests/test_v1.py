"""V1 tests: Arya's write/read split + platform column, no hard-coded data (no-data instead of 50),
API login, review screen, fuzzy suggestions, conditional downloads. Offline. Run: python -m pytest -q"""
import base64
import json
import os
import sys
from pathlib import Path

import duckdb
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scoring"))


@pytest.fixture(scope="module")
def v1db(tmp_path_factory):
    from atlas import demo

    out_dir = tmp_path_factory.mktemp("v1demo")
    out = demo.build(weeks=2, out_dir=out_dir)
    return out_dir, out


def test_publish_makes_read_copy(v1db, monkeypatch):
    from atlas import db

    out_dir, out = v1db
    assert Path(out["published"]).exists() and (out_dir / "atlas_read.current").exists()
    monkeypatch.setenv("ATLAS_DB", str(out_dir / "atlas.duckdb"))
    assert db.read_path() == Path(out["published"])
    con = duckdb.connect(str(db.read_path()), read_only=True)
    try:
        assert db.integrity(con) == {}                       # no broken links (v1.1 has no FOREIGN KEYs)
        fks = con.execute("SELECT count(*) FROM duckdb_constraints() WHERE constraint_type = 'FOREIGN KEY'").fetchone()[0]
        assert fks == 0
    finally:
        con.close()


def test_platform_column_filled(v1db):
    out_dir, _ = v1db
    con = duckdb.connect(str(out_dir / "atlas.duckdb"), read_only=True)
    try:
        plat = dict(con.execute("SELECT key_type, any_value(platform) FROM identifier GROUP BY 1").fetchall())
        assert plat["domain"] == "web" and plat["ios_bundle_id"] == "ios" and plat["app_store_id"] == "ios"
        assert "bundle_id" not in plat
        assert con.execute("SELECT count(*) FROM attention_metric WHERE platform IS NULL").fetchone()[0] == 0
        assert {"web", "ios"} <= {r[0] for r in con.execute("SELECT DISTINCT platform FROM attention_metric").fetchall()}
        assert con.execute("SELECT count(*) FROM property_metrics_by_platform").fetchone()[0] > 0
    finally:
        con.close()


def test_no_hard_coded_defaults():
    from atlas_scoring import config as C

    for name in ("DEFAULTS", "RANK_VISIT_SCALE", "PEOPLE_PER_PUBLISHER", "INSTALL_TO_DAU", "VISITS_PER_PERSON",
                 "NEUTRAL_SCORE", "VIEWABLE_DEFAULT", "CATEGORY_INTENT_DEFAULT"):
        assert not hasattr(C, name), name
    assert "* 50" not in (ROOT / "atlas" / "connectors" / "apps.py").read_text(encoding="utf-8")
    from atlas import simulate

    assert not hasattr(simulate, "CPM_PRIOR_INR") and not hasattr(simulate, "BASE_CR")


def test_missing_inputs_give_no_data_not_50():
    from atlas_scoring import channels, contract, grading
    from atlas_scoring.features import Features

    empty = Features("mp_x", "open_web", "website", "X")
    ranked = [Features(f"mp_{i}", "open_web", "website", str(i)) for i in range(5)]
    for i, f in enumerate(ranked):
        f.set("tranco_rank", 100 * (i + 1))
    raws = {f.mpid: channels.open_web(f) for f in ranked + [empty]}
    g = grading.grade(raws, {m: "open_web" for m in raws})
    assert all(v is None for v in g["mp_x"].scores.values()) and g["mp_x"].confidence == 0
    assert g["mp_0"].scores["reach"] > g["mp_4"].scores["reach"]          # rank 100 beats rank 500
    assert g["mp_0"].scores["monetization"] is None                        # no ads.txt seen -> no data
    contract.validate({**g["mp_x"].scores, "confidence": 0.0, "model_version": "web_v1.0"})


def _client(v1db, monkeypatch):
    from fastapi.testclient import TestClient

    out_dir, _ = v1db
    monkeypatch.setenv("ATLAS_DB", str(out_dir / "atlas.duckdb"))
    from api import server
    return TestClient(server.app), server


def test_rankings_hide_no_data_rows(v1db, monkeypatch):
    c, _ = _client(v1db, monkeypatch)
    r = c.get("/api/properties", params={"limit": 5000}).json()
    assert r["rows"] and all(x["index"] is not None and x["confidence"] > 0 for x in r["rows"])
    every = c.get("/api/properties", params={"limit": 5000, "include_nodata": True}).json()
    assert every["total"] == r["total"] + r["hidden_no_data"]
    h = c.get("/api/health").json()["summary"]
    assert h["latest_week"] and 0 <= h["share_with_data"]["reach"] <= 1


def test_login_required_when_configured(v1db, monkeypatch):
    c, _ = _client(v1db, monkeypatch)
    monkeypatch.setenv("ATLAS_LOGIN_USER", "team")
    monkeypatch.setenv("ATLAS_LOGIN_PASSWORD", "s3cret")
    monkeypatch.setenv("ATLAS_API_KEY", "k-123")
    assert c.get("/api/meta").status_code == 401
    assert c.get("/review").status_code == 401
    assert c.get("/api/health/live").status_code == 200
    ok = "Basic " + base64.b64encode(b"team:s3cret").decode()
    assert c.get("/api/meta", headers={"Authorization": ok}).status_code == 200
    assert c.get("/api/meta", headers={"X-API-Key": "k-123"}).status_code == 200
    bad = "Basic " + base64.b64encode(b"team:wrong").decode()
    assert c.get("/api/meta", headers={"Authorization": bad}).status_code == 401


def test_fuzzy_suggestion_and_review_merge(tmp_path, monkeypatch):
    pytest.importorskip("rapidfuzz")
    from atlas import db, load, settings

    monkeypatch.setattr(settings, "DB_PATH", tmp_path / "atlas_write.duckdb")
    monkeypatch.setenv("ATLAS_DB", str(tmp_path / "atlas_write.duckdb"))
    con = db.connect(tmp_path / "atlas_write.duckdb")
    db.init(con)
    for i, (mp, name, kt, kv) in enumerate([("mp_a", "Zee News", "domain", "zeenews.india.com"),
                                             ("mp_b", "Zee News Ltd", "ios_bundle_id", "com.zee.news")]):
        con.execute("INSERT INTO media_property (mpid, display_name, property_type, channel, first_seen_at) "
                    "VALUES (?,?,?,?, now() - INTERVAL (?) DAY)", [mp, name, "website", "open_web", 10 - i])
        con.execute("INSERT INTO identifier (identifier_id, mpid, key_type, key_value, platform, first_seen_at) "
                    "VALUES (?,?,?,?,?, now())",
                    [f"id_{mp}", mp, kt, kv, "web" if kt == "domain" else "ios"])
    assert load.suggest_new(con, ["mp_b"]) == 1
    edge = con.execute("SELECT edge_id, decision FROM identity_edge WHERE match_key = 'fuzzy_org'").fetchone()
    assert edge[1] == "pending_review"
    assert con.execute("SELECT count(*) FROM media_property WHERE status = 'merged'").fetchone()[0] == 0
    con.close()

    from fastapi.testclient import TestClient
    from api import server

    c = TestClient(server.app)
    assert [e["edge_id"] for e in c.get("/api/identity/pending").json()] == [edge[0]]
    r = c.post(f"/api/identity/{edge[0]}/accept", json={"reviewer": "arya"}).json()
    assert r["merged"] == {"keep": "mp_a", "dropped": "mp_b"}
    con = duckdb.connect(str(tmp_path / "atlas_write.duckdb"), read_only=True)
    assert con.execute("SELECT mpid FROM identifier WHERE identifier_id = 'id_mp_b'").fetchone()[0] == "mp_a"
    con.close()


def test_conditional_download(monkeypatch, tmp_path):
    from atlas import http, settings

    monkeypatch.setattr(settings, "STATE", tmp_path)
    seen = []

    class R:
        def __init__(self, code, headers):
            self.status_code, self.headers, self.content = code, headers, b"x"

    class S:
        headers = {}

        def request(self, method, url, **kw):
            seen.append(dict(kw.get("headers") or {}))
            return R(304, {}) if "If-None-Match" in (kw.get("headers") or {}) else R(200, {"ETag": '"v1"'})

    c = http.HttpClient("t", per_minute=100000, session=S()) if "session" in http.HttpClient.__init__.__code__.co_varnames \
        else http.HttpClient("t", per_minute=100000)
    c.session = S()
    r = c.get_if_changed("https://example.org/big.json")
    assert r.status_code == 200
    c.commit_validators("https://example.org/big.json", r)
    r2 = c.get_if_changed("https://example.org/big.json")
    assert r2.status_code == 304 and seen[-1]["If-None-Match"] == '"v1"' and c.stats["not_modified"] == 1


def test_apple_podcasts_no_key(v1db):
    """V1: podcasts come from Apple's public API (no key). Chart rank + episode count are real metrics."""
    from atlas import registry

    assert next(r for r in registry.SOURCES if r["source_id"] == "apple_podcasts")["needs"] == []
    out_dir, _ = v1db
    con = duckdb.connect(str(out_dir / "atlas.duckdb"), read_only=True)
    try:
        names = {r[0] for r in con.execute("SELECT DISTINCT metric_name FROM attention_metric WHERE source_id = 'apple_podcasts'").fetchall()}
        assert {"episode_count", "podcast_chart_rank"} <= names
        assert con.execute("SELECT count(*) FROM media_property WHERE property_type = 'podcast'").fetchone()[0] >= 12
    finally:
        con.close()
