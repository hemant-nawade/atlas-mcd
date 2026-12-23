"""Seed connector: turns the curated India seed list into property hints and curated identity links."""
from __future__ import annotations

from .base import Connector


class SeedConnector(Connector):
    source_id = "seed"

    def collect(self, seeds):
        for s in seeds.rows:
            key = ("seed", s.seed_id)
            payload = s.__dict__
            changed, h, _ = self.state.check(s.seed_id, payload)
            if not changed:
                continue
            ptype = {"programmatic": "ad_system", "social": "yt_channel", "community_creator": "creator",
                     "apps_games": "app", "dooh": "screen"}.get(s.channel, "website")
            if s.channel in ("commerce_fintech", "video_ctv") and not s.domain:
                ptype = "app"
            self.silver.add("property_hint", *key, display_name=s.name, property_type=ptype, channel=s.channel,
                            category=s.category or None, language=None, org_name=None,
                            attributes={"cross_platform": s.cross_platform, **s.extra})
            if s.domain:
                self.silver.add("identity_hint", *key, to_key_type="domain", to_key_value=s.domain,
                                match_key="seed_curated", confidence=1.0)
            if s.ad_system:
                self.silver.add("identity_hint", *key, to_key_type="ad_system", to_key_value=s.ad_system,
                                match_key="seed_curated", confidence=1.0)
            self.state.put(s.seed_id, h, keep_payload=False)
