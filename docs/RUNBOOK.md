# Runbook

## 1. One-time setup (15 minutes)

1. Python 3.10 or newer. In the repo folder:
   `python -m venv .venv` → activate → `pip install -r requirements.txt`
2. `copy .env.example .env` and fill what you have. Every key is free:

| Key | Where | Used by |
|---|---|---|
| `CRUX_API_KEY` | console.cloud.google.com → new project → APIs & Services → enable **Chrome UX Report API** → Credentials → API key | Page speed (quality) |
| `YOUTUBE_API_KEY` | Same project → enable **YouTube Data API v3** → same or new API key | Channel 5 Social |
| `TWITCH_CLIENT_ID` / `TWITCH_CLIENT_SECRET` | dev.twitch.tv → Your Console → Register Your Application (OAuth redirect `http://localhost`) | Channel 6 live creators |
| `PODCASTINDEX_KEY` / `PODCASTINDEX_SECRET` | api.podcastindex.org → sign up | Channel 6 podcasts |
| `ATLAS_CONTACT_EMAIL` | team email | Sent in every User-Agent |

Without keys these still run: Tranco, Common Crawl, ads.txt, app-ads.txt, sellers.json, Apple Search, homepage
tech, RSS, Wikimedia, GDELT, OpenStreetMap, F-Droid.

3. Optional browser audit (ad slot sizes and positions): `pip install playwright` then `playwright install chromium`,
   and add `--with-audit` to the run.

## 2. First real run

```
python -m atlas init
python -m atlas run --allow-prototype            # add --with-audit if Playwright is installed
python -m atlas status
python -m atlas serve                            # http://127.0.0.1:8000
```

`--allow-prototype` enables the OpenStreetMap venue connector (DOOH). It uses the public Overpass API, which the
API Guide allows for prototypes only. Production = Geofabrik extract + osmium (see `atlas/connectors/dooh.py`).

Approximate first-run time on a laptop, set by each platform's rate limit:

| Connector | Calls | Time |
|---|---|---|
| tranco | 2 (one 7 MB file) | 1 min |
| apple | ~140 | 8 min (Apple allows ~20/min) |
| ads_txt + app_ads_txt | ~350–700 | 10 min |
| sellers_json | ~30 files, some 100+ MB, streamed | 10–20 min |
| homepage, rss | ~450 | 15 min |
| crux, commoncrawl | ~450 | 15 min |
| youtube, twitch, podcastindex, wikimedia | ~500 | 10 min |
| gdelt (weekly) | ~355 | 30 min (1 call / 5 s) |

After the first run, `python -m atlas run` only runs what is due (`daily`, `weekly`, `monthly` in the registry) and
saves only what changed, so daily runs are much shorter.

## 3. Daily schedule

Windows: Task Scheduler → Create Basic Task → Daily, 06:00 → Start a program → `run_daily.bat` (in this folder).
Linux/macOS: `crontab -e` → `0 6 * * * /path/to/Atlas/run_daily.sh`.

**Start this first.** App history (app-ads.txt) has no public archive: every missed day is lost.

The first movement events appear after the second weekly snapshot. You can create an extra snapshot any time
with `python -m atlas snapshot` (same week = replaced).

## 4. Where things are

| Folder | What |
|---|---|
| `data/bronze/<source>/<date>/` | Raw responses exactly as received (large files gzipped) |
| `data/silver/<table>/<source>/<date>/*.parquet` | Normalized rows keyed by identity (the Group A → B handoff) |
| `data/state/` | Change-detection fingerprints per source; `shared_*.json` link connectors (apps → app-ads.txt) |
| `data/logs/calls.jsonl` | One line per connector run: calls, failures, 403s, rows. A dead connector shows the same day |
| `data/atlas.duckdb` | Schema v1 database. Open with `duckdb data/atlas.duckdb` or DBeaver |

## 5. Troubleshooting

| You see | Do |
|---|---|
| `skipped: set YOUTUBE_API_KEY` | Add the key to `.env` |
| `stopped_403` | The platform refused us 3 times: it stops for today by design. Check the key or slow the source (`per_min` in `atlas/registry.py`) |
| `all_requests_failed` | No internet, a proxy, or a wrong key |
| `not due` | Already ran inside its cadence; add `--force` |
| A seed not found (Apple / YouTube) | Fix its name or handle in `seeds/india_seed.csv` (the `fetch_log` table lists every not_found) |
| Wrong merge / missing merge | Add a row to `seeds/identity_overrides.csv` with decision `rejected` or `approved`, then `python -m atlas load --rebuild` (kept across rebuilds) |

Useful queries:

```sql
SELECT source_id, status, count(*) FROM fetch_log GROUP BY ALL ORDER BY 1;                -- connector health
SELECT * FROM identity_edge WHERE decision = 'pending_review';                            -- merge review queue
SELECT channel, count(*) FROM media_property WHERE status = 'active' GROUP BY 1;           -- coverage
SELECT * FROM movement_event ORDER BY snapshot_week DESC LIMIT 50;                          -- movement
```
