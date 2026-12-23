"""India seed list + properties discovered by connectors (Tranco .in domains, Twitch, Podcast Index, OSM).

seeds/india_seed.csv columns:
seed_id, channel, name, category, domain, app_name, yt_handle, wiki_title, podcast_term, twitch_login,
ad_system, cross_platform, verified
Edit the CSV freely; seed_id must stay stable (it anchors the MPID).
"""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path

from . import settings
from .storage import norm_domain, shared_state


@dataclass
class Seed:
    seed_id: str
    channel: str
    name: str
    category: str = ""
    domain: str | None = None
    app_name: str | None = None
    yt_handle: str | None = None
    wiki_title: str | None = None
    podcast_term: str | None = None
    twitch_login: str | None = None
    ad_system: str | None = None
    cross_platform: bool = False
    extra: dict = field(default_factory=dict)


class Seeds:
    def __init__(self, rows: list[Seed]):
        self.rows = rows

    @classmethod
    def load(cls, path: Path | None = None, include_discovered: bool = True) -> "Seeds":
        p = Path(path or settings.SEEDS)
        rows = []
        with open(p, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                if not r.get("seed_id") or r["seed_id"].startswith("#"):
                    continue
                rows.append(Seed(
                    seed_id=r["seed_id"].strip(), channel=r["channel"].strip(), name=r["name"].strip(),
                    category=(r.get("category") or "").strip(), domain=norm_domain(r.get("domain")),
                    app_name=(r.get("app_name") or "").strip() or None,
                    yt_handle=(r.get("yt_handle") or "").strip() or None,
                    wiki_title=(r.get("wiki_title") or "").strip() or None,
                    podcast_term=(r.get("podcast_term") or "").strip() or None,
                    twitch_login=(r.get("twitch_login") or "").strip().lower() or None,
                    ad_system=norm_domain(r.get("ad_system")),
                    cross_platform=(r.get("cross_platform") or "").strip().lower() in ("yes", "true", "1")))
        if include_discovered:
            known = {s.domain for s in rows if s.domain}
            for d, info in shared_state("discovered_domains").items():
                if d not in known:
                    rows.append(Seed(seed_id=f"tranco:{d}", channel="open_web", name=d,
                                     category=info.get("category", ""), domain=d, extra={"discovered": "tranco"}))
        return cls(rows)

    # ---------------------------------------------------------------- views
    def with_domain(self, channels=None):
        return [s for s in self.rows if s.domain and (channels is None or s.channel in channels)]

    def web_domains(self):
        """Every domain we should check (ads.txt, homepage, Tranco, CrUX...) regardless of channel."""
        return self.with_domain()

    def apps(self):
        return [s for s in self.rows if s.app_name]

    def youtube(self):
        return [s for s in self.rows if s.yt_handle]

    def podcasts(self):
        return [s for s in self.rows if s.podcast_term]

    def twitch(self):
        return [s for s in self.rows if s.twitch_login]

    def ad_systems(self):
        return [s for s in self.rows if s.ad_system]

    def named(self):
        return [s for s in self.rows if not s.extra.get("discovered")]
