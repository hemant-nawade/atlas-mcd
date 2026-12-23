"""Paths, identity and secrets. Everything is read from the environment (.env), never hard-coded."""
from __future__ import annotations

import os
from pathlib import Path

try:  # optional: load a local, untracked .env
    from dotenv import load_dotenv

    load_dotenv()
except Exception:  # pragma: no cover
    pass

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.getenv("ATLAS_DATA_DIR", ROOT / "data")).resolve()
BRONZE = DATA / "bronze"
SILVER = DATA / "silver"
STATE = DATA / "state"
LOGS = DATA / "logs"
# Arya (V1 storage): the pipeline writes atlas_write.duckdb; the dashboard reads the last *published* copy
# (data/atlas_read.current -> atlas_read_<stamp>.duckdb), so a running collection never locks the UI.
DB_PATH = Path(os.getenv("ATLAS_DB", DATA / "atlas_write.duckdb")).resolve()
SEEDS = Path(os.getenv("ATLAS_SEEDS", ROOT / "seeds" / "india_seed.csv")).resolve()
SCHEMA = ROOT / "db" / "schema_v1_1.sql"   # Arya: v1.1 = no FOREIGN KEYs + platform column
SCHEMA_PATCH = ROOT / "db" / "schema_v1_patch.sql"

CONTACT = os.getenv("ATLAS_CONTACT_EMAIL", "data@parivestra.com")
USER_AGENT = f"Atlas-MCD-Collector/1.0 (+{CONTACT})"


def secret(name: str) -> str | None:
    """Read a key from the environment / secrets store. Never log the value."""
    v = os.getenv(name)
    return v.strip() if v and v.strip() else None


def ensure_dirs() -> None:
    for p in (BRONZE, SILVER, STATE, LOGS):
        p.mkdir(parents=True, exist_ok=True)
