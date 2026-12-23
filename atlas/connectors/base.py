"""Connector base class. A connector = one source, its own schedule, its own rate limit.

Subclasses implement `collect(seeds)` and write rows through `self.silver` / `self.bronze` / `self.state`.
`run()` handles the call log, the stop-for-the-day rule and flushing Silver.
"""
from __future__ import annotations

import json
import time
import traceback

from .. import registry, settings
from ..http import HttpClient, SourceStopped
from ..storage import Bronze, Silver, State, iso, now_utc


class MissingSecret(RuntimeError):
    pass


class Connector:
    source_id: str = ""
    max_retries: int = 4
    timeout: float = 30
    workers: int = 1           # >1 = visit many different websites in parallel (per-site rate limit applies)

    def __init__(self, session=None, limit: int | None = None):
        meta = registry.get(self.source_id)
        self.meta = meta
        self.limit = limit
        self.run_id = now_utc().strftime("%Y%m%dT%H%M%SZ")
        self.http = HttpClient(self.source_id, per_minute=meta["per_min"] or 60, session=session,
                               max_retries=self.max_retries, timeout=self.timeout,
                               per_host=self.workers > 1, retry_errors=self.workers <= 1)
        self.bronze = Bronze(self.source_id)
        self.silver = Silver(self.source_id, self.run_id, meta["licence"], meta["commercial_ok"])
        self.state = State(self.source_id)
        self.notes: list[str] = []

    # -------------------------------------------------------------- helpers
    def need(self, *names: str) -> list[str]:
        vals = [settings.secret(n) for n in names]
        missing = [n for n, v in zip(names, vals) if not v]
        if missing:
            raise MissingSecret(f"{self.source_id}: set {', '.join(missing)} in .env (see .env.example)")
        return vals

    def log_fetch(self, kt, kv, status, http_status=None, content_hash=None, changed=None, detail=None):
        self.silver.add("fetch_log", kt, kv, status=status, http_status=http_status,
                        content_hash=content_hash, changed=changed, detail=detail)

    def parallel(self, fn, items):
        items = list(items)
        if self.workers <= 1:
            for x in items:
                fn(x)
            return
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(self.workers) as ex:
            for _ in ex.map(fn, items):
                pass

    def take(self, items):
        return items[: self.limit] if self.limit else items

    # -------------------------------------------------------------- run
    def collect(self, seeds) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    def run(self, seeds) -> dict:
        started = time.time()
        status, error = "ok", None
        try:
            self.collect(seeds)
        except SourceStopped as e:
            status, error = "stopped_403", str(e)
        except MissingSecret as e:
            status, error = "missing_secret", str(e)
        except Exception as e:  # keep the other connectors running
            status, error = "error", f"{type(e).__name__}: {e}"
            self.notes.append(traceback.format_exc(limit=3))
        if self.http.blocked_hosts and status == "ok":
            status = "ok_some_blocked"
            error = (f"{len(self.http.blocked_hosts)} host(s) refused us (403/429) and were skipped today: "
                     + ", ".join(sorted(self.http.blocked_hosts)[:8]))
        if status in ("ok", "ok_some_blocked") and self.http.stats["calls"] and not self.http.stats["ok"]:
            status, error = "all_requests_failed", "every request failed: check internet / proxy / API key"
        self.state.save()
        rows = self.silver.counts()
        files = self.silver.flush()
        summary = {"source_id": self.source_id, "run_id": self.run_id, "status": status, "error": error,
                   "seconds": round(time.time() - started, 1), "rows": rows, "files": len(files),
                   **self.http.stats, "finished_at": iso()}
        settings.LOGS.mkdir(parents=True, exist_ok=True)
        with open(settings.LOGS / "calls.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps(summary) + "\n")
        return summary
