"""Offline tests for the layers added after the first build: EasyList classifier, text + language, semantic memory,
context builder, query agent, Mesa simulation, AdCOM export. Run: python -m pytest -q"""
import json
import sys
from pathlib import Path

import duckdb
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from atlas import text  # noqa: E402
from atlas.easylist import AdResourceClassifier, page_hosts, parse_rules  # noqa: E402


def test_easylist_rules_and_classifier():
    rules = parse_rules("[Adblock Plus 2.0]\n! c\n||doubleclick.net^\n||adnxs.com^$third-party\n"
                        "||narrow.com^$domain=x.in\n@@||ok.com^\n##.ad\n||taboola.com/libtrc^\n")
    assert rules == {"doubleclick.net", "adnxs.com", "taboola.com"}
    html = ("<script src='https://securepubads.g.doubleclick.net/tag/js/gpt.js'></script>"
            "<img src='/logo.png'><iframe src='//ib.adnxs.com/x'></iframe>"
            "<script>var u = 'https://cdn.example-cdn.net/a.js';</script>")
    assert "ib.adnxs.com" in page_hosts(html, "https://www.site.in/")
    r = AdResourceClassifier(rules).classify(html, "https://www.site.in/")
    assert r["ad_hosts"] == ["ib.adnxs.com", "securepubads.g.doubleclick.net"]
    assert r["third_party_hosts"] == 3 and r["ad_share"] == round(2 / 3, 3)
    assert not AdResourceClassifier(set()).ready


def test_language_detection():
    assert text.detect_language("भारत की ताज़ा ख़बरें और ब्रेकिंग न्यूज़ हिंदी में पढ़ें")["lang"] == "hi"
    assert text.detect_language("தமிழ் செய்திகள் இன்று சமீபத்திய")["lang"] == "ta"
    assert text.detect_language("Latest business news, markets and stock prices today")["lang"] == "en"
    hl = text.detect_language("aaj ki taza khabar kya hai aur sabse badi news yeh hai")
    assert hl["lang"] == "hi" and hl["script"] == "Latn"
    assert text.detect_language("hi")["lang"] is None


def test_page_extract_has_title_and_description():
    page = text.extract("<html><head><title>NDTV – News</title><meta name='description' "
                        "content='Breaking news from India and the world.'></head><body><p>x</p></body></html>")
    assert page["title"] == "NDTV – News" and page["description"].startswith("Breaking news")
    assert text.extract("<title>Times &amp; News &#x7C; India</title>")["title"] == "Times & News | India"


@pytest.fixture(scope="module")
def demo_db(tmp_path_factory):
    from atlas import demo

    out_dir = tmp_path_factory.mktemp("demo")
    out = demo.build(weeks=2, out_dir=out_dir)
    con = duckdb.connect(str(out_dir / "atlas.duckdb"))
    yield con, out
    con.close()


def test_homepage_enrichment_and_easylist_in_demo(demo_db):
    con, _ = demo_db
    n = con.execute("SELECT count(*) FROM quality_signal WHERE signal_name = 'ad_resource_hosts'").fetchone()[0]
    assert n > 50
    assert con.execute("SELECT count(*) FROM observation WHERE field = 'page_title'").fetchone()[0] > 50
    assert con.execute("SELECT count(*) FROM observation WHERE field = 'content_language'").fetchone()[0] > 50


def test_memory_indexed_and_searchable(demo_db):
    from atlas import memory

    con, out = demo_db
    week = out["weeks"][-1]["week"]
    n, props = con.execute("SELECT count(*), count(DISTINCT mpid) FROM memory_chunk WHERE snapshot_week = ?",
                           [week]).fetchone()
    assert props > 400 and n >= props
    mpid, name = con.execute("SELECT mpid, display_name FROM media_property WHERE display_name = 'Moneycontrol'"
                             ).fetchone()
    hits = memory.search(con, "Moneycontrol finance", k=5)
    assert hits and hits[0]["mpid"] == mpid
    assert all(h["snapshot_id"].startswith("snap_") for h in hits)
    # idempotent: re-indexing the week does not duplicate chunks
    memory.index_week(con, week)
    assert con.execute("SELECT count(*) FROM memory_chunk WHERE snapshot_week = ?", [week]).fetchone()[0] == n


def test_context_facts_cite_snapshot(demo_db):
    from atlas import context

    con, out = demo_db
    mpid = con.execute("SELECT mpid FROM media_property WHERE display_name = 'NDTV'").fetchone()[0]
    f = context.facts(con, mpid)
    assert f["snapshot_id"].endswith(mpid) and f["week"] == out["weeks"][-1]["week"]
    assert set(f["scores"]) == set(context.SCORES)
    t = context.to_text(f)
    assert "NDTV" in t and f["snapshot_id"] in t


def test_agent_extractive_answer_cites_only_retrieved(demo_db, monkeypatch):
    from atlas import agent

    monkeypatch.delenv("ATLAS_LLM_BASE_URL", raising=False)
    con, _ = demo_db
    r = agent.answer(con, "what do we know about Moneycontrol")
    assert r["method"].startswith("rag-extractive")
    assert r["citations"] and set(r["citations"]) <= set(r["retrieved"])
    assert "Moneycontrol" in r["answer"]


