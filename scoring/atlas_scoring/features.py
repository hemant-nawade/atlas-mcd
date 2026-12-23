"""Read schema v1 tables and build one Features object per MPID.

Everything a channel model may use lives in one namespace of NAMED INPUTS:
  attention_metric.metric_name, quality_signal.signal_name, numeric keys in
  media_property.attributes, plus derived inputs (direct_share, tracker_count,
  stack_factor, slots_per_page, viewable_share, days_since_*, category_intent ...).
Each input carries (value, is_measured). See docs/INPUTS.md.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

from . import config as C


@dataclass
class Features:
    mpid: str
    channel: str
    property_type: str
    name: str
    attrs: dict = field(default_factory=dict)
    vals: dict = field(default_factory=dict)   # name -> (float, is_measured)

    def has(self, name: str) -> bool:
        return name in self.vals and self.vals[name][0] is not None

    def v(self, name: str, default=None):
        if self.has(name):
            return self.vals[name][0]
        return default

    def measured(self, name: str) -> bool:
        return self.has(name) and bool(self.vals[name][1])

    def set(self, name: str, value, measured: bool = True):
        if value is not None:
            self.vals[name] = (float(value), bool(measured))


def _loads(s):
    if not s:
        return {}
    try:
        d = json.loads(s)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def load_features(con, now: float | None = None) -> dict[str, Features]:
    now = now or time.time()
    days = lambda ts: max(0.0, (now - ts) / 86400.0)

    feats: dict[str, Features] = {}
    for mpid, ch, ptype, name, attrs in con.execute(
        "SELECT mpid, channel, property_type, display_name, CAST(attributes AS VARCHAR) "
        "FROM media_property WHERE status = 'active'"
    ).fetchall():
        f = Features(mpid, C.normalize_channel(ch), ptype, name, _loads(attrs))
        for k, val in f.attrs.items():                       # numeric attributes = modeled inputs
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                f.set(k, val, False)
        cat = f.attrs.get("category")
        if cat and str(cat).lower() in C.CATEGORY_INTENT:      # unknown category -> no intent value (no default)
            f.set("category_intent", C.CATEGORY_INTENT[str(cat).lower()], False)   # team table = modeled
        feats[mpid] = f

    def latest(table, name_col, extra=""):
        return con.execute(
            f"SELECT mpid, {name_col}, arg_max(value, observed_at), arg_max(is_measured, observed_at) "
            f"FROM {table} WHERE value IS NOT NULL {extra} GROUP BY mpid, {name_col}"
        ).fetchall()

    for mpid, n, val, meas in latest("attention_metric", "metric_name"):
        if mpid in feats:
            feats[mpid].set(n, val, meas)
    for mpid, n, val, meas in latest("quality_signal", "signal_name"):
        if mpid in feats:
            feats[mpid].set(n, val, meas)

    # supply_edge -> direct share, confidential share, seller count, last change
    sup: dict[str, list] = {}
    for mpid, rel, conf, first in con.execute(
        "SELECT mpid, relationship, is_confidential, epoch(first_seen_at) FROM supply_edge"
    ).fetchall():
        sup.setdefault(mpid, []).append((rel, conf, first))

    tech: dict[str, list] = {}
    for mpid, cat, nm in con.execute("SELECT mpid, category, tech_name FROM tech_signal").fetchall():
        tech.setdefault(mpid, []).append((cat, nm))

    surf: dict[str, list] = {}
    for mpid, st, pt, dev, pos in con.execute(
        "SELECT mpid, surface_type, page_type, device, position FROM ad_surface"
    ).fetchall():
        surf.setdefault(mpid, []).append((st, pt, dev, pos))

    adv = dict(con.execute(
        "SELECT mpid, count(*) FROM advertiser_observation WHERE mpid IS NOT NULL GROUP BY mpid").fetchall())

    ph = ",".join("'%s'" % x for x in C.CONTENT_CHANGE_FIELDS)
    change = dict(con.execute(
        f"SELECT mpid, epoch(max(valid_from)) FROM observation WHERE mpid IS NOT NULL "
        f"AND field IN ({ph}) GROUP BY mpid").fetchall())
    seen = dict(con.execute(
        "SELECT mpid, epoch(max(observed_at)) FROM observation WHERE mpid IS NOT NULL GROUP BY mpid").fetchall())
    for mpid, ts in con.execute(
        "SELECT mpid, epoch(max(observed_at)) FROM attention_metric GROUP BY mpid").fetchall():
        seen[mpid] = max(seen.get(mpid, 0), ts)

    for mpid, f in feats.items():
        rows = sup.get(mpid, [])
        if rows:
            d = sum(1 for r in rows if r[0] == "DIRECT")
            r_ = sum(1 for r in rows if r[0] == "RESELLER")
            if d + r_:
                f.set("direct_share", d / (d + r_), True)
            conf_share = sum(1 for r in rows if r[1]) / len(rows)
            f.set("confidential_share", conf_share, True)
            f.set("seller_count", len(rows), True)
            if not f.has("ads_txt_hygiene"):                 # derived fallback, modeled
                f.set("ads_txt_hygiene", 1.0 - conf_share, False)
            f.set("days_since_supply_change", days(max(r[2] for r in rows)), True)

        trows = tech.get(mpid, [])
        if trows:
            f.set("tracker_count", sum(1 for c, _ in trows if c in C.TRACKER_CATEGORIES), True)
        if trows:
            f.set("ad_stack_present", 1.0 if any(c in C.STACK_CATEGORIES for c, _ in trows) else 0.0, True)

        srows = surf.get(mpid, [])
        if srows:
            pages = {(pt, dev) for _, pt, dev, _ in srows}
            f.set("slots_per_page", len(srows) / max(1, len(pages)), True)
            known = [C.VIEWABLE_WEIGHT[p] for *_, p in srows if p in C.VIEWABLE_WEIGHT]
            if known:                                          # unknown positions are skipped, not guessed
                f.set("viewable_share", sum(known) / len(known), False)

        f.set("adv_obs_count", adv.get(mpid, 0), True)
        if mpid in change:
            f.set("days_since_content_change", days(change[mpid]), True)
        if mpid in seen:
            f.set("days_since_observed", days(seen[mpid]), True)
    return feats
