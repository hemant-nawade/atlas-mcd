# Atlas status (21 Dec 2026)

**Done, end to end, all 9 layers:** sources → collection → storage + MPID → 10 channel models + grading → weekly
snapshots + movement events → semantic memory → context builder + RAG agent → recommender + Mesa simulation →
API → frontend. Box-by-box map: `docs/ARCHITECTURE.md`. 20 offline tests pass (`python -m pytest -q`).

**First real run (21 Dec, team laptop, Python 3.14, `collect --limit 5`):** every no-key connector ran live:
Tranco (1M list + 300 `.in` discovered), Apple Search, ads.txt (7,544 seller lines from 5 sites), app-ads.txt,
sellers.json (780 sellers, ~9 min: Google's file is very large), EasyList (56,054 host rules), homepage
(tech, Trafilatura text, language, ad-resource share; 2 of 5 sites answered 403), Common Crawl, Wikimedia, GDELT,
F-Droid. Load + snapshot: 655 properties scored for 2026-W52, 655 memory chunks. CrUX, YouTube, Twitch and
Podcast Index were skipped: their free keys are not in `.env` yet.

Added on 21 Dec (layers the first build did not have yet):

| Layer | Added | Where |
|---|---|---|
| 2 | EasyList + EasyList India ad-resource classifier | `atlas/easylist.py`, `EasyListConnector` |
| 2 | Trafilatura page text, title, description; language id (10 Indian scripts + Hinglish, GlotLID optional) | `atlas/text.py` |
| 3 | OpenRTB 2.x / AdCOM 1.0 export | `atlas/adcom.py`, `/api/property/{mpid}/adcom` |
| 6 | Semantic memory: vectors in DuckDB, built by every snapshot | `atlas/memory.py`, `/api/memory/search` |
| 7 | Context builder; RAG agent with citation check (any OpenAI-compatible LLM) | `atlas/context.py`, `atlas/agent.py`, `/api/ask` |
| 8 | Mesa plan simulation (placeholder priors, labelled) | `atlas/simulate.py`, `/api/simulate`, UI panel |
| fix | GDELT: 10 s spacing, back-off on 429 and on "Please limit requests" with HTTP 200, empty result = 0 | `connectors/attention.py` |

## Coverage by channel

| # | Channel | Seeds | Discovery | Real sources today | Reach signal |
|---|---|---|---|---|---|
| 1 | Open Web | 50 (8 cross-platform) | +300 `.in` from Tranco | Tranco, Common Crawl, CrUX, ads.txt, homepage tech, audit, Wikimedia, GDELT | Tranco rank (modeled visits) |
| 2 | Native & Newsletters | 44 | RSS from homepages | RSS, ads.txt, homepage widgets, Tranco | Tranco rank |
| 3 | Programmatic | 40 ad systems | top 30 from ads.txt | sellers.json, ads.txt cross-references | connected publishers |
| 4 | Search & AI Answers | 25 | – | Tranco, Wikimedia, GDELT | Tranco rank |
| 5 | Social | 48 YouTube | – | YouTube Data API | subscribers, views |
| 6 | Communities & Creators | 20 podcasts | Twitch Hindi top 30, Podcast Index Hindi trending | Twitch, Podcast Index | viewers / episodes |
| 7 | Apps & Games | 50 | – | Apple Search, app-ads.txt, F-Droid | ratings → installs (modeled) |
| 8 | Video & CTV | 28 | – | Apple Search, ads.txt, app-ads.txt, Tranco | none free yet (neutral) |
| 9 | Commerce & Fintech | 50 (2 cross-platform) | – | Apple Search, ads.txt, Tranco, GDELT | ratings / Tranco |
| 10 | DOOH & Offline | – | 63 OSM venues in 7 cities (prototype) | OpenStreetMap | none free (neutral) |

## Rules from the docs, and where they are enforced

| Rule | Where |
|---|---|
| User-Agent with contact on every request | `atlas/http.py`, `ATLAS_CONTACT_EMAIL` |
| Rate limit under the platform limit, retry on 429/5xx, stop on repeated 403 | `atlas/http.py`, `per_min` in registry |
| Keys only in `.env`, never in code | `atlas/settings.py`, `.gitignore` |
| Raw saved unchanged (bronze) → normalized (silver) | `atlas/storage.py` |
| Only changes saved (hash) + events | `State.check`, `event:*` observations, movement events |
| Never re-download the web; seed domains only | Common Crawl CDX per seed domain, Tranco one file |
| robots.txt on web pages | `HttpClient.allowed_by_robots` (homepage, audit) |
| Unit + measured/modeled on every metric | silver columns `unit`, `is_measured`; frontend shows both |
| Identity key on every row | silver `key_type`, `key_value` |
| Licence + commercial flag on every fact | `observation.licence`, `commercial_ok`; Radar marked non-commercial |
| Only exact keys merge; fuzzy to review | `atlas/load.py → resolve` |
| Blocked / paid / legal-review sources never run | registry status; Google Play, Reddit, X, TikTok not built |
| Every answer cites a snapshot | API `snapshot_id`, `citations` |

## Next: V1 (by Sun 27 Dec) and V2 (Jan end)

V1: Google Ads Transparency + HTTP Archive (BigQuery), Meta Ad Library (EU), AppGoblin/Exodus SDKs, Criteo etc. in
bronze, OmniParser/Qwen3-VL on audit screenshots, Common Crawl snapshot reader, fuzzy matching models, Mem0/Memora.
V2: Qwen context agent replacing `/api/ask`, trained recommender + priors replacing `/api/recommend`, Chronos-2
forecasts, first-party data (GA4 / PostHog / Matomo) with client agreements, cross-channel calibration review.

## Known limits

- Seed YouTube handles and app names were written from public knowledge and are unverified (`verified` column empty).
- iOS only for apps (Google Play needs legal review), so Android-only apps may be missing or matched to the iOS twin.
- GDELT counts are string matches: generic names (e.g. "Moj", "Josh") over-count.
- Overpass (OSM) is prototype-only by the API Guide.
- Reach for Video & CTV and DOOH has no free source yet, so their reach score sits at 50 with confidence 0.
- Default embeddings are char n-gram hashing vectors (no model download): good at names and categories, weak at
  meaning. Set `ATLAS_EMBED_MODEL=Qwen/Qwen3-Embedding-0.6B` on a machine with ~2 GB free RAM.
- Without `ATLAS_LLM_*` the agent answers by listing the retrieved facts (still cited), not in prose.
- Simulation CPMs and conversion rate are placeholders: compare plans with it, do not quote its numbers.
- GDELT rate-limits per IP and keeps a penalty window: a run right after another tool hit it can get nothing.
