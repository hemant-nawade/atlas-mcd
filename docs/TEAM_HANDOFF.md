# Team handoff: what each person takes over

Everything runs end to end today. The parts marked *reference implementation* were built so Atlas works on
real data now; their owners can keep, change or replace them, as long as the frozen contract stays the same.

## Frozen contract (proposed: Hemant + Arya to confirm)

1. **Silver is the handoff line.** Group A writes Parquet to `data/silver/<table>/<source>/<date>/` with an identity
   key (`key_type`, `key_value`) on every row and never an MPID. Columns: `atlas/storage.py → SILVER_COLUMNS`.
2. **Identity key types:** `seed`, `domain`, `ios_bundle_id`, `app_store_id`, `android_package`, `seller_id`
   (`<ad system>:<seller id>`), `ad_system`, `yt_channel_id`, `handle` (`yt:@x`, `twitch:x`), `feed_url`, `osm_id`.
3. **Channel codes** (same as Sharvani's config): `open_web, native_newsletter, programmatic, search_ai, social,
   community_creator, apps_games, video_ctv, commerce_fintech, dooh`.
4. **Score vector** in `snapshot.scores_json`: `{reach, attention, quality, monetization, intent, freshness,
   confidence, model_version}` (Sharvani's `contract.py`).
5. **Snapshot API:** `GET /api/property/{mpid}`, `/api/properties`, `/api/channels`, `/api/ticker`,
   `/api/recommend`, `/api/ask`. Every response carries `snapshot_id`.
6. **Schema v1 + `db/schema_v1_patch.sql`** (additive only, every column Sharvani reads is untouched).

## Hemant (layers 1–2: framework, channels 3, 4, 9)

Built: `atlas/http.py` (User-Agent, rate limit 10% under the platform limit, retry with backoff on 429/5xx, stop after
3×403, call log), `atlas/storage.py` (bronze, silver, hash change detection, state), `atlas/registry.py` (all 24
API Guide sources + status), `connectors/supply.py` (ads.txt, app-ads.txt parsing, sellers.json streaming,
seller_added/seller_dropped events), `connectors/web.py → HomepageConnector` (Prebid, GPT, Amazon TAM, CMPs, native
widgets, trackers), `connectors/attention.py` (Wikimedia, GDELT).
Next (V1): Google Ads Transparency via BigQuery (check the table schema first), load Criteo / iPinYou / YOYI / Avazu /
Ali-CCP into bronze for Sharvani, marketplace and fintech store listings.

## Ramsha (layers 1–2: channels 1, 2, 8, 10)

Built for you: Tranco (+ top 300 `.in` discovery), Common Crawl CDX index (seed domains only), Chrome UX Report,
RSS, Cloudflare Radar (prototype, non-commercial), Playwright layout audit (`connectors/audit.py`: slot size,
position, sticky, native cards, screenshots to bronze, rotating 25-site sample), OpenStreetMap venues (prototype).
Open: how the existing Common Crawl web snapshot is shared (path, format, refresh day) – then swap the CDX API calls
for reads from it. V1: HTTP Archive (BigQuery), OmniParser-v2 / Qwen3-VL on the audit screenshots, Web Data Commons,
VAST/OMID player detection, Geofabrik + osmium instead of Overpass.

## Sneha (layers 1–2: channels 5, 6, 7)

Your submission's ideas are in here and now produce schema-v1 silver rows: daily app-ads.txt (started first),
Apple Search API (identity, rating, developer website), F-Droid, YouTube (2 quota units per channel, no search),
Twitch (Hindi top streams), Podcast Index (Hindi trending + seed search). Google Play stays off until legal review;
Reddit, X and TikTok stay out.
Please: verify the 48 YouTube handles and 50 app names in `seeds/india_seed.csv` (`fetch_log` lists every
`not_found`), and ask sir about cadence (YouTube weekly vs daily). V1: AppGoblin / Exodus SDK lists → `tech_signal`
with category `sdk` (this fires `sdk_added`), Meta Ad Library (EU-delivered ads only).

## Arya (layers 3 and 6: storage, identity, snapshots)

Your `schema_v1.sql` is used unchanged. Proposed patch (`db/schema_v1_patch.sql`) for the freeze:

| # | Change | Why |
|---|---|---|
| 1 | `supply_edge.source_file` | ads.txt vs app-ads.txt |
| 2 | `ad_surface.is_measured, model_version`, `tech_signal.is_measured` | rule: measured/modeled flag on every metric |
| 3 | `identity_edge.decision` default → `pending_review` | the comment lists `pending_review`, the default was `pending` |
| 4 | `property_hint`, `identity_hint` tables | inputs to MPID resolution, keyed by identity |
| 5 | `fetch_log` | proves unchanged days (daily app history) |
| 6 | `movement_event` | flat events for the API (snapshot.events_json stays the record) |
| 7 | `loaded_file`, `schema_meta` | idempotent loads |

Important DuckDB limit found while building: an `UPDATE` of an indexed column on a row that a foreign key points to
fails (`identifier.mpid` once `identity_edge` references it). So `atlas/load.py` decides the MPID **before** writing an
identifier, and merges mark the old MPID `status='merged', merged_into=…` instead of rewriting identifiers.
Reference implementation in `atlas/load.py` (union-find over exact keys, strongest first; fuzzy / <1.0 confidence →
`pending_review`; a developer domain shared by >2 apps is an organization, not a property → review; two different
seeds never merge; human decisions in `seeds/identity_overrides.csv` survive rebuilds) and `atlas/snapshot.py`
(state, prev snapshot, 9 movement event rules). V1: GLiNER + Qwen3-Embedding + Qwen3-Reranker for fuzzy matches.

Open question for you: the architecture joins website + app + YouTube of one publisher under **one** MPID (done
here: in the demo, NDTV = 11 identifiers). `media_property.channel` then holds the primary channel only. OK?

## Sharvani (layers 4 and 5)

Your package is called unchanged from `atlas/snapshot.py` (`compute()` + `write_scores()`). All 1,900 demo
snapshots (475 × 4 weeks) validate against your contract. Names the connectors write for your models are in `docs/SOURCES.md`.
Gaps to decide on:
- **Apps:** no free source gives installs. The Apple connector writes `installs_bucket = ratings_count × 50` as
  **modeled** (0.6 confidence). Replace the factor or the approach.
- **Video & CTV** and **DOOH** come out neutral (50) for reach: no free viewer / footfall data. Option: let
  `video_ctv` fall back to `installs_bucket` or `tranco_rank` like apps/web.
- `tranco_rank_parent` is written for subdomains (e.g. timesofindia.indiatimes.com) – never as `tranco_rank`.
- Extra signals available to you: `crux_lcp_p75`, `crux_inp_p75`, `crux_cls_p75`, `crux_good_lcp`, `wiki_pageviews_30d`,
  `news_mentions_7d`, `feed_items_7d`, `cc_urls_sampled`, `ad_slots_homepage_desktop/mobile`, `trend_score`.

## Anuradha (layers 6–8: memory, context, recommendation, frontend)

Reference frontend in `web/` (vanilla JS + SVG, no build step) following sir's trading-terminal reference: ticker of
movement events, 11 workspace tabs (All + one dashboard per channel), watchlist with six-score heat cells and
sparklines, property panel (radar, chart, sellers, events, identity, raw facts with bronze path), Media vs Media,
recommendation for CPFT / CPT / revenue, Ask the Data with snapshot citations.
Rule-based placeholders to replace: `/api/recommend` (weighted scores × confidence) and `/api/ask` (keyword parser).
Keep the response shapes and the `citations` field. V1: Mem0 vs Memora on the same 20 questions, Qwen agent, Chronos-2.
