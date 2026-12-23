"""Shared HTTP client used by every connector.

Rules from the API Guide, section 2:
- every request sends a User-Agent naming Atlas/MCD with a contact email
- a per-source rate limiter set a little under the platform limit
- retry with backoff on 429 and 5xx; after repeated 403 (or 429) from a host, stop calling THAT host for today
  (a crawler visiting 300 websites must not stop because 3 of them sit behind a bot wall)
- count calls, failures and bytes so a dead connector is visible the same day
- web pages (not APIs, not ads.txt files) are checked against robots.txt
"""
from __future__ import annotations

import random
import threading
import time
import urllib.robotparser
from urllib.parse import urlparse

import requests

from . import settings


class SourceStopped(RuntimeError):
    """Raised after repeated 403s: the connector must stop for today."""


class HttpClient:
    def __init__(self, source_id: str, per_minute: float = 60, max_retries: int = 4,
                 timeout: float = 30, stop_after_403: int = 3, session: requests.Session | None = None,
                 per_host: bool = False, retry_errors: bool = True):
        self.source_id = source_id
        self.min_interval = 60.0 / max(per_minute, 0.01) * 1.1   # 10% under the limit
        self.max_retries = max_retries
        self.timeout = timeout
        self.stop_after_403 = stop_after_403
        self.per_host = per_host            # crawlers visiting many sites: space requests per site, not globally
        self.retry_errors = retry_errors    # False: a site that does not answer is not retried (dead / firewalled)
        self._last_host: dict[str, float] = {}
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": settings.USER_AGENT})
        self._last = 0.0
        self._lock = threading.Lock()
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self.stats = {"calls": 0, "ok": 0, "failed": 0, "http_403": 0, "http_404": 0,
                      "http_429": 0, "bytes": 0, "robots_blocked": 0, "host_blocked": 0,
                      "not_modified": 0}
        self._403: dict[str, int] = {}
        self._429: dict[str, int] = {}
        self.blocked_hosts: set[str] = set()

    # ---------------------------------------------------------------- helpers
    def _wait(self, host: str = ""):
        if self.per_host:
            with self._lock:
                last = self._last_host.get(host, 0.0)
                start = max(time.monotonic(), last + self.min_interval)
                self._last_host[host] = start
            delay = start - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            return
        with self._lock:
            gap = time.monotonic() - self._last
            if gap < self.min_interval:
                time.sleep(self.min_interval - gap)
            self._last = time.monotonic()

    def allowed_by_robots(self, url: str) -> bool:
        host = urlparse(url)
        base = f"{host.scheme}://{host.netloc}"
        if base not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = self.session.get(base + "/robots.txt", timeout=self.timeout)
                if r.status_code >= 400:
                    rp = None                      # no robots.txt -> allowed
                else:
                    rp.parse(r.text.splitlines())
            except requests.RequestException:
                rp = None
            self._robots[base] = rp
        rp = self._robots[base]
        return True if rp is None else rp.can_fetch(settings.USER_AGENT, url)

    # ---------------------------------------------------------------- request
    def request(self, method: str, url: str, *, check_robots: bool = False, ok_status=(200,),
                **kw) -> requests.Response | None:
        """Returns the response for ok_status or 404/410 (caller decides), None after giving up."""
        host = urlparse(url).netloc.lower()
        if host in self.blocked_hosts:
            self.stats["host_blocked"] += 1
            return None
        if check_robots and not self.allowed_by_robots(url):
            self.stats["robots_blocked"] += 1
            return None
        kw.setdefault("timeout", self.timeout)
        for attempt in range(self.max_retries + 1):
            self._wait(host)
            self.stats["calls"] += 1
            try:
                r = self.session.request(method, url, **kw)
            except requests.RequestException:
                self.stats["failed"] += 1
                if attempt == self.max_retries or not self.retry_errors:
                    return None
                time.sleep(min(60, 2 ** attempt + random.random()))
                continue
            if not kw.get("stream"):
                self.stats["bytes"] += len(r.content or b"")
            if r.status_code in ok_status:
                self.stats["ok"] += 1
                self._403[host] = self._429[host] = 0
                return r
            if r.status_code in (404, 410):
                self.stats["http_404"] += 1
                return r
            if r.status_code == 403:
                self.stats["http_403"] += 1
                self._403[host] = self._403.get(host, 0) + 1
                if self._403[host] >= self.stop_after_403:
                    self.blocked_hosts.add(host)
                return r
            if r.status_code == 429 or r.status_code >= 500:
                if r.status_code == 429:
                    self.stats["http_429"] += 1
                    self._429[host] = self._429.get(host, 0) + 1
                    if self._429[host] >= 5:          # the platform keeps saying "too many": stop for today
                        self.blocked_hosts.add(host)
                        return r
                self.stats["failed"] += 1
                if attempt == self.max_retries:
                    return r
                retry_after = r.headers.get("Retry-After")
                wait = float(retry_after) if retry_after and retry_after.isdigit() else 2 ** (attempt + 1)
                time.sleep(min(120, wait + random.random()))
                continue
            self.stats["failed"] += 1
            return r
        return None

    def get(self, url, **kw):
        return self.request("GET", url, **kw)

    # ---- V1: conditional downloads for big files (Tranco list, sellers.json, F-Droid index) -------------------
    _VLOCK = threading.Lock()

    def get_if_changed(self, url, **kw):
        """GET with If-None-Match / If-Modified-Since from the last successful download.
        Returns the response; status 304 means "same file as last time" (nothing downloaded).
        Call commit_validators(url, response) only after the file was processed, so a crash re-downloads."""
        from .storage import shared_state

        v = shared_state("http_validators").get(url, {})
        headers = dict(kw.pop("headers", None) or {})
        if v.get("etag"):
            headers["If-None-Match"] = v["etag"]
        if v.get("last_modified"):
            headers["If-Modified-Since"] = v["last_modified"]
        r = self.request("GET", url, headers=headers, ok_status=(200, 304), **kw)
        if r is not None and r.status_code == 304:
            self.stats["not_modified"] += 1
        return r

    def commit_validators(self, url, r):
        from .storage import save_shared_state, shared_state

        if r is None or r.status_code != 200:
            return
        etag, lm = r.headers.get("ETag"), r.headers.get("Last-Modified")
        if not (etag or lm):
            return
        with self._VLOCK:
            data = shared_state("http_validators")
            data[url] = {"etag": etag, "last_modified": lm}
            save_shared_state("http_validators", data)

    def post(self, url, **kw):
        return self.request("POST", url, **kw)
