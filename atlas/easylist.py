"""Layer 2: EasyList ad-resource classifier.

Architecture box "EasyList Ad-Resource Classifier" (Model Stack section 4, Collection, P1).
The EasyList connector downloads EasyList + the India list weekly into bronze and keeps the parsed host rules in
state/shared_easylist.json. This module turns a page's HTML into the set of third-party hosts it loads and says
which of them are ad resources according to those rules.

Only network rules of the form ``||host^`` (optionally followed by a path or options) are used: they cover the
large majority of ad-serving hosts and need no full Adblock Plus engine. Exception rules (``@@``) and cosmetic
rules (``##``) are ignored.
"""
from __future__ import annotations

import re
from urllib.parse import urljoin, urlparse

from .storage import norm_domain, shared_state

HOST_RULE = re.compile(r"^\|\|([a-z0-9.-]+\.[a-z]{2,})(?:\^|/|$)", re.I)
SRC_RE = re.compile(r"""<(?:script|iframe|img|link|source)\b[^>]*?\b(?:src|href)\s*=\s*["']([^"']+)["']""", re.I)
# hosts referenced from inline JS (e.g. "https://securepubads.g.doubleclick.net/tag/js/gpt.js")
INLINE_URL_RE = re.compile(r"""["'](?:https?:)?//([a-z0-9.-]+\.[a-z]{2,})[/"']""", re.I)

LISTS = {
    "easylist": "https://easylist.to/easylist/easylist.txt",
    "indianlist": "https://easylist-downloads.adblockplus.org/indianlist.txt",
}


def parse_rules(text: str) -> set[str]:
    """Host-level blocking rules from an Adblock Plus list."""
    hosts = set()
    for line in text.splitlines():
        line = line.strip()
        if not line or line[0] in "!@[" or "##" in line or "#@#" in line or "#?#" in line:
            continue
        m = HOST_RULE.match(line)
        if not m:
            continue
        opts = line.split("$", 1)[1] if "$" in line else ""
        # rules limited to first-party contexts or specific domains are too narrow for a host list
        if "domain=" in opts or "~third-party" in opts:
            continue
        hosts.add(m.group(1).lower().lstrip("."))
    return hosts


def page_hosts(html: str, base_url: str) -> set[str]:
    """Every host a page loads a resource from (script, iframe, img, link, plus URLs in inline JS)."""
    hosts = set()
    for src in SRC_RE.findall(html):
        if src.startswith(("data:", "javascript:", "#")):
            continue
        h = urlparse(urljoin(base_url, src)).hostname
        if h:
            hosts.add(h.lower())
    for h in INLINE_URL_RE.findall(html):
        hosts.add(h.lower())
    return hosts


class AdResourceClassifier:
    def __init__(self, rules: set[str] | None = None):
        if rules is None:
            rules = set(shared_state("easylist").get("hosts", []))
        self.rules = rules

    @property
    def ready(self) -> bool:
        return bool(self.rules)

    def is_ad_host(self, host: str) -> bool:
        """True when the host or any parent domain is on the list (||example.com^ also blocks a.example.com)."""
        parts = host.lower().split(".")
        return any(".".join(parts[i:]) in self.rules for i in range(len(parts) - 1))

    def classify(self, html: str, base_url: str) -> dict:
        own = norm_domain(base_url) or ""
        hosts = page_hosts(html, base_url)
        third = sorted(h for h in hosts if not (norm_domain(h) or "").endswith(own))
        ad = sorted(h for h in third if self.is_ad_host(h))
        return {"third_party_hosts": len(third), "ad_hosts": ad, "ad_host_count": len(ad),
                "ad_share": round(len(ad) / len(third), 3) if third else 0.0}
