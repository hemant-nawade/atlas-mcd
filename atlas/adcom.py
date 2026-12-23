"""Layer 3: OpenRTB 2.x / AdCOM 1.0 export of an Atlas property.

The architecture says the storage layer speaks "OpenRTB 2.x + AdCOM". Internally Atlas keeps schema v1; this
module is the mapping out, so a DSP / SSP / deal desk receives each property as a standard AdCOM distribution
channel object (Site, App or Publisher for an ad system) with Atlas scores under `ext.atlas`.

Category codes are not invented: `cat` is filled only when the seed carries an IAB code (cattax 7 = IAB Content
Taxonomy 3.0). Until the IAB classifier from the Model Stack is trained, the plain Atlas category is in ext.
"""
from __future__ import annotations

import json

from . import context

CATTAX_IAB_CT3 = 7      # AdCOM List: Category Taxonomies, 7 = IAB Tech Lab Content Taxonomy 3.0


def _ids(identifiers: list[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for x in identifiers:
        kt, _, kv = x.partition(":")
        out.setdefault(kt, []).append(kv)
    return out


def property_object(con, mpid: str) -> dict | None:
    f = context.facts(con, mpid)
    if not f:
        return None
    attrs_row = con.execute("SELECT CAST(attributes AS VARCHAR) FROM media_property WHERE mpid=?", [mpid]).fetchone()
    attrs = json.loads(attrs_row[0]) if attrs_row and attrs_row[0] else {}
    ids = _ids(f["identifiers"])
    ext = {"atlas": {"mpid": mpid, "channel": f["channel"], "category": f["category"], "scores": f["scores"],
                     "index": f["index"], "confidence": f["confidence"], "model_version": f["model_version"],
                     "snapshot_id": f["snapshot_id"], "week": f["week"],
                     "sellers": {"lines": f["seller_count"], "direct": f["direct_sellers"],
                                 "ad_systems": f["ad_systems"]}}}
    cat = {}
    if attrs.get("iab_ct3"):
        cat = {"cat": [str(c) for c in str(attrs["iab_ct3"]).split("|")], "cattax": CATTAX_IAB_CT3}
    lang = (f["text"].get("content_language") or "").split("_")[0] or None
    obj = {}
    pub = lambda domain: {"id": mpid, "name": f["name"], **({"domain": domain} if domain else {})}
    content = {"language": lang} if lang else None
    if ids.get("ad_system"):
        obj["publisher"] = {"id": mpid, "name": f["name"], "domain": ids["ad_system"][0], "ext": ext}
    domain = (ids.get("domain") or [None])[0]
    if domain:   # a cross-platform property is exported as both a Site and an App (same MPID, same scores)
        obj["site"] = {"id": mpid, "name": f["name"], "domain": domain, **cat, "page": f"https://{domain}/",
                       "pub": pub(domain), "content": content, "ext": ext}
    if ids.get("ios_bundle_id") or ids.get("app_store_id") or ids.get("android_package"):
        bundle = (ids.get("android_package") or ids.get("ios_bundle_id") or ids.get("app_store_id"))[0]
        obj["app"] = {"id": mpid, "name": f["name"], "bundle": bundle, **cat,
                      "storeurl": (f"https://apps.apple.com/in/app/id{ids['app_store_id'][0]}"
                                   if ids.get("app_store_id") else None),
                      "pub": pub(domain), "content": content, "ext": ext}
    if not obj:  # YouTube channel, podcast, venue: no AdCOM distribution channel type; keep the Atlas facts
        obj["publisher"] = {"id": mpid, "name": f["name"], "ext": ext}
    for v in obj.values():   # drop empty optional fields, as AdCOM recommends omitting rather than null
        for k in [k for k, x in v.items() if x is None]:
            del v[k]
    primary = "app" if f["channel"] in ("apps_games",) and "app" in obj else next(iter(
        k for k in ("site", "app", "publisher") if k in obj))
    return {"spec": "AdCOM 1.0 (OpenRTB 3.0 layer 4; fields compatible with OpenRTB 2.6 site/app)",
            "primary": primary, **obj}
