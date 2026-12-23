# atlas_storage – Arya's V1 tasks (layer 3 + identity)

Drop this folder in the repo root on branch `arya/storage`. Python 3.10+.

```
pip install -r atlas_storage/requirements.txt
python -m pytest atlas_storage/tests -q          # 7 tests, all should pass
```

| # | Task | File | How to use |
|---|------|------|------------|
| 1 | Separate write and read DB | `db.py` | Pipeline writes with `db.write_conn()`. Dashboard/API reads with `db.read_conn()` (never blocked). After the 2 AM run: `python -m atlas_storage.db publish` |
| 2 | Web / iOS / Android metrics inside one MPID | `schema_v1_1.sql`, `platform_metrics.py`, `migrations/002_platform.sql` | `add_metric(con, mpid, key_type, ...)` sets `platform` from the key. View `property_metrics_by_platform` for the dashboard |
| 3 | Fuzzy matching, suggestion only | `fuzzy.py` | `suggest_for(con, identifier_id, text)` writes `identity_edge` rows with `decision='pending_review'`. Never merges |
| 4 | Identity review screen | `review_app.py` | `uvicorn atlas_storage.review_app:app --port 8010`, open `/review`. Accept = merge (older MPID kept), Reject = drop suggestion |
| 5 | Verify 48 YouTube handles + 50 apps | `verify_seeds.py`, `seeds/*.csv` | Fill the two CSVs, set `YT_API_KEY`, run `python -m atlas_storage.verify_seeds`, go through `seeds/verification_report.csv` with Sneha |

## For Anuradha (hosting)

- Set `ATLAS_DATA_DIR` to the data folder. First time: `python -m atlas_storage.db init`.
- Nightly job order: connectors write → `python -m atlas_storage.db publish` (runs the integrity check first, publishes only if it passes).
- Dashboard and API open `db.read_conn()` only. Each publish writes `atlas_read_<time>.duckdb` and switches the pointer file `atlas_read.current`; works on Windows too. The last 2 copies are kept.
- Mount `review_app.app` behind the API login.

## Schema v1 → v1.1 changes (agree with Hemant)

1. `platform` column (`web`, `ios`, `android`, `other`) on identifier, ad_surface, tech_signal, attention_metric, quality_signal, observation.
2. Key types for apps: `ios_bundle_id`, `android_package` (iOS and Android bundles can have the same text).
3. No `FOREIGN KEY` clauses. DuckDB cannot update a row that another table points to, so merges and status changes failed. `db.integrity_check()` checks the same links after each run.

No real data is in a v1 DB yet, so the cleanest path is a fresh `init` with v1.1. `migrations/002_platform.sql` exists for a DB built from the v1 file.

## Models

`fuzzy.py` loads GLiNER2 (`fastino/gliner2-multi-v1`) and Qwen3-Reranker-0.6B (`tomaarsen/Qwen3-Reranker-0.6B-seq-cls`) when installed:

```
pip install gliner2 sentence-transformers transformers torch
```

Without them it falls back to rapidfuzz and marks rows `model_version='rapidfuzz-fallback'`, so the pipeline still runs. The tests ran on the fallback; the real models were not downloaded here.

## Rules followed

- Android: Google Play scraping is under legal review, so `verify_seeds` gives a Play link for a person to check, it does not scrape.
- Apple Search API: ~20 calls/min, the script waits 3.2 s between calls.
- API keys only from environment variables, never in code.

> **V1 note (integration):** the placeholder CSVs in `atlas_storage/seeds/` were removed (no example data in the repo).
> Seed verification now reads the real `seeds/india_seed.csv`: `python -m atlas_storage.verify_seeds`.
