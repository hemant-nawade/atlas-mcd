"""Browser layout audit with Playwright (Ramsha): ad slots, sizes, positions and sticky units on a rotating
sample of pages. Ad slot sizes and positions are in no public dataset, so we record them ourselves.

Setup once:  pip install playwright && playwright install chromium
"""
from __future__ import annotations

import json

from ..storage import now_utc, sha
from .base import Connector

AUDIT_JS = r"""
() => {
  const vh = window.innerHeight, out = [];
  const adRe = /(div-gpt-ad|google_ads_iframe|adslot|ad-slot|ad_unit|adunit|advert|banner-ad|dfp-ad|ad-container|taboola|outbrain|colombia|mgid)/i;
  const srcRe = /(doubleclick\.net|googlesyndication|adnxs|pubmatic|rubiconproject|criteo|taboola|outbrain|clmbtech|amazon-adsystem|media\.net)/i;
  const nodes = Array.from(document.querySelectorAll('div,iframe,ins,aside,section'));
  for (const el of nodes) {
    const idc = (el.id || '') + ' ' + (typeof el.className === 'string' ? el.className : '');
    const src = el.tagName === 'IFRAME' ? (el.src || '') : '';
    if (!adRe.test(idc) && !srcRe.test(src)) continue;
    const r = el.getBoundingClientRect();
    if (r.width < 50 || r.height < 40) continue;
    const cs = getComputedStyle(el);
    const fixed = cs.position === 'fixed' || cs.position === 'sticky';
    const native = /(taboola|outbrain|colombia|mgid)/i.test(idc + src);
    out.push({w: Math.round(r.width), h: Math.round(r.height), top: Math.round(r.top + window.scrollY),
              fixed, viewTop: Math.round(r.top), native, id: idc.slice(0, 80), vh});
  }
  const seen = new Set();
  return out.filter(o => { const k = o.w + 'x' + o.h + '@' + o.top; if (seen.has(k)) return false; seen.add(k); return true; }).slice(0, 40);
}
"""

DEVICES = {"desktop": {"viewport": {"width": 1366, "height": 768}},
           "mobile": {"viewport": {"width": 390, "height": 844}, "is_mobile": True,
                      "user_agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) Atlas-MCD-Audit"}}


def position_of(slot: dict) -> str:
    if slot["fixed"]:
        return "sticky_bottom" if slot["viewTop"] > slot["vh"] / 2 else "sticky_top"
    if slot["top"] < slot["vh"]:
        return "above_fold"
    return "in_content" if slot["top"] < slot["vh"] * 4 else "below_fold"


class PlaywrightAuditConnector(Connector):
    source_id = "playwright_audit"
    sample_size = 25

    def rotating_sample(self, seeds):
        doms = [s.domain for s in seeds.with_domain(["open_web", "native_newsletter", "video_ctv", "commerce_fintech"])]
        if not doms:
            return []
        start = (now_utc().toordinal() * self.sample_size) % len(doms)
        return (doms[start:] + doms[:start])[: self.sample_size]

    def collect(self, seeds):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise RuntimeError("playwright not installed: pip install playwright && playwright install chromium")
        targets = self.take(self.rotating_sample(seeds))
        with sync_playwright() as p:
            browser = p.chromium.launch()
            for d in targets:
                url = f"https://www.{d}/" if d.count(".") == 1 else f"https://{d}/"
                if not self.http.allowed_by_robots(url):
                    self.log_fetch("domain", d, "robots_blocked")
                    continue
                for device, opts in DEVICES.items():
                    ctx = browser.new_context(**opts)
                    page = ctx.new_page()
                    try:
                        page.goto(url, wait_until="domcontentloaded", timeout=45000)
                        page.wait_for_timeout(5000)
                        page.mouse.wheel(0, 2500)
                        page.wait_for_timeout(2500)
                        slots = page.evaluate(AUDIT_JS)
                        shot = page.screenshot(full_page=False, type="jpeg", quality=60)
                    except Exception as e:
                        self.log_fetch("domain", d, "audit_failed", detail=f"{device}: {str(e)[:150]}")
                        ctx.close()
                        continue
                    ctx.close()
                    bpath = self.bronze.save(f"{d}_{device}", shot, "jpg", compress=False)
                    self.bronze.save(f"{d}_{device}_slots", json.dumps(slots).encode(), "json")
                    payload = sorted(f"{s['w']}x{s['h']}:{position_of(s)}" for s in slots)
                    changed, h, _ = self.state.check(f"{d}:{device}", payload)
                    self.log_fetch("domain", d, "success", 200, h, changed, detail=f"{device}: {len(slots)} slots")
                    if not changed:
                        continue
                    for s in slots:
                        self.silver.add("ad_surface", "domain", d,
                                        surface_type="native_card" if s["native"] else "display_slot",
                                        page_type="homepage", device=device, width_px=s["w"], height_px=s["h"],
                                        position=position_of(s), is_measured=True, model_version="dom_heuristic_v1",
                                        attributes={"selector_hint": s["id"], "screenshot": bpath})
                    self.silver.metric("domain", d, f"ad_slots_homepage_{device}", len(slots), "count")
                    self.state.put(f"{d}:{device}", h, keep_payload=False)
            browser.close()
