"""Page text extraction and language identification (Model Stack 2.1 and 2.9).

Extraction: Trafilatura (Apache 2.0, CPU) is the commercial-safe pick from the Model Stack. ReaderLM-v2 is
reported non-commercial, so it is not wired in.

Language: GlotLID (cis-lmu/glotlid, Apache 2.0) when ATLAS_GLOTLID_MODEL points to its model.bin and the
`fasttext` package is installed. GlotLID needs ~1.7 GB of RAM, so the default is a Unicode-script detector that
separates the 10 major Indian scripts and flags Hindi written in Latin script (Hinglish) from common words.
The facebook/fasttext-language-identification model is CC BY-NC and is deliberately not supported.
"""
from __future__ import annotations

import html as _html
import os
import re
from collections import Counter
from functools import lru_cache

try:
    import trafilatura
except Exception:  # pragma: no cover - optional
    trafilatura = None

SCRIPTS = [  # (code, first, last) Unicode blocks
    ("hi", 0x0900, 0x097F),  # Devanagari (Hindi, Marathi, Nepali: reported as hi_Deva family)
    ("bn", 0x0980, 0x09FF),  # Bengali / Assamese
    ("pa", 0x0A00, 0x0A7F),  # Gurmukhi
    ("gu", 0x0A80, 0x0AFF),
    ("or", 0x0B00, 0x0B7F),
    ("ta", 0x0B80, 0x0BFF),
    ("te", 0x0C00, 0x0C7F),
    ("kn", 0x0C80, 0x0CFF),
    ("ml", 0x0D00, 0x0D7F),
    ("ur", 0x0600, 0x06FF),  # Arabic script (Urdu in the Indian context)
]
SCRIPT_NAME = {"hi": "Deva", "bn": "Beng", "pa": "Guru", "gu": "Gujr", "or": "Orya", "ta": "Taml", "te": "Telu",
               "kn": "Knda", "ml": "Mlym", "ur": "Arab", "en": "Latn", "hi_latn": "Latn"}
HINGLISH = {"hai", "nahi", "kya", "aur", "kaise", "bhi", "mein", "ke", "ki", "ka", "hain", "yeh", "woh", "kar",
            "liye", "sabse", "abhi", "khabar", "samachar", "jankari", "apna", "aapka"}
WORD_RE = re.compile(r"[a-z]+")
META_DESC_RE = re.compile(r"""<meta[^>]+name=["']description["'][^>]*content=["']([^"']{10,600})["']""", re.I)
TITLE_RE = re.compile(r"<title[^>]*>([^<]{2,300})</title>", re.I)


def extract(html: str, url: str | None = None) -> dict:
    """Main text, title and description of a page. Falls back to <title> + meta description."""
    title = (TITLE_RE.search(html) or [None, None])[1]
    desc = (META_DESC_RE.search(html) or [None, None])[1]
    text = None
    method = "meta_only"
    if trafilatura is not None:
        try:
            text = trafilatura.extract(html, url=url, include_comments=False, include_tables=False,
                                       favor_precision=True)
            method = "trafilatura"
        except Exception:
            text = None
    clean = lambda x: re.sub(r"\s+", " ", _html.unescape(x)).strip() if x else None
    return {"title": clean(title), "description": clean(desc),
            "text": text or "", "chars": len(text or ""), "method": method}


@lru_cache(maxsize=1)
def _glotlid():
    path = os.getenv("ATLAS_GLOTLID_MODEL")
    if not path or not os.path.exists(path):
        return None
    try:
        import fasttext

        return fasttext.load_model(path)
    except Exception:
        return None


def detect_language(text: str) -> dict:
    """{'lang': 'hi', 'script': 'Deva', 'confidence': 0.93, 'method': ...}. lang None when text is too short."""
    text = (text or "").strip()
    if len(text) < 20:
        return {"lang": None, "script": None, "confidence": 0.0, "method": "too_short"}
    model = _glotlid()
    if model is not None:
        labels, probs = model.predict(text.replace("\n", " ")[:2000], k=1)
        code = labels[0].replace("__label__", "")            # e.g. hin_Deva
        lang, _, script = code.partition("_")
        return {"lang": lang, "script": script, "confidence": round(float(probs[0]), 3), "method": "glotlid"}
    counts = Counter()
    letters = 0
    for ch in text[:5000]:
        o = ord(ch)
        if ch.isalpha():
            letters += 1
            if o < 0x250:
                counts["en"] += 1
                continue
            for code, lo, hi in SCRIPTS:
                if lo <= o <= hi:
                    counts[code] += 1
                    break
        elif 0x0900 <= o <= 0x0DFF:   # Indic combining marks are not isalpha()
            for code, lo, hi in SCRIPTS:
                if lo <= o <= hi:
                    counts[code] += 1
                    break
    if not counts:
        return {"lang": None, "script": None, "confidence": 0.0, "method": "script_v1"}
    lang, n = counts.most_common(1)[0]
    conf = n / max(1, sum(counts.values()))
    if lang == "en":
        words = WORD_RE.findall(text.lower()[:5000])
        hits = sum(1 for w in words if w in HINGLISH)
        if words and hits / len(words) > 0.06:
            return {"lang": "hi", "script": "Latn", "confidence": round(min(0.9, hits / len(words) * 5), 3),
                    "method": "script_v1+hinglish"}
    return {"lang": lang, "script": SCRIPT_NAME.get(lang), "confidence": round(conf, 3), "method": "script_v1"}
