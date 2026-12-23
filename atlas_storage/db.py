"""Task 1 – separate write and read databases.

DuckDB lets only one process write a file, and a reader cannot open it while
the 2 AM run holds the write lock. So:

    pipeline / review actions  ->  atlas_write.duckdb   (write_conn)
    dashboard / API reads      ->  atlas_read.duckdb    (read_conn, read-only)

After every run, publish() makes a consistent copy of the write DB and swaps
it in as the read DB in one os.replace() step, so the dashboard never sees a
half-written file and never waits for the run.

Paths come from env vars so Anuradha can point them anywhere on her laptop:
    ATLAS_DATA_DIR   (default ./data)
"""
from __future__ import annotations

import os
import shutil
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import duckdb

DATA_DIR = Path(os.environ.get("ATLAS_DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
WRITE_DB = DATA_DIR / "atlas_write.duckdb"
READ_DB = DATA_DIR / "atlas_read.duckdb"


def configure(data_dir, write_db=None) -> None:
    """Point this module at the pipeline's data folder (called by atlas.db; tests use tmp dirs)."""
    global DATA_DIR, WRITE_DB, READ_DB, POINTER
    DATA_DIR = Path(data_dir)
    WRITE_DB = Path(write_db) if write_db else DATA_DIR / "atlas_write.duckdb"
    READ_DB = DATA_DIR / "atlas_read.duckdb"
    POINTER = DATA_DIR / "atlas_read.current"
SCHEMA = Path(__file__).with_name("schema_v1_1.sql")


class WriteBusy(RuntimeError):
    """Raised when the write DB is locked (the nightly run is going on)."""


def init_write_db() -> None:
    """Create the write DB with schema v1.1 if it does not exist yet."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    fresh = not WRITE_DB.exists()
    con = duckdb.connect(str(WRITE_DB))
    try:
        if fresh:
            con.execute(SCHEMA.read_text(encoding="utf-8"))
    finally:
        con.close()


@contextmanager
def write_conn(retries: int = 3, wait_s: float = 2.0):
    """Connection to the write DB. Raises WriteBusy if the run holds the lock."""
    if not WRITE_DB.exists():
        raise FileNotFoundError(f"no write DB at {WRITE_DB}: run `python -m atlas init` (or the first run) first")
    last = None
    for _ in range(retries):
        try:
            con = duckdb.connect(str(WRITE_DB))
            break
        except duckdb.IOException as e:          # "Could not set lock on file"
            last = e
            time.sleep(wait_s)
    else:
        raise WriteBusy(f"write DB busy: {last}")
    try:
        yield con
    finally:
        con.close()


POINTER = DATA_DIR / "atlas_read.current"   # text file: name of the live read copy
KEEP_COPIES = 2


def current_read_db() -> Path:
    if POINTER.exists():
        p = DATA_DIR / POINTER.read_text(encoding="utf-8").strip()
        if p.exists():
            return p
    if READ_DB.exists():
        return READ_DB
    raise FileNotFoundError("read DB not published yet – run publish() once")


@contextmanager
def read_conn():
    """Read-only connection to the last published copy (never blocked by a run)."""
    con = duckdb.connect(str(current_read_db()), read_only=True)
    try:
        yield con
    finally:
        con.close()


def publish() -> Path:
    """Copy write DB -> a new read copy, then switch the pointer. Call after every run.

    Works on Windows too (where a file open in the dashboard cannot be replaced):
    each publish writes atlas_read_<timestamp>.duckdb, then atomically rewrites
    the small pointer file. Old copies are deleted when no longer in use.
    """
    stamp = time.strftime("%Y%m%d_%H%M%S")
    target = DATA_DIR / f"atlas_read_{stamp}.duckdb"
    with write_conn() as con:
        con.execute("CHECKPOINT")              # all data inside the .duckdb file
        shutil.copy2(WRITE_DB, target)         # copied while we hold the lock
    fd, tmp = tempfile.mkstemp(dir=DATA_DIR, suffix=".ptr")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(target.name)
    os.replace(tmp, POINTER)                   # atomic switch for new readers
    _cleanup_old_copies()
    return target


def _cleanup_old_copies() -> None:
    copies = sorted(DATA_DIR.glob("atlas_read_*.duckdb"))
    for old in copies[:-KEEP_COPIES]:
        try:
            old.unlink()
        except OSError:
            pass                               # still open by a reader; next run deletes it


# Links the schema used to enforce with FOREIGN KEY (removed in v1.1, see schema header)
LINKS = [
    ("media_property", "org_id", "organization", "org_id"),
    ("identifier", "mpid", "media_property", "mpid"),
    ("identity_edge", "from_identifier", "identifier", "identifier_id"),
    ("identity_edge", "to_identifier", "identifier", "identifier_id"),
    ("ad_surface", "mpid", "media_property", "mpid"),
    ("supply_edge", "mpid", "media_property", "mpid"),
    ("tech_signal", "mpid", "media_property", "mpid"),
    ("attention_metric", "mpid", "media_property", "mpid"),
    ("quality_signal", "mpid", "media_property", "mpid"),
    ("advertiser_observation", "mpid", "media_property", "mpid"),
    ("observation", "mpid", "media_property", "mpid"),
    ("observation", "source_id", "source_registry", "source_id"),
    ("snapshot", "mpid", "media_property", "mpid"),
]


def integrity_check(con) -> dict:
    """Count rows pointing at something that does not exist. Run before publish()."""
    bad = {}
    for child, col, parent, pcol in LINKS:
        n = con.execute(
            f"""SELECT count(*) FROM {child} c
                WHERE c.{col} IS NOT NULL
                  AND NOT EXISTS (SELECT 1 FROM {parent} p WHERE p.{pcol} = c.{col})"""
        ).fetchone()[0]
        if n:
            bad[f"{child}.{col} -> {parent}"] = n
    return bad


if __name__ == "__main__":
    # python -m atlas_storage.db init | check | publish
    import json
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "publish"
    if cmd == "init":
        init_write_db(); print(f"created {WRITE_DB}")
    elif cmd in ("check", "publish"):
        with write_conn() as c:
            problems = integrity_check(c)
        print(json.dumps(problems or {"ok": True}, indent=2))
        if cmd == "publish":
            if problems:
                sys.exit("not published: fix broken links first")
            print(f"published {publish()}")
