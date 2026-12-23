"""Central configuration. Change weights/constants HERE and bump the model version."""
from __future__ import annotations

CHANNELS = [
    "open_web", "native_newsletter", "programmatic", "search_ai", "social",
    "community_creator", "apps_games", "video_ctv", "commerce_fintech", "dooh",
]
CHANNEL_NUMBER = {c: i + 1 for i, c in enumerate(CHANNELS)}

# media_property.channel values are not defined in schema v1 ("one of the 10 channels").
# Until Arya confirms the exact strings, we accept these spellings.
CHANNEL_ALIASES = {
    "open web": "open_web", "web": "open_web", "website": "open_web",
    "native": "native_newsletter", "native_and_newsletters": "native_newsletter",
    "newsletters": "native_newsletter", "native_newsletters": "native_newsletter",
    "programmatic": "programmatic", "dsp_ssp": "programmatic",
    "search": "search_ai", "search_and_ai_answers": "search_ai", "search_ai_answers": "search_ai",
    "social": "social", "communities": "community_creator", "community": "community_creator",
    "communities_and_creators": "community_creator", "creators": "community_creator",
    "apps": "apps_games", "app": "apps_games", "apps_and_games": "apps_games", "games": "apps_games",
    "video": "video_ctv", "ctv": "video_ctv", "video_and_ctv": "video_ctv",
    "commerce": "commerce_fintech", "fintech": "commerce_fintech",
    "commerce_and_fintech": "commerce_fintech",
    "doooh": "dooh", "dooh_and_offline": "dooh", "offline": "dooh", "ooh": "dooh",
}


def normalize_channel(value: str) -> str:
    s = str(value).strip().lower().replace("-", "_").replace(" ", "_")
    if s in CHANNELS:
        return s
    if s in CHANNEL_ALIASES:
        return CHANNEL_ALIASES[s]
    if s.isdigit() and 1 <= int(s) <= len(CHANNELS):
        return CHANNELS[int(s) - 1]
    raise ValueError(f"Unknown channel value: {value!r}")


MODEL_VERSION = {
    "open_web": "web_v1.0", "native_newsletter": "native_v1.0", "programmatic": "prog_v1.0",
    "search_ai": "search_v1.0", "social": "social_v1.0", "community_creator": "comm_v1.0",
    "apps_games": "app_v1.0", "video_ctv": "video_v1.0", "commerce_fintech": "commerce_v1.0",
    "dooh": "dooh_v1.0",
}

# ---- grading constants -------------------------------------------------------
MODELED_FACTOR = 0.6      # confidence credit for a modeled input (measured = 1.0)
K_SHRINK = 100            # calibration: w = n / (n + K); small channel groups lean on the global scale
# V1: there is NO neutral 50 any more. A score with no input is None ("no data") and confidence 0.

# V1: the MVP unit-conversion constants (VISITS_PER_PERSON, RANK_VISIT_SCALE, PEOPLE_PER_PUBLISHER,
# INSTALL_TO_DAU ...) and the DEFAULTS dict were removed - they were invented numbers, not data.
# Volume scores are percentiles inside each channel, so real ordinal signals are enough.
# Cross-channel calibration needs real panel data -> Sharvani's V1 task (docs/V1_STATUS.md).

# ad_surface.position -> how likely the slot is seen
# (a scoring WEIGHT set by the team, not a data value; unknown positions are skipped)
VIEWABLE_WEIGHT = {"above_fold": 1.0, "sticky_bottom": 0.9, "sticky_top": 0.9,
                   "in_content": 0.6, "below_fold": 0.35}

# tech_signal.category values that count as an ad stack / as tracker load
STACK_CATEGORIES = {"header_bidding", "ad_server", "sdk"}
TRACKER_CATEGORIES = {"sdk", "tracker"}

# observation.field names used as "something changed" events
CONTENT_CHANGE_FIELDS = ("content_changed", "app_updated", "venue_updated")

# category label (media_property.attributes.category) -> intent weight 0..1. Set by the team (a model
# weight, flagged modeled = 0.6 confidence; Sharvani V1: replace with IAB zero-shot + learned weights).
CATEGORY_INTENT = {
    "payments": 0.95, "finance": 0.90, "shopping": 0.90, "ecommerce": 0.90, "banking": 0.90,
    "insurance": 0.85, "auto": 0.80, "travel": 0.80, "mall": 0.85, "airport": 0.80,
    "real_estate": 0.80, "tech": 0.65, "education": 0.60, "health": 0.60, "transit": 0.70,
    "lifestyle": 0.55, "news": 0.50, "street": 0.50, "sports": 0.45, "entertainment": 0.40,
    "gaming": 0.35,
}
# unknown category -> no intent input (V1: no default)
