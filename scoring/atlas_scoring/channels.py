"""Layer 4: ten channel models. One score function per channel.

V1 rule (Prathmesh sir): NO hard-coded data. A score is built ONLY from values that a source returned.
  * No default numbers stand in for missing inputs (the MVP DEFAULTS dict and the placeholder conversion
    constants are gone). If an input is missing, that score is None = "no data", confidence 0.
  * Volume scores (reach, attention, monetization) are percentiles inside the channel, so they only need an
    ORDER, not a unit. That lets us use real ordinal signals (Tranco rank, ratings count, seller count)
    without inventing conversion factors such as "visits = 2e9 / rank^0.8".
  * `common` (the shared unit used to calibrate ACROSS channels) is filled only when the source itself
    measures people in a comparable unit. Otherwise it is None and grading uses the in-channel percentile
    (cross-channel calibration = Sharvani's V1 task, needs real panel data).

Each function returns RawScores:
  raw      per-channel driver for reach / attention / monetization  (float | None)
  common   the same in a shared unit across channels                 (float | None)
  ratio    quality / intent / freshness as 0..1                      (float | None)
  conf     confidence 0..1 per score (measured input 1.0, modeled 0.6, missing 0)
  detail   the exact inputs used, shown in the UI "why" panel
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable

from . import config as C
from .features import Features

ident = lambda x: x
clip01 = lambda x: max(0.0, min(1.0, x))


@dataclass
class RawScores:
    raw: dict
    common: dict
    ratio: dict
    conf: dict
    detail: dict = field(default_factory=dict)


# ---- helpers -------------------------------------------------------------------------
def conf_of(f: Features, names) -> float:
    """Confidence of a volume score = credit of the inputs it actually used (measured 1.0, modeled 0.6)."""
    names = [n for n in names if f.has(n)]
    if not names:
        return 0.0
    return sum(1.0 if f.measured(n) else C.MODELED_FACTOR for n in names) / len(names)


def combine(f: Features, items):
    """items: [(name, weight, transform)] -> (score 0..1 | None, confidence).
    Missing inputs are dropped and weights renormalised; confidence = weight share that was present."""
    tw = sum(w for _, w, *_ in items)
    present = []
    for it in items:
        n, w = it[0], it[1]
        fn = it[2] if len(it) > 2 else ident
        if f.has(n):
            present.append((w, clip01(fn(f.v(n))), n))
    if not present:
        return None, 0.0
    score = sum(w * x for w, x, _ in present) / sum(w for w, _, _ in present)
    conf = sum(w * (1.0 if f.measured(n) else C.MODELED_FACTOR) for w, _, n in present) / tw
    return score, conf


def fresh(f: Features, items):
    s, c = combine(f, items)
    if s is None and f.has("days_since_observed"):    # only "when did a source last see it": weak evidence
        s, c = combine(f, [("days_since_observed", 1.0, lambda d: math.exp(-d / 14))])
        c *= 0.5
    return s, c


def decay(tau):
    return lambda d: math.exp(-d / tau)


def first(f: Features, names):
    """(value, input_name) of the first input that exists."""
    for n in names:
        if f.has(n) and f.v(n) is not None:
            return f.v(n), n
    return None, None


def inv_rank(f: Features, name: str):
    """Rank 1 is the biggest. 1/rank keeps the order without any made-up scale constant."""
    r = f.v(name)
    return (1.0 / r) if (r is not None and r > 0) else None


def _vol(value, used):
    return value, (used if value is not None else [])


def _pack(f, reach, attention, monet, quality, intent, fr, detail, common_reach=None):
    (rv, ru), (av, au), (mv, mu) = reach, attention, monet
    q, qc = quality
    i, ic = intent
    fs, fc = fr
    detail = {**detail, "inputs": {"reach": ru, "attention": au, "monetization": mu}}
    return RawScores(
        raw={"reach": rv, "attention": av, "monetization": mv},
        common={"reach": common_reach, "attention": None, "monetization": None},
        ratio={"quality": q, "intent": i, "freshness": fs},
        conf={"reach": conf_of(f, ru), "attention": conf_of(f, au), "monetization": conf_of(f, mu),
              "quality": qc, "intent": ic, "freshness": fc},
        detail=detail,
    )


def _monetization_supply(f):
    """Measured ad supply: authorised sellers (ads.txt/app-ads.txt) x (1 + ad slots seen on the page)."""
    sellers = f.v("seller_count")
    if sellers is None:
        return None, []
    if f.has("slots_per_page"):
        return sellers * (1.0 + f.v("slots_per_page")), ["seller_count", "slots_per_page"]
    return float(sellers), ["seller_count"]


def _attention_public(f):
    """Public interest that a source measured: Wikipedia page views (30 d), else news mentions (7 d)."""
    v, n = first(f, ["wiki_pageviews_30d", "news_mentions_7d"])
    if v is None:
        return None, []
    return math.log1p(v) if n == "wiki_pageviews_30d" else math.log1p(v) / 10.0, [n]


WEB_QUALITY = [("direct_share", .30), ("ads_txt_hygiene", .20),
               ("tracker_count", .15, lambda x: 1 - min(x / 40, 1)), ("brand_safety", .15),
               ("crux_good_lcp", .10), ("ad_resource_share", .10, lambda x: 1 - x)]


# ---- web-like builder (channels 1, 2, 4 and the web side of 9) --------------------------
def _web_like(f, *, quality_items=WEB_QUALITY, intent_items, fresh_items):
    visits, vn = first(f, ["est_monthly_visits", "est_monthly_readers"])     # only if a source measured it
    if visits is not None:
        reach = (visits, [vn])
    else:
        reach = _vol(inv_rank(f, "tranco_rank"), ["tranco_rank"])
    detail = {"tranco_rank": f.v("tranco_rank"), "measured_visits": visits,
              "seller_count": f.v("seller_count"), "slots_per_page": f.v("slots_per_page")}
    return _pack(f, reach, _attention_public(f), _monetization_supply(f),
                 combine(f, quality_items), combine(f, intent_items), fresh(f, fresh_items), detail)


def open_web(f):          # channel 1
    return _web_like(
        f, intent_items=[("category_intent", .5), ("commercial_content_share", .5)],
        fresh_items=[("days_since_content_change", .4, decay(7)), ("feed_items_7d", .3, lambda n: min(n / 20, 1)),
                     ("days_since_supply_change", .3, decay(90))])


def native_newsletter(f):  # channel 2
    return _web_like(
        f, quality_items=WEB_QUALITY + [("sponsored_label_ok", .30)],
        intent_items=[("category_intent", .5), ("commercial_content_share", .5)],
        fresh_items=[("days_since_content_change", .4, decay(7)), ("feed_items_7d", .4, lambda n: min(n / 20, 1)),
                     ("days_since_supply_change", .2, decay(90))])


def search_ai(f):          # channel 4
    return _web_like(
        f, quality_items=[("brand_safety", .4), ("source_trust", .3), ("ads_txt_hygiene", .15),
                          ("crux_good_lcp", .15)],
        intent_items=[("category_intent", .3), ("commercial_query_share", .7)],
        fresh_items=[("days_since_content_change", .7, decay(7)), ("days_since_supply_change", .3, decay(90))])


# ---- app-like builder (channels 7, 9) ------------------------------------------------------
def _app_like(f, *, intent_items):
    dau = f.v("dau")                                   # only if a licensed panel supplies it
    if dau is not None:
        reach = (dau, ["dau"])
    else:
        reach = _vol(f.v("ratings_count"), ["ratings_count"])     # App Store rating count: real, ordinal
    attention = _vol(f.v("avg_rating"), ["avg_rating"])
    detail = {"dau": dau, "ratings_count": f.v("ratings_count"), "avg_rating": f.v("avg_rating"),
              "seller_count": f.v("seller_count")}
    quality = [("direct_share", .35), ("ads_txt_hygiene", .20),
               ("tracker_count", .25, lambda x: 1 - min(x / 30, 1)), ("brand_safety", .20)]
    return _pack(
        f, reach, attention, _monetization_supply(f), combine(f, quality), combine(f, intent_items),
        fresh(f, [("days_since_content_change", .5, decay(14)), ("days_since_supply_change", .5, decay(90))]),
        detail)


def apps_games(f):         # channel 7
    return _app_like(f, intent_items=[("category_intent", .5), ("transaction_flow_share", .5)])


def commerce_fintech(f):   # channel 9 (app-like if app data exists, else web-like)
    intent = [("category_intent", .4), ("transaction_flow_share", .6)]
    if f.has("dau") or f.has("ratings_count"):
        return _app_like(f, intent_items=intent)
    return _web_like(
        f, intent_items=intent,
        fresh_items=[("days_since_content_change", .5, decay(7)), ("days_since_supply_change", .5, decay(90))])


# ---- channel 3: programmatic ---------------------------------------------------------------
def programmatic(f):
    reach = _vol(f.v("connected_publishers"), ["connected_publishers"])       # sellers.json: publishers
    att, an = first(f, ["active_advertisers", "format_count"])
    monet = _vol(f.v("sellers_total"), ["sellers_total"])
    return _pack(
        f, reach, (att, [an] if an else []), monet,
        combine(f, [("sellers_json_direct_share", .35), ("sellers_json_completeness", .35),
                    ("ads_txt_hygiene", .15), ("brand_safety", .15)]),
        combine(f, [("ctr_prior_index", .5), ("category_intent", .5)]),
        fresh(f, [("days_since_supply_change", .6, decay(30)), ("days_since_content_change", .4, decay(30))]),
        {"connected_publishers": f.v("connected_publishers"), "sellers_total": f.v("sellers_total")})


# ---- channels 5, 6: social and community ------------------------------------------------------
def social(f):
    subs, vpv, vpm = f.v("subscribers"), f.v("views_per_video"), f.v("videos_per_month")
    reach = _vol(subs, ["subscribers"])
    if f.has("engagement_rate"):
        attention = (f.v("engagement_rate"), ["engagement_rate"])
    elif vpv is not None and subs:                        # views per video / subscribers: both measured
        attention = (vpv / subs, ["views_per_video", "subscribers"])
    else:
        attention = (None, [])
    monet = (vpv * vpm, ["views_per_video", "videos_per_month"]) if (vpv is not None and vpm is not None) \
        else (None, [])
    return _pack(
        f, reach, attention, monet,
        combine(f, [("brand_safety", .6), ("upload_consistency", .4)]),
        combine(f, [("category_intent", .5), ("sponsor_mention_share", .5)]),
        fresh(f, [("videos_per_month", .5, lambda n: min(n / 8, 1)),
                  ("days_since_content_change", .3, decay(14)), ("days_since_observed", .2, decay(14))]),
        {"subscribers": subs, "views_per_video": vpv, "videos_per_month": vpm})


def community_creator(f):
    followers, avg_v = f.v("followers"), f.v("avg_viewers")
    reach = _vol(followers, ["followers"])
    if f.has("engagement_rate"):
        attention = (f.v("engagement_rate"), ["engagement_rate"])
    elif avg_v is not None:
        attention = (avg_v, ["avg_viewers"])
    elif f.has("trend_score"):
        attention = (f.v("trend_score"), ["trend_score"])               # PodcastIndex trend score
    else:
        attention = _vol(inv_rank(f, "podcast_chart_rank"), ["podcast_chart_rank"])   # Apple India chart
    if f.has("qualified_downloads"):
        monet = (f.v("qualified_downloads"), ["qualified_downloads"])
    elif avg_v is not None and f.has("streams_per_month"):
        monet = (avg_v * f.v("streams_per_month"), ["avg_viewers", "streams_per_month"])
    else:
        monet = _vol(f.v("episode_count"), ["episode_count"])           # podcast inventory that exists
    return _pack(
        f, reach, attention, monet,
        combine(f, [("brand_safety", .6), ("upload_consistency", .4)]),
        combine(f, [("category_intent", .5), ("sponsor_mention_share", .5)]),
        fresh(f, [("days_since_content_change", .7, decay(14)), ("days_since_observed", .3, decay(14))]),
        {"followers": followers, "avg_viewers": avg_v, "episode_count": f.v("episode_count")})


# ---- channel 8: video and CTV ---------------------------------------------------------------
def video_ctv(f):
    v, n = first(f, ["est_monthly_viewers", "subscribers", "dau"])
    reach = (v, [n] if n else [])
    if f.has("avg_minutes_per_session"):
        attention = (f.v("avg_minutes_per_session"), ["avg_minutes_per_session"])
    elif f.has("views_per_video") and f.has("subscribers") and f.v("subscribers"):
        attention = (f.v("views_per_video") / f.v("subscribers"), ["views_per_video", "subscribers"])
    else:
        attention = _attention_public(f)
    return _pack(
        f, reach, attention, _monetization_supply(f),
        combine(f, [("direct_share", .30), ("ads_txt_hygiene", .15), ("brand_safety", .30), ("vast_omid_ok", .25)]),
        combine(f, [("category_intent", .5), ("commercial_content_share", .5)]),
        fresh(f, [("days_since_content_change", .5, decay(14)), ("days_since_supply_change", .5, decay(90))]),
        {"viewers": v})


# ---- channel 10: DOOH -----------------------------------------------------------------------
def dooh(f):
    reach = _vol(f.v("monthly_footfall"), ["monthly_footfall"])
    attention = _vol(f.v("dwell_seconds"), ["dwell_seconds"])
    if f.has("screen_count") and f.has("plays_per_day"):
        monet = (f.v("screen_count") * f.v("plays_per_day"), ["screen_count", "plays_per_day"])
    else:
        monet = _vol(f.v("screen_count"), ["screen_count"])
    return _pack(
        f, reach, attention, monet,
        combine(f, [("venue_quality", .6), ("brand_safety", .4)]),
        combine(f, [("category_intent", 1.0)]),
        fresh(f, [("days_since_content_change", .6, decay(60)), ("days_since_observed", .4, decay(30))]),
        {"screens": f.v("screen_count"), "footfall": f.v("monthly_footfall")})


REGISTRY: dict[str, Callable[[Features], RawScores]] = {
    "open_web": open_web, "native_newsletter": native_newsletter, "programmatic": programmatic,
    "search_ai": search_ai, "social": social, "community_creator": community_creator,
    "apps_games": apps_games, "video_ctv": video_ctv, "commerce_fintech": commerce_fintech, "dooh": dooh,
}


def score_function(channel: str):
    return REGISTRY[C.normalize_channel(channel)]
