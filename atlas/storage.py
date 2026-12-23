"""Bronze (raw files, unchanged), Silver (normalized Parquet keyed by identity), and the change-detection state.

Silver is the handoff line between Group A and Group B: every silver row carries an identity key
(key_type, key_value) instead of an MPID. Group B's loader resolves MPIDs.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import settings

# ------------------------------------------------------------------ silver tables (schema v1 aligned)
COMMON = ["key_type", "key_value", "source_id", "observed_at"]
SILVER_COLUMNS = {
    "observation": COMMON + ["field", "value_num", "value_text", "value_json", "unit", "is_measured",
                             "valid_from", "content_hash", "bronze_path", "request_cost", "licence",
                             "commercial_ok"],
    "attention_metric": COMMON + ["metric_name", "value", "unit", "is_measured", "period_start", "period_end"],
    "quality_signal": COMMON + ["signal_name", "value", "label", "unit", "is_measured", "model_version"],
    "supply_edge": COMMON + ["ad_system_domain", "seller_id", "relationship", "cert_authority_id",
                             "source_file", "line_no"],
    "seller_info": COMMON + ["ad_system_domain", "seller_id", "seller_name", "seller_type",
                             "seller_domain", "is_confidential"],
    "tech_signal": COMMON + ["tech_name", "category", "version", "is_measured", "attributes"],
    "ad_surface": COMMON + ["surface_type", "page_type", "device", "width_px", "height_px", "position",
                            "is_measured", "model_version", "attributes"],
    "advertiser_observation": COMMON + ["advertiser_name", "advertiser_ext_id", "creative_id", "format",
                                        "first_shown", "last_shown", "region", "attributes"],
    "property_hint": COMMON + ["display_name", "property_type", "channel", "category", "language",
                               "org_name", "attributes"],
    "identity_hint": COMMON + ["to_key_type", "to_key_value", "match_key", "confidence"],
    "fetch_log": COMMON + ["status", "http_status", "content_hash", "changed", "detail"],
}
JSON_COLS = {"value_json", "attributes"}


CLOCK: datetime | None = None   # set only by the offline demo / tests to simulate past weeks


def now_utc() -> datetime:
    return (CLOCK or datetime.now(timezone.utc)).replace(microsecond=0)


def iso(dt: datetime | None = None) -> str:
    return (dt or now_utc()).isoformat()


def sha(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def norm_domain(value: str | None) -> str | None:
    if not value:
        return None
    v = value.strip().lower()
    v = re.sub(r"^[a-z]+://", "", v).split("/")[0].split("?")[0].split(":")[0]
    return v[4:] if v.startswith("www.") else v or None


def safe_name(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s)[:120]


class Bronze:
    def __init__(self, source_id: str, base: Path | None = None):
        self.base = (base or settings.BRONZE) / source_id
        self.source_id = source_id

    def save(self, key: str, content: bytes, ext: str = "raw", compress: bool | None = None) -> str:
        """Saves the raw bytes exactly as received (gzip-wrapped when large). Returns the path."""
        day = now_utc().strftime("%Y-%m-%d")
        d = self.base / day
        d.mkdir(parents=True, exist_ok=True)
        compress = len(content) > 200_000 if compress is None else compress
        name = f"{safe_name(key)}__{sha(content)[:12]}.{ext}" + (".gz" if compress else "")
        p = d / name
        if not p.exists():
            p.write_bytes(gzip.compress(content) if compress else content)
        return str(p.relative_to(settings.DATA)) if p.is_relative_to(settings.DATA) else str(p)

    def path_for(self, key: str, ext: str) -> Path:
        day = now_utc().strftime("%Y-%m-%d")
        d = self.base / day
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{safe_name(key)}.{ext}"


class Silver:
    """Collects normalized rows during a run, then writes one Parquet file per table."""

    def __init__(self, source_id: str, run_id: str, licence: str | None, commercial_ok: bool):
        self.source_id = source_id
        self.run_id = run_id
        self.licence = licence
        self.commercial_ok = commercial_ok
        self.rows: dict[str, list[dict]] = {t: [] for t in SILVER_COLUMNS}

    def add(self, table: str, key_type: str, key_value: str, **fields):
        cols = SILVER_COLUMNS[table]
        unknown = set(fields) - set(cols)
        if unknown:
            raise KeyError(f"{table}: unknown columns {unknown}")
        row = {c: None for c in cols}
        row.update(key_type=key_type, key_value=str(key_value), source_id=self.source_id,
                   observed_at=fields.pop("observed_at", None) or iso())
        row.update(fields)
        for c in JSON_COLS & set(cols):
            if row[c] is not None and not isinstance(row[c], str):
                row[c] = json.dumps(row[c], ensure_ascii=False, default=str)
        if table == "observation":
            row.setdefault("licence", self.licence)
            row["licence"] = row["licence"] or self.licence
            row["commercial_ok"] = self.commercial_ok if row["commercial_ok"] is None else row["commercial_ok"]
            row["valid_from"] = row["valid_from"] or row["observed_at"]
            if not row["content_hash"]:
                row["content_hash"] = sha(json.dumps([row["field"], row["value_num"], row["value_text"],
                                                      row["value_json"]], default=str))
        self.rows[table].append(row)

    # convenience wrappers -------------------------------------------------------
    def metric(self, kt, kv, name, value, unit, measured=True, **kw):
        if value is None:
            return
        self.add("attention_metric", kt, kv, metric_name=name, value=float(value), unit=unit,
                 is_measured=measured, **kw)

    def quality(self, kt, kv, name, value, unit, measured=True, label=None, model_version=None):
        if value is None and label is None:
            return
        self.add("quality_signal", kt, kv, signal_name=name, value=None if value is None else float(value),
                 label=label, unit=unit, is_measured=measured, model_version=model_version)

    def obs(self, kt, kv, field, value=None, unit=None, measured=True, valid_from=None, bronze_path=None,
            content_hash=None):
        num = txt = js = None
        if isinstance(value, bool):
            txt = str(value).lower()
        elif isinstance(value, (int, float)):
            num = float(value)
        elif isinstance(value, (dict, list)):
            js = value
        elif value is not None:
            txt = str(value)
        self.add("observation", kt, kv, field=field, value_num=num, value_text=txt, value_json=js, unit=unit,
                 is_measured=measured, valid_from=valid_from, bronze_path=bronze_path, content_hash=content_hash)

    def counts(self) -> dict:
        return {t: len(r) for t, r in self.rows.items() if r}

    def flush(self) -> list[str]:
        day = now_utc().strftime("%Y-%m-%d")
        out = []
        for table, rows in self.rows.items():
            if not rows:
                continue
            d = settings.SILVER / table / self.source_id / day
            d.mkdir(parents=True, exist_ok=True)
            p = d / f"{self.run_id}.parquet"
            df = pd.DataFrame(rows, columns=SILVER_COLUMNS[table])
            for c in df.columns:  # keep types stable for DuckDB
                if c in ("value", "value_num", "request_cost", "confidence"):
                    df[c] = pd.to_numeric(df[c], errors="coerce").astype("float64")
                elif c in ("width_px", "height_px", "http_status", "line_no"):
                    df[c] = pd.to_numeric(df[c], errors="coerce").astype("Int64")
                elif c in ("is_measured", "commercial_ok", "changed", "is_confidential"):
                    df[c] = df[c].astype("boolean")
                else:
                    df[c] = df[c].astype("string")
            df.to_parquet(p, index=False)
            out.append(str(p))
        self.rows = {t: [] for t in SILVER_COLUMNS}
        return out


def read_json(path: Path):
    raw = path.read_bytes()
    for enc in ("utf-8", "cp1252", "latin-1"):
        try:
            return json.loads(raw.decode(enc))
        except (UnicodeDecodeError, ValueError):
            continue
    return {}


class State:
    """Per-source change-detection state: entity -> {hash, payload}. Only changed entities produce rows."""

    def __init__(self, source_id: str):
        self.path = settings.STATE / f"{source_id}.json"
        self.data = read_json(self.path) if self.path.exists() else {}

    def previous(self, entity: str):
        return self.data.get(entity)

    def check(self, entity: str, payload) -> tuple[bool, str, dict | None]:
        """Returns (changed, new_hash, previous_record)."""
        h = sha(json.dumps(payload, sort_keys=True, default=str))
        prev = self.data.get(entity)
        return (prev is None or prev.get("hash") != h), h, prev

    def put(self, entity: str, h: str, payload=None, keep_payload: bool = True):
        self.data[entity] = {"hash": h, "at": iso(), **({"payload": payload} if keep_payload else {})}

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, default=str), encoding="utf-8")
        tmp.replace(self.path)


def shared_state(name: str) -> dict:
    p = settings.STATE / f"shared_{name}.json"
    return read_json(p) if p.exists() else {}


def save_shared_state(name: str, data: dict):
    p = settings.STATE / f"shared_{name}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, ensure_ascii=False, default=str), encoding="utf-8")
