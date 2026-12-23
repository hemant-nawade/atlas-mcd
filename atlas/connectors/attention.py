"""Attention signals: Wikimedia pageviews and GDELT news mentions (India sources)."""
from __future__ import annotations

from datetime import timedelta
from urllib.parse import quote

from ..storage import now_utc
from .base import Connector


class WikimediaConnector(Connector):
    source_id = "wikimedia"

    def collect(self, seeds):
        end = now_utc() - timedelta(days=1)
        start = end - timedelta(days=29)
        for s in self.take(seeds.named()):
            title = (s.wiki_title or s.name).replace(" ", "_")
            url = ("https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/en.wikipedia/all-access/user/"
                   f"{quote(title, safe='')}/daily/{start:%Y%m%d}/{end:%Y%m%d}")
            r = self.http.get(url)
            if r is None or r.status_code != 200:
                self.log_fetch("seed", s.seed_id, "no_article" if r is not None else "request_failed",
                               getattr(r, "status_code", None), detail=title)
                continue
            total = sum(i.get("views", 0) for i in r.json().get("items", []))
            changed, h, _ = self.state.check(s.seed_id, {"v": total, "end": f"{end:%Y%m%d}"})
            if not changed:
                continue
            self.silver.metric("seed", s.seed_id, "wiki_pageviews_30d", total, "count",
                               period_start=f"{start:%Y-%m-%d}", period_end=f"{end:%Y-%m-%d}")
            self.state.put(s.seed_id, h, keep_payload=False)


class GdeltConnector(Connector):
    """Mentions in Indian news over 7 days. Generic names (e.g. 'Moj') can over-count: read with care.
    GDELT allows about 1 request per 5 seconds per IP and answers 429 (or HTTP 200 with a plain-text "Please limit
    requests") when pushed. Requests are 10 s apart; a rate-limited name waits 30 s / 60 s and retries; five
    rate-limited names in a row stop GDELT for today. Max 150 names per run (cross-platform first), weekly."""
    source_id = "gdelt"
    max_retries = 0
    cap = 150

    def collect(self, seeds):
        import time

        named = sorted(seeds.named(), key=lambda s: (not s.cross_platform, s.channel in ("dooh", "programmatic")))
        self.http.min_interval = max(self.http.min_interval, 10.0)   # GDELT: >= 5 s apart, per IP
        limited_in_a_row = 0
        for s in self.take(named[: self.cap]):
            q = f'"{s.name}" sourcecountry:IN'
            data, status = None, None
            for attempt in range(3):
                r = self.http.get("https://api.gdeltproject.org/api/v2/doc/doc",
                                  params={"query": q, "mode": "timelinevolraw", "timespan": "7d", "format": "json"},
                                  ok_status=(200, 429), timeout=60)
                status = getattr(r, "status_code", None)
                body = (r.text or "")[:200] if r is not None else ""
                limited = status == 429 or "limit requests" in body.lower()
                if not limited:
                    break
                if attempt < 2:
                    time.sleep(30 * (attempt + 1))  # GDELT keeps a penalty window after bursts
            if r is not None and status == 200 and not limited:
                try:
                    data = r.json()                 # {} is a valid answer: zero mentions
                except ValueError:                  # plain-text error on a bad query
                    data = None
            if limited:
                limited_in_a_row += 1
                self.log_fetch("seed", s.seed_id, "rate_limited", status)
                if limited_in_a_row >= 5:
                    self.http.blocked_hosts.add("api.gdeltproject.org")
                    self.notes.append("GDELT kept rate-limiting: stopped for today")
                    return
                continue
            limited_in_a_row = 0
            if data is None:
                self.log_fetch("seed", s.seed_id, "no_data", status, detail=body[:120] or None)
                continue
            self.log_fetch("seed", s.seed_id, "success", status)
            total = sum(p.get("value", 0) for ser in data.get("timeline", []) for p in ser.get("data", []))
            changed, h, _ = self.state.check(s.seed_id, {"v": total, "d": f"{now_utc():%Y%m%d}"})
            if not changed:
                continue
            self.silver.metric("seed", s.seed_id, "news_mentions_7d", total, "articles",
                               period_start=f"{now_utc() - timedelta(days=7):%Y-%m-%d}",
                               period_end=f"{now_utc():%Y-%m-%d}")
            self.state.put(s.seed_id, h, keep_payload=False)
