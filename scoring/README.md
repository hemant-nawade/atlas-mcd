# Atlas scoring: layer 4 (channel models) + layer 5 (grading engine)

Owner: Sharvani · Pair: Ramsha · First joint output: web scores on real rows

Turns schema v1 tables into the frozen score vector per MPID and writes it to `snapshot.scores_json`:

```json
{"reach":90.7,"attention":72.9,"quality":83.2,"monetization":87.3,"intent":74.3,"freshness":57.6,"confidence":0.85,"model_version":"web_v0.1"}
```

Scores are 0 to 100 (1 decimal). `confidence` is 0 to 1. Same 8 keys for all 10 channels.

## Quick start (runs standalone, no one else's data needed)

```bash
pip install -r requirements.txt
python -m atlas_scoring demo                       # builds ~500 synthetic properties, scores them
python -m atlas_scoring explain --db data/sample_atlas.duckdb mp_010000   # why this score
python -m atlas_scoring validate --db data/sample_atlas.duckdb            # contract check
python -m atlas_scoring priors                     # baseline CTR/bid priors (synthetic demo)
pytest -q                                          # 14 tests
```

## Run on the real database (when Arya's tables exist)

```bash
python -m atlas_scoring score --db /path/to/atlas.duckdb --week 2026-W51
```

It UPDATEs `snapshot.scores_json` for the existing weekly rows. Arya owns snapshot creation, so rows that
do not exist are skipped and counted. `--create-missing` is for the sample only.

## How it works

| Step | File | What it does |
|---|---|---|
| Read | `features.py` | Reads schema v1 and builds one named-input set per MPID (value + measured flag) |
| Layer 4 | `channels.py` | 10 score functions, one per channel. Each reads only its channel's inputs |
| Layer 5 | `grading.py` | Percentile inside channel, then calibrate across channels (blend with a pooled global percentile) |
| Contract | `contract.py` | Validates the 8-key vector |
| Write | `pipeline.py` | Writes `snapshot.scores_json`, optional CSV export |
| Extras | `priors.py`, `brand_safety.py` | CTR/bid prior baseline, brand-safety hook |
| Dev data | `sample_data.py` | Synthetic sample in the real schema |

Read next: `docs/FORMULAS.md` (all formulas), `docs/INPUTS.md` (exact metric names Ramsha, Sneha and
Hemant should write), `docs/QUESTIONS.md` (open decisions).

## Honest status (v0.1)

- All weights, caps and decay constants are **first-version proposals**. The Grading Logic tab and the PDFs
  were not available when this was built, so check them against `docs/FORMULAS.md` and change `config.py`/`channels.py`.
- Sample data is **synthetic**. The few real names (moneycontrol.com, PhonePe...) carry **illustrative numbers**
  (`attributes.illustrative_numbers = true`). Never quote them as facts.
- Visits, DAU, pages/session etc. are not open data. They are read as modeled inputs (confidence factor 0.6).
  The visits-from-Tranco-rank fallback in `config.py` is a placeholder and must be calibrated.
- Brand safety uses a keyword placeholder. The Qwen3Guard backend is a stub.
- Priors are a LightGBM baseline. **DeepFM / DCN-v2 are not implemented yet** (see `docs/PRIORS_ROADMAP.md`).
  Criteo-trained priors are research-only (non-commercial).
- `media_property.channel` strings are undefined in schema v1. `config.normalize_channel` accepts several spellings.
- PhonePe is listed under channel 9 (Commerce and fintech) in the Atlas context. Channel 9 uses the same
  app-like model as channel 7 with a lower ad-trigger default and a higher intent weight on transactions.
- `schema_v1.sql` inside the package is a copy of Arya's file, used only to build the sample DB. Arya's file is the source of truth.

## Differences from the first guide

- `stack_factor` is applied to the raw ad-opportunity number, before the percentile (not to the percentile).
- Attention percentile uses an engagement index; the cross-channel (global) side uses engaged people = people x engagement index.
- A score with no usable input becomes 50 with confidence 0 (see QUESTIONS.md, null vs neutral).
