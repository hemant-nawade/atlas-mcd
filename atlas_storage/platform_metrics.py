"""Task 2 – website / iOS / Android metrics kept apart inside one MPID.

Rule (from the V1 allocation): one property = one MPID. Its website, iOS app
and Android app are identifiers of that same MPID, and every metric row
carries a `platform` so the numbers never mix.

    examplenews.in            -> mp_001, platform web
    com.examplenews.ios       -> mp_001, platform ios
    com.examplenews.android   -> mp_001, platform android
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

PLATFORM_BY_KEY = {
    "domain": "web",
    "ios_bundle_id": "ios",
    "app_store_id": "ios",
    "android_package": "android",
}


def platform_for(key_type: str) -> str:
    return PLATFORM_BY_KEY.get(key_type, "other")


def add_metric(con, mpid: str, key_type: str, metric_name: str, value: float,
               unit: str, is_measured: bool, source_id: str,
               observed_at: datetime | None = None) -> str:
    """Insert one attention_metric row with the right platform."""
    metric_id = f"am_{uuid.uuid4().hex[:12]}"
    con.execute(
        """INSERT INTO attention_metric
           (metric_id, mpid, metric_name, value, unit, platform, is_measured,
            source_id, observed_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        [metric_id, mpid, metric_name, value, unit, platform_for(key_type),
         is_measured, source_id, observed_at or datetime.now(timezone.utc)],
    )
    return metric_id


def metrics_by_platform(con, mpid: str) -> dict:
    """{'web': {'tranco_rank': (8421, 'rank')}, 'ios': {...}, 'android': {...}}"""
    rows = con.execute(
        """SELECT platform, metric_name, latest_value, unit
           FROM property_metrics_by_platform WHERE mpid = ?
           ORDER BY platform, metric_name""",
        [mpid],
    ).fetchall()
    out: dict = {}
    for platform, name, value, unit in rows:
        out.setdefault(platform, {})[name] = (value, unit)
    return out
