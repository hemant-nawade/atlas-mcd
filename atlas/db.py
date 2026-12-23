"""DuckDB connection and schema setup (Arya's schema_v1.sql + the additive patch)."""
from __future__ import annotations

import json
import os
from pathlib import Path

import duckdb

from . import registry, settings


def connect(path=None, read_only: bool = False):
    p = path or settings.DB_PATH
    if not read_only:
        settings.DATA.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect(str(p), read_only=read_only)
    con.execute("SET TimeZone='UTC'")
    return con


def _write_path() -> Path:
    return Path(os.getenv("ATLAS_DB") or settings.DB_PATH)


def _storage():
    from atlas_storage import db as sdb

    w = _write_path()
    sdb.configure(w.parent, w)
    return sdb


def read_path():
    """Last published read copy; falls back to the write DB only if nothing was published yet."""
    if os.getenv("ATLAS_READ_DB"):
        return Path(os.environ["ATLAS_READ_DB"])
    try:
        return _storage().current_read_db()
    except FileNotFoundError:
        return _write_path()


def integrity(con) -> dict:
    """Arya: v1.1 has no FOREIGN KEYs, so links are checked here before every publish."""
    return _storage().integrity_check(con)


def publish(force: bool = False):
    """CHECKPOINT + copy write DB -> new read copy + atomic pointer switch. Refuses on broken links."""
    sdb = _storage()
    con = connect()
    try:
        bad = integrity(con)
    finally:
        con.close()
    if bad and not force:
        raise RuntimeError(f"not published, broken links: {bad}")
    return sdb.publish(), bad


def init(con) -> bool:
    tables = {r[0] for r in con.execute("SELECT table_name FROM information_schema.tables").fetchall()}
    created = False
    if "media_property" not in tables:
        con.execute(settings.SCHEMA.read_text(encoding="utf-8"))
        created = True
    if "schema_meta" not in tables:
        con.execute(settings.SCHEMA_PATCH.read_text(encoding="utf-8"))
    from . import memory

    memory.ensure(con)
    sync_registry(con)
    return created


def sync_registry(con):
    for s in registry.SOURCES:
        attrs = json.dumps({"needs_env": s["needs"], "notes": s["notes"], "per_min": s["per_min"]})
        con.execute(
            """INSERT INTO source_registry (source_id, name, channel_hint, access_code, licence, commercial_ok,
                   cadence, priority, status, owner, rate_limit, attributes)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT (source_id) DO UPDATE SET name=excluded.name, channel_hint=excluded.channel_hint,
                   access_code=excluded.access_code, licence=excluded.licence, commercial_ok=excluded.commercial_ok,
                   cadence=excluded.cadence, priority=excluded.priority, status=excluded.status,
                   owner=excluded.owner, rate_limit=excluded.rate_limit, attributes=excluded.attributes""",
            [s["source_id"], s["name"], s["channel_hint"], s["access_code"], s["licence"], s["commercial_ok"],
             s["cadence"], s["priority"], s["status"], s["owner"], f"{s['per_min']}/min" if s["per_min"] else None,
             attrs])
