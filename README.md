# Atlas – Media Channel Discovery

Parivestra Ventures · intern team · guided by Prathmesh sir

Atlas finds and ranks every place in India where a brand can run ads. Each property gets one MPID and six
scores (reach, attention, quality, monetization, intent, freshness). Atlas tracks how the scores move week by week
and recommends where a client should spend for CPFT, CPT or revenue. Every answer cites a snapshot.

This repo is Atlas **V1**: all 9 layers of the architecture work end to end on **open and free sources only**,
with **no hard-coded data** (a score with no real input shows "no data", never a guessed 50), a separate
write/read database (Arya), login, a daily scheduler and a one-command VPS deploy.

**Hosting on a VPS: `docs/DEPLOY_VPS.md`** (3 commands). What changed in V1 and who did what: `docs/V1_STATUS.md`.

```
seeds + 19 connectors ─► bronze (raw files) ─► silver (Parquet, identity keys) ─► DuckDB schema v1 (13 tables)
   ─► MPID resolution ─► weekly snapshot ─► 10 channel models + grading (Sharvani) ─► movement events
   ─► semantic memory (layer 6) ─► context builder + RAG agent (layer 7) ─► recommender + Mesa simulation (layer 8)
   ─► API ─► trading-terminal frontend (one central screen, one dashboard per channel)
```

Box-by-box map against the 9-layer architecture diagram and the Model Stack: `docs/ARCHITECTURE.md`.

## Quick start (Windows)

```bat
cd Atlas
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env          REM add the free keys you have (any missing key = that connector is skipped)

python -m atlas demo            REM 30 s, offline, SYNTHETIC data, just to see the screen
python -m atlas serve --demo    REM open http://127.0.0.1:8000

python -m atlas init
python -m atlas run                        REM REAL data: collect -> load -> snapshot -> publish (~1 hour first time)
python -m atlas serve                      REM real data (reads the last published copy)
```

macOS/Linux: same, with `source .venv/bin/activate` and `cp`.

## Commands

| Command | What it does |
|---|---|
| `python -m atlas init` | Creates `data/`, the DuckDB file (Arya's schema v1 + patch) and the source registry |
| `python -m atlas collect [--source tranco ads_txt …] [--limit 5]` | Runs connectors that are due by cadence (`--force` to run anyway) |
| `python -m atlas load [--rebuild]` | Silver → schema v1 tables, MPID resolution (`--rebuild` reloads every silver file) |
| `python -m atlas snapshot [--week 2026-W51]` | Weekly snapshot + scores + movement events |
| `python -m atlas run` | collect + load + snapshot + publish (the daily job) |
| `python -m atlas publish` | Integrity check, then copy the write DB to a new read copy the dashboard uses (Arya V1) |
| `python -m atlas.scheduler [--once]` | Daily run at `ATLAS_RUN_AT` IST forever (VPS), or one run now |
| `python -m atlas_storage.verify_seeds` | Checks `seeds/india_seed.csv` YouTube handles + linked apps live → `data/seed_verification.csv` |
| `python -m atlas status` | Sources, missing keys, last runs, properties per channel |
| `python -m atlas serve [--demo]` | API + frontend on http://127.0.0.1:8000 |
| `python -m atlas memory [--week W] [--search "query"]` | Rebuild or search the semantic memory (built automatically by `snapshot`) |
| `python -m atlas ask "which hindi news sites use prebid"` | Query agent / RAG; answers cite snapshot IDs |
| `python -m atlas simulate MPID:200000:80 --conversion-rate 0.002` | Mesa simulation; budget + real CPM (INR) + real conversion rate |
| `python -m pytest -q` | Offline tests (no internet needed) |

## Repo map

| Path | Owner | Content |
|---|---|---|
| `atlas/connectors/` | Hemant, Ramsha, Sneha | One file per source family, all on the shared framework |
| `atlas/http.py`, `storage.py`, `registry.py` | Hemant | Ingestion framework: User-Agent, rate limits, retries, 403 stop, bronze, silver, change detection |
| `seeds/india_seed.csv` | Group A | 355 curated India properties (+ Tranco, Twitch, Podcast Index and OSM discovery) |
| `db/schema_v1_1.sql`, `atlas_storage/` | Arya | V1: schema v1.1 (no FOREIGN KEYs, `platform` column), write/read DB + publish, integrity check, fuzzy suggestions, review screen `/review`, seed verification |
| `db/schema_v1.sql` | Arya | Schema v1 (kept for reference) |
| `db/schema_v1_patch.sql` | Hemant → Arya | Additive patch proposed for the freeze |
| `atlas/load.py`, `atlas/snapshot.py` | Arya (reference impl.) | MPID resolution, bitemporal log, snapshots, movement events |
| `scoring/atlas_scoring/` | Sharvani | Her package; V1: no default numbers, missing input = no data |
| `atlas/easylist.py`, `atlas/text.py` | Ramsha | EasyList ad-resource classifier, Trafilatura text, language id |
| `atlas/adcom.py` | Arya | OpenRTB 2.x / AdCOM 1.0 export of a property |
| `atlas/memory.py`, `atlas/context.py` | Arya → Anuradha | Layer 6 semantic memory (DuckDB vectors), layer 7 fact sheets |
| `atlas/agent.py`, `atlas/simulate.py` | Anuradha | Layer 7 RAG agent (any OpenAI-compatible LLM), layer 8 Mesa simulation |
| `api/server.py`, `web/` | Anuradha (reference impl.) | API over snapshots + trading-terminal frontend; V1 login + health summary |
| `atlas/scheduler.py`, `Dockerfile`, `docker-compose.yml`, `deploy/` | Anuradha / Hemant | V1 VPS hosting: daily scheduler, Docker, HTTPS, systemd |
| `docs/` | all | Runbook, sources, team handoff, status, architecture map |

Read next: `docs/RUNBOOK.md` (setup and daily run), `docs/TEAM_HANDOFF.md` (what each person takes over),
`docs/STATUS.md` (what is done, what is V1/V2), `docs/SOURCES.md`.