def test_agent_rejects_invented_citations(demo_db, monkeypatch):
    from atlas import agent

    con, _ = demo_db
    monkeypatch.setenv("ATLAS_LLM_BASE_URL", "http://llm.invalid/v1")
    monkeypatch.setenv("ATLAS_LLM_MODEL", "fake")
    monkeypatch.setattr(agent, "call_llm", lambda cfg, q, ctx: "NDTV is great [snap_2099w01_mp_fake].")
    r = agent.answer(con, "tell me about NDTV")
    assert "invented citations" in r["method"]
    good = agent.retrieve(con, "tell me about NDTV")[0]["snapshot_id"]
    monkeypatch.setattr(agent, "call_llm", lambda cfg, q, ctx: f"NDTV has strong reach [{good}].")
    r = agent.answer(con, "tell me about NDTV")
    assert r["method"] == "rag+llm:fake" and r["citations"] == [good]


def test_mesa_simulation_prefers_better_plan(demo_db):
    from atlas import simulate

    con, _ = demo_db
    rows = con.execute("""SELECT mpid, CAST(scores_json AS VARCHAR) FROM snapshot
                          WHERE snapshot_week = (SELECT max(snapshot_week) FROM snapshot)
                            AND mpid IN (SELECT mpid FROM media_property WHERE channel = 'open_web')""").fetchall()
    need = ("reach", "attention", "intent", "quality")
    rows = [r for r in rows if all(json.loads(r[1]).get(k) is not None for k in need)]   # V1: no-data skipped
    assert len(rows) >= 6
    def fit(sc):
        s = json.loads(sc)
        return s["reach"] + s["attention"] + s["intent"] + s["quality"]
    rows.sort(key=lambda r: fit(r[1]))
    worst, best = [r[0] for r in rows[:3]], [r[0] for r in rows[-3:]]
    rb = simulate.run(con, [{"mpid": m, "budget_inr": 300000, "cpm_inr": 80} for m in best], days=10, people=3000,
                      conversion_rate=0.002)
    rw = simulate.run(con, [{"mpid": m, "budget_inr": 300000, "cpm_inr": 80} for m in worst], days=10, people=3000,
                      conversion_rate=0.002)
    assert "error" in simulate.run(con, [{"mpid": best[0], "budget_inr": 1000, "cpm_inr": 80}])   # no rate given
    assert rb["totals"]["impressions"] > 0 and rb["totals"]["spent_inr"] <= rb["totals"]["budget_inr"]
    assert rb["totals"]["unique_reach"] > rw["totals"]["unique_reach"]
    assert set(rb["citations"]) and rb["assumptions"]["conversion_rate_given"] == 0.002
    # deterministic with the same seed
    again = simulate.run(con, [{"mpid": m, "budget_inr": 300000, "cpm_inr": 80} for m in best], days=10, people=3000,
                         conversion_rate=0.002)
    assert again["totals"] == rb["totals"]


def test_adcom_export(demo_db):
    from atlas import adcom

    con, _ = demo_db
    mpid = con.execute("SELECT mpid FROM media_property WHERE display_name = 'Moneycontrol'").fetchone()[0]
    o = adcom.property_object(con, mpid)
    obj = o.get("site") or o.get("app")
    assert obj["id"] == mpid and obj["ext"]["atlas"]["snapshot_id"].endswith(mpid)
    assert "cat" not in obj            # no invented IAB codes
    ssp = con.execute("""SELECT p.mpid FROM media_property p JOIN identifier i USING (mpid)
                         WHERE i.key_type = 'ad_system' LIMIT 1""").fetchone()
    if ssp:
        assert "publisher" in adcom.property_object(con, ssp[0])


def test_api_endpoints(demo_db, monkeypatch, tmp_path):
    fastapi = pytest.importorskip("fastapi")
    from fastapi.testclient import TestClient

    con, out = demo_db
    path = con.execute("SELECT file FROM pragma_database_list WHERE name = current_database()").fetchone()[0]
    monkeypatch.setenv("ATLAS_DB", path)
    con.execute("CHECKPOINT")
    import api.server as srv

    c = TestClient(srv.app)
    mpid = con.execute("SELECT mpid FROM media_property WHERE display_name = 'NDTV'").fetchone()[0]
    con.close()   # the API opens the file read-only
    try:
        assert c.get(f"/api/property/{mpid}/context").json()["mpid"] == mpid
        ad = c.get(f"/api/property/{mpid}/adcom").json()
        assert ("site" in ad or "app" in ad) and c.get("/api/property/nope/adcom").status_code == 404
        assert c.get("/api/memory/search", params={"q": "NDTV news"}).json()["hits"]
        r = c.get("/api/ask", params={"q": "which hindi publishers use prebid header bidding"}).json()
        assert r["method"].startswith("rag") and r["citations"]
        s = c.post("/api/simulate", json={"plan": [{"mpid": mpid, "budget_inr": 100000, "cpm_inr": 80}],
                                          "conversion_rate": 0.002, "days": 5}).json()
        assert s["totals"]["impressions"] > 0
        assert c.post("/api/simulate", json={"plan": []}).status_code == 400
    finally:
        pass   # fixture teardown closes nothing further: this test runs last in the module
