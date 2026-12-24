# Atlas V1: status (23 Dec 2026)

Base: Prathmesh sir's code of 21 Dec, plus Arya's `atlas_storage` and the V1 fixes below. The architecture is
unchanged: Sources → Collect → Store & Match → 10 channel models → Score → Remember → Context → Frontend.
36 offline tests pass (20 existing, 9 new V1 tests, 7 of Arya's).

## Rule 1: no hard-coded data

| MVP had | V1 |
|---|---|
| `DEFAULTS` dict (pages/session 2.0, slots/page 3.0, viewable 0.6 …) filling every missing input | Removed. A missing input means that score has **no data** (null, confidence 0) |
| `RANK_VISIT_SCALE = 2e9`, `VISITS_PER_PERSON`, `PEOPLE_PER_PUBLISHER`, `INSTALL_TO_DAU` … placeholder conversions | Removed. Volume scores are percentiles inside the channel, so the real order (Tranco rank, ratings count, sellers.json size) is used directly with no invented factor |
| iOS `installs = ratings × 50` | Removed. Apps use the real App Store ratings count |
| Neutral score 50 when there was no data | Gone. `null` = "no data"; the score contract now allows null |
| Unknown category got intent 0.5 | No intent value. The team's category table is flagged *modeled* (0.6 confidence) |
| Simulation CPM table and base conversion rate 0.002 | Removed. The user enters the real CPM and the client's real conversion rate (UI, API and CLI) |
| Discovered domains with confidence 0 sat in the rankings | Hidden. A property gets an Atlas Index only when scores holding ≥ 50% of the index weight have real data; the count of hidden properties shows in the footer |

What is still a team-set weight rather than data: the index weights, the channel formula weights, the category →
intent table and the slot-position → viewability table. These are model parameters and are written in
`scoring/atlas_scoring/config.py`. Sharvani's V1 work replaces them with learned or labelled versions.

## Workstreams

| # | Item (V1 plan) | Status |
|---|---|---|
| 2 Arya | Separate write and read DB | **Done, integrated.** The run writes `atlas_write.duckdb`; `publish` checks integrity, makes a read copy and swaps the pointer. The dashboard reads only the published copy, so it works during a run |
| 2 Arya | Metrics per surface (web / iOS / Android) | **Done, integrated.** Schema v1.1 adds a `platform` column filled on every fact; the property page shows a Surface column. `bundle_id` was renamed `ios_bundle_id` everywhere |
| 2 Arya | Fuzzy matching | **Done, integrated.** New properties get `fuzzy_org` suggestions (`pending_review`) and are never auto-merged. GLiNER2 + Qwen3-Reranker run with `ATLAS_FUZZY_MODELS=1`, otherwise rapidfuzz |
| 2 Arya | Identity review screen | **Done, integrated.** `/review` sits behind the login. An accept merges the two MPIDs, and the next load keeps the decision |
| 2 Arya | Seed verification | **Code done.** It now checks the real `seeds/india_seed.csv` (Arya's sample CSVs had only placeholder rows). **Run it on the VPS with the YouTube key**, then Arya + Sneha fill the `verified` column |
| 1 Sneha | Podcasts without a key | **Done.** New `apple_podcasts` source: Apple India top-100 podcast chart + seed podcast search (episode count, latest episode, chart rank). Podcast Index stays optional (it refuses Gmail signups) |
| 1 Hemant | Conditional downloads | **Done.** sellers.json and F-Droid use ETag / If-Modified-Since; Tranco skips when the same daily list and seeds were already processed |
| 1 Ramsha/Sneha | HTTP Archive + Ads Transparency (BigQuery), Meta Ad Library, AppGoblin/Exodus, Common Crawl reader, Criteo slices | **Not started.** They need BigQuery access or a Meta token (see the access list in the V1 plan) |
| 1 Ramsha | Playwright audit on | Code exists. Set `ATLAS_WITH_AUDIT=1` on the VPS after `playwright install chromium` (needs 4 GB RAM) |
| 3 Sharvani | Hide confidence-0 rows, "no data" instead of 50 | **Done** (see above) |
| 3 Sharvani | IAB zero-shot, LightGBM recommender, reach calibration on 20 known sites, OmniParser | **Not started.** Her zip was identical to sir's code; only a handoff note was added |
| 4 Anuradha | API login | **Done.** Browser login (`ATLAS_LOGIN_USER` / `ATLAS_LOGIN_PASSWORD`) plus `X-API-Key` for scripts |
| 4 Anuradha | Daily scheduler + health summary | **Done.** `atlas.scheduler` / the docker `scheduler` service; `/api/health` → `summary` lists sources with problems, latest week, publish time and the share of properties with data per score |
| 4 Anuradha | Qwen3-Embedding, LLM for Ask | Pluggable already (`ATLAS_EMBED_MODEL`, `ATLAS_LLM_*`); switch on once the VPS RAM / an LLM endpoint is decided |
| All | Team git repo | This zip is a git repo with one commit. Push it to the team GitHub and send every change through review from now on |

## Hosting

`docs/DEPLOY_VPS.md`: Docker Compose (api + scheduler, optional HTTPS). It needs 2 GB RAM minimum and 4 GB for models or the audit.
