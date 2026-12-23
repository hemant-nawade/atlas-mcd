# Atlas vs the 9-layer architecture

Box by box against *Media Intelligence Platform · Architecture* (5 pages), with the model picks from the
*Model Stack* PDF and the source rules from the *API Guide*. Status: **Built** (runs today), **Pluggable**
(built, uses the Model Stack pick when configured, a CPU fallback otherwise), **Next** (not built, why).

## Layer 1: Data sources

| Box | Status | Where |
|---|---|---|
| Common Crawl Index, Tranco, Chrome UX Report | Built | `connectors/web.py` |
| Cloudflare Radar | Built, prototype only (CC BY-NC) | `connectors/web.py`, needs `--allow-prototype` |
| Statcounter | Next | market-share CSVs are channel-level, not per property |
| ads.txt, app-ads.txt, sellers.json | Built | `connectors/supply.py` |
| AdsDB | Next | community seller data: confirm access and licence first |
| AppGoblin / AdsCrawler | Next (V1) | SDK lists become `tech_signal` rows with category `sdk` |
| F-Droid, Apple Search API | Built | `connectors/apps.py` |
| Meta Ad Library, Google Ads Transparency | Next (V1) | Meta: EU ads only, verified account. Google: BigQuery |
| TikTok Commercial Content API | Blocked | API Guide 3.16 |
| Podcast Index | Built (key) | `connectors/social.py` |
| OpenOOH venue taxonomy | Built (hint) | `connectors/dooh.py` maps OSM tags to OpenOOH names |
| Historical ad datasets (Criteo, Avazu, iPinYou …) | Loader built | `scoring/atlas_scoring/priors.py` (licence guard: Criteo = research only) |
| First-party data (Matomo, PostHog, GA4) | Next | only with a signed client data agreement |

## Layer 2: Collection (always on)

| Box | Status | Where |
|---|---|---|
| Source Registry (cadence, access, owner, P0–P3) | Built | `atlas/registry.py` → `source_registry` table |
| Scheduler | Built | cadence check in `atlas collect`; `run_daily.bat` / `.sh` for cron or Task Scheduler |
| Scrapy (site discovery) | Built as `requests` | homepage connector + Tranco discovery. Scrapy pays off past ~10k sites |
| Playwright (layout audits) | Built | `connectors/audit.py` (`--with-audit`) |
| Browsertrix (archival snapshots) | Next | bronze already keeps raw homepage HTML per change |
| IAB parser and supply-chain validation | Built | `connectors/supply.py` |
| EasyList ad-resource classifier | **Built (new)** | `atlas/easylist.py` + `EasyListConnector`: EasyList + India list → `ad_resource_hosts`, `ad_resource_share` |
| Change detector (deltas only) | Built | `storage.State`, hash per entity |

## Layer 3: Storage and schema

| Box | Status | Where |
|---|---|---|
| Parquet lake: Bronze → Silver → Gold (DuckDB) | Built | `data/bronze`, `data/silver`, `data/atlas.duckdb` |
| Schemas: OpenRTB 2.x + AdCOM | **Built (new), export** | `atlas/adcom.py`, `GET /api/property/{mpid}/adcom` |
| Snowplow Iglu | Next | versioned event schemas when the client-side events start |
| Identity graph → MPID | Built | `atlas/load.py` (exact keys merge, fuzzy goes to review) |

## Layers 4–5: Channel models and grading

Built by Sharvani's package (`scoring/atlas_scoring`): 10 channel models, quality profiling, per-channel
percentile, cross-channel calibration (shrinkage K), score vector {reach, attention, quality, monetization,
intent, freshness, confidence}.

## Layer 6: Memory

| Box | Status | Where |
|---|---|---|
| Observation log (bitemporal) | Built | `observation.valid_from / valid_to` |
| Weekly snapshots, Snapshot store | Built | `atlas/snapshot.py`, `snapshot` table |
| Diff engine (movement events) | Built | `snapshot.diff` → `movement_event` |
| Semantic memory (vector DB) | **Built (new), pluggable** | `atlas/memory.py`: `memory_chunk` table in DuckDB, cosine search in SQL |

Embeddings: `ATLAS_EMBED_MODEL=Qwen/Qwen3-Embedding-0.6B` (Model Stack 2.6 bulk pick) when
`sentence-transformers` is installed; otherwise a char n-gram hashing embedder (CPU, works for Hindi). Mem0 /
Memora can sit on top later; `memory_chunk` stays the system of record, and every chunk carries its snapshot_id.

## Layer 7: Context

| Box | Status | Where |
|---|---|---|
| Context builder (facts per MPID) | **Built (new)** | `atlas/context.py`, `GET /api/property/{mpid}/context` |
| Query agent / RAG (answers cite snapshot IDs) | **Built (new), pluggable** | `atlas/agent.py`, `/api/ask`, `python -m atlas ask` |

`/api/ask` keeps the exact rule-based answers (top N, events, a property name) and sends every other question
to the RAG agent. With `ATLAS_LLM_BASE_URL` + `ATLAS_LLM_MODEL` (any OpenAI-compatible server: vLLM with
Qwen4-35B-A3B / Qwen3.8-27B, Ollama, Groq) the LLM writes the answer; any snapshot ID it cites that it was not
given makes the agent fall back to the extractive answer. Without an LLM, the answer is the retrieved facts.

## Layer 8: Recommendation and value

| Box | Status | Where |
|---|---|---|
| Recommender (best DSP / SSP / website / channel) | Built, rule-based v0 | `/api/recommend` |
| Simulation engine (Mesa) | **Built (new)** | `atlas/simulate.py`, `POST /api/simulate`, "Simulate this plan" in the UI |
| Media mix modelling (Meridian, Robyn) | Next (P3) | needs client spend and outcome history |

The simulation's CPMs and conversion rate are placeholder priors and are labelled as such in every result: it
compares plans; it does not forecast.

## Layer 9: Frontend

API gateway (`api/server.py`) and all five views exist: Media vs Media compare, channel tabs (bifurcation),
property timeline (weekly score history), recommendations (+ simulation), Ask the Data (chat with citations).

## Model Stack: what runs where

The build laptop has 8 GB RAM and no GPU, so the GPU models (Qwen3-VL-8B, Qwen4-35B-A3B, Sarvam-30B, OmniParser)
are wired as configurable endpoints, not bundled.

| Job | Pick | In Atlas today |
|---|---|---|
| Page text extraction | ReaderLM-v2 / Trafilatura | Trafilatura (commercial-safe fallback) in the homepage connector |
| Language detection | GlotLID | GlotLID if `ATLAS_GLOTLID_MODEL` is set, else a Unicode-script detector (10 Indian scripts + Hinglish) |
| Embeddings | Qwen3-Embedding 0.6B / 8B | `ATLAS_EMBED_MODEL`, hashing fallback |
| Agent and RAG | Qwen4-35B-A3B | `ATLAS_LLM_*`, extractive fallback |
| Tables (priors) | LightGBM | Built (Sharvani) |
| Ad-slot detection, VLM, IAB classifier, reranker, GLiNER2, Qwen3Guard, Chronos-2 | | Next: need a GPU box or the labelled data the Model Stack asks for (2–3k screenshots, IAB labels) |
