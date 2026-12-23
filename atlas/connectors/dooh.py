"""DOOH and offline venues from OpenStreetMap.

PROTOTYPE: uses the public Overpass API with a few small queries. The API Guide says not to use public Overpass
for production: production = download https://download.geofabrik.de/asia/india-latest.osm.pbf monthly and filter
with `osmium tags-filter india-latest.osm.pbf nwr/shop=mall nwr/amenity=cinema nwr/public_transport -o venues.osm.pbf`.
Data © OpenStreetMap contributors, ODbL: attribution required in the frontend.
"""
from __future__ import annotations

from .base import Connector

CITIES = ["Mumbai", "Delhi", "Bengaluru", "Hyderabad", "Chennai", "Pune", "Kolkata"]
KINDS = [("mall", 'nwr["shop"="mall"]["name"]', "mall"),
         ("cinema", 'nwr["amenity"="cinema"]["name"]', "entertainment"),
         ("metro_station", 'nwr["station"="subway"]["name"]', "transit")]


class OsmConnector(Connector):
    source_id = "osm"
    max_retries = 2
    timeout = 120
    per_kind = 3   # 7 cities x 3 kinds x 3 = 63 venues

    def collect(self, seeds):
        for city in self.take(CITIES):
            parts = "".join(f"{sel}(area.a);" for _, sel, _ in KINDS)
            q = (f'[out:json][timeout:90];area["name"="{city}"]["boundary"="administrative"]->.a;'
                 f"({parts});out center meta 200;")
            r = self.http.post("https://overpass-api.de/api/interpreter", data={"data": q}, timeout=120)
            if r is None or r.status_code != 200:
                self.log_fetch("source", f"osm:{city}", "http_error", getattr(r, "status_code", None))
                continue
            bpath = self.bronze.save(f"overpass_{city}", r.content, "json")
            picked: dict[str, int] = {}
            for el in r.json().get("elements", []):
                tags = el.get("tags", {})
                kind = next((k for k, _, _ in KINDS if (
                    (k == "mall" and tags.get("shop") == "mall") or (k == "cinema" and tags.get("amenity") == "cinema")
                    or (k == "metro_station" and tags.get("station") == "subway"))), None)
                if not kind or picked.get(kind, 0) >= self.per_kind:
                    continue
                picked[kind] = picked.get(kind, 0) + 1
                cat = dict((k, c) for k, _, c in KINDS)[kind]
                oid = f"{el['type']}/{el['id']}"
                lat = el.get("lat") or (el.get("center") or {}).get("lat")
                lon = el.get("lon") or (el.get("center") or {}).get("lon")
                k = ("osm_id", oid)
                payload = {"name": tags.get("name"), "v": el.get("version")}
                changed, h, prev = self.state.check(oid, payload)
                if not changed:
                    continue
                self.silver.add("property_hint", *k, display_name=f"{tags.get('name')} ({city})",
                                property_type="screen_venue", channel="dooh", category=cat, language=None,
                                org_name=tags.get("operator") or tags.get("brand"),
                                attributes={"city": city, "lat": lat, "lon": lon, "kind": kind,
                                            "openooh_hint": {"mall": "retail.malls", "cinema": "entertainment.movie_theaters",
                                                             "metro_station": "transit.train_stations"}[kind],
                                            "attribution": "© OpenStreetMap contributors"})
                self.silver.obs(*k, "venue_kind", kind, bronze_path=bpath)
                if el.get("timestamp"):
                    self.silver.obs(*k, "venue_updated", el["timestamp"], valid_from=el["timestamp"], bronze_path=bpath)
                self.state.put(oid, h, keep_payload=False)
