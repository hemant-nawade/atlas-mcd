"""The 10 Atlas channels. Codes match the scoring package (scoring/atlas_scoring/config.py)."""

CHANNELS = [
    ("open_web", "Open Web"),
    ("native_newsletter", "Native & Newsletters"),
    ("programmatic", "Programmatic"),
    ("search_ai", "Search & AI Answers"),
    ("social", "Social"),
    ("community_creator", "Communities & Creators"),
    ("apps_games", "Apps & Games"),
    ("video_ctv", "Video & CTV"),
    ("commerce_fintech", "Commerce & Fintech"),
    ("dooh", "DOOH & Offline"),
]
CODES = [c for c, _ in CHANNELS]
LABEL = dict(CHANNELS)
NUMBER = {c: i + 1 for i, c in enumerate(CODES)}
OWNER = {
    "open_web": "ramsha", "native_newsletter": "ramsha", "video_ctv": "ramsha", "dooh": "ramsha",
    "programmatic": "hemant", "search_ai": "hemant", "commerce_fintech": "hemant",
    "social": "sneha", "community_creator": "sneha", "apps_games": "sneha",
}


def code(value) -> str:
    s = str(value).strip().lower()
    if s.isdigit():
        return CODES[int(s) - 1]
    if s in CODES:
        return s
    raise ValueError(f"unknown channel {value!r}")
