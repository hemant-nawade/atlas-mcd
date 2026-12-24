"""Social and creators: YouTube Data API, Twitch Helix, Podcast Index, Apple Podcasts (no key)."""
from __future__ import annotations

import hashlib
import time
from datetime import datetime, timedelta, timezone

from ..storage import iso, norm_domain, now_utc, shared_state, save_shared_state
from .base import Connector


# --------------------------------------------------------------------------- YouTube
class YouTubeConnector(Connector):
    """2 quota units per channel (channels.list + playlistItems.list). Never uses search (100 calls/day)."""
    source_id = "youtube"
    API = "https://www.googleapis.com/youtube/v3"

    def collect(self, seeds):
        (key,) = self.need("YOUTUBE_API_KEY")
        for s in self.take(seeds.youtube()):
            r = self.http.get(f"{self.API}/channels", params={
                "part": "snippet,statistics,contentDetails", "forHandle": s.yt_handle, "key": key})
            items = (r.json().get("items") if r is not None and r.status_code == 200 else None) or []
            if not items:
                self.log_fetch("seed", s.seed_id, "not_found", getattr(r, "status_code", None),
                               detail=f"handle {s.yt_handle}")
                continue
            ch = items[0]
            cid, st, sn = ch["id"], ch.get("statistics", {}), ch.get("snippet", {})
            uploads = ch.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
            dates = []
            if uploads:
                r2 = self.http.get(f"{self.API}/playlistItems", params={
                    "part": "contentDetails", "playlistId": uploads, "maxResults": 10, "key": key})
                if r2 is not None and r2.status_code == 200:
                    dates = sorted(x["contentDetails"].get("videoPublishedAt") for x in r2.json().get("items", [])
                                   if x.get("contentDetails", {}).get("videoPublishedAt"))
            payload = {"st": st, "last": dates[-1] if dates else None}
            changed, h, _ = self.state.check(cid, payload)
            self.log_fetch("yt_channel_id", cid, "success", 200, h, changed)
            if not changed:
                continue
            k = ("yt_channel_id", cid)
            if s.channel == "social" and not s.domain:
                self.silver.add("property_hint", *k, display_name=sn.get("title") or s.name,
                                property_type="yt_channel", channel=s.channel, category=s.category or None,
                                language=sn.get("defaultLanguage"), org_name=None,
                                attributes={"country": sn.get("country"), "custom_url": sn.get("customUrl")})
            self.silver.add("identity_hint", "seed", s.seed_id, to_key_type="yt_channel_id", to_key_value=cid,
                            match_key="seed_handle_lookup", confidence=1.0)
            self.silver.add("identity_hint", *k, to_key_type="handle", to_key_value=f"yt:{s.yt_handle.lower()}",
                            match_key="same_record", confidence=1.0)
            subs = None if st.get("hiddenSubscriberCount") else st.get("subscriberCount")
            views, vids = st.get("viewCount"), st.get("videoCount")
            self.silver.metric(*k, "subscribers", subs, "count")
            self.silver.metric(*k, "total_views", views, "count")
            self.silver.metric(*k, "video_count", vids, "count")
            if views and vids and int(vids) > 0:
                self.silver.metric(*k, "views_per_video", int(views) / int(vids), "views_per_video")
            if dates:
                cutoff = (now_utc() - timedelta(days=30)).isoformat()
                self.silver.metric(*k, "videos_per_month", sum(1 for d in dates if d >= cutoff), "count",
                                   measured=len(dates) < 10 or dates[0] < cutoff)
                self.silver.obs(*k, "content_changed", dates[-1], valid_from=dates[-1])
            self.state.put(cid, h, keep_payload=False)


# --------------------------------------------------------------------------- Twitch
class TwitchConnector(Connector):
    source_id = "twitch"
    discover_top = 30

    def token(self, cid, secret):
        t = self.state.data.get("_token", {})
        if t.get("exp", 0) > time.time() + 300:
            return t["v"]
        r = self.http.post("https://id.twitch.tv/oauth2/token", params={
            "client_id": cid, "client_secret": secret, "grant_type": "client_credentials"})
        if r is None or r.status_code != 200:
            raise RuntimeError("twitch token request failed")
        j = r.json()
        self.state.data["_token"] = {"v": j["access_token"], "exp": time.time() + j.get("expires_in", 3600),
                                     "hash": "token"}
        return j["access_token"]

    def collect(self, seeds):
        cid, secret = self.need("TWITCH_CLIENT_ID", "TWITCH_CLIENT_SECRET")
        hdr = {"Client-Id": cid, "Authorization": f"Bearer {self.token(cid, secret)}"}
        streams = []
        r = self.http.get("https://api.twitch.tv/helix/streams", params={"first": 100, "language": "hi"}, headers=hdr)
        if r is not None and r.status_code == 200:
            streams = sorted(r.json().get("data", []), key=lambda x: -x.get("viewer_count", 0))[: self.discover_top]
        logins = [s.twitch_login for s in seeds.twitch()]
        if logins:
            r = self.http.get("https://api.twitch.tv/helix/streams", headers=hdr,
                              params=[("user_login", l) for l in logins[:100]] + [("first", 100)])
            if r is not None and r.status_code == 200:
                streams += r.json().get("data", [])
        for st in streams:
            login = st["user_login"].lower()
            k = ("handle", f"twitch:{login}")
            payload = {"v": st.get("viewer_count"), "start": st.get("started_at"), "game": st.get("game_name")}
            changed, h, prev = self.state.check(login, payload)
            if not changed:
                continue
            if prev is None:
                self.silver.add("property_hint", *k, display_name=st.get("user_name") or login,
                                property_type="creator", channel="community_creator", category="gaming",
                                language=st.get("language"), org_name=None, attributes={"platform": "twitch"})
            self.silver.metric(*k, "avg_viewers", st.get("viewer_count"), "concurrent_viewers")
            self.silver.obs(*k, "live_game", st.get("game_name"))
            if st.get("started_at"):
                self.silver.obs(*k, "content_changed", st["started_at"], valid_from=st["started_at"])
            self.state.put(login, h, keep_payload=False)


# --------------------------------------------------------------------------- Podcast Index
HOSTING = {"anchor.fm", "spotify.com", "podbean.com", "buzzsprout.com", "libsyn.com", "soundcloud.com",
           "apple.com", "google.com", "youtube.com", "megaphone.fm", "simplecast.com", "audioboom.com",
           "spreaker.com", "hubhopper.com", "podcasters.spotify.com", "castbox.fm", "omny.fm", "acast.com",
           "redcircle.com", "transistor.fm", "captivate.fm", "linktr.ee", "instagram.com", "facebook.com"}


class PodcastIndexConnector(Connector):
    source_id = "podcastindex"
    API = "https://api.podcastindex.org/api/1.0"
    trending = 30

    def headers(self, key, secret):
        ts = str(int(time.time()))
        return {"X-Auth-Key": key, "X-Auth-Date": ts,
                "Authorization": hashlib.sha1((key + secret + ts).encode()).hexdigest()}

    def emit(self, feed, seed=None, conf=1.0):
        url = feed.get("url") or feed.get("originalUrl")
        if not url:
            return
        k = ("feed_url", url)
        payload = {"n": feed.get("episodeCount"), "new": feed.get("newestItemPublishTime"),
                   "title": feed.get("title")}
        changed, h, prev = self.state.check(str(feed.get("id")), payload)
        if seed is not None:
            self.silver.add("identity_hint", "seed", seed.seed_id, to_key_type="feed_url", to_key_value=url,
                            match_key="seed_podcast_search", confidence=conf)
        if not changed:
            return
        cats = list((feed.get("categories") or {}).values())
        if prev is None:
            self.silver.add("property_hint", *k, display_name=feed.get("title"), property_type="podcast",
                            channel="community_creator", category=(seed.category if seed else None) or
                            (cats[0].lower() if cats else None), language=feed.get("language"),
                            org_name=feed.get("author"), attributes={"podcastindex_id": feed.get("id"),
                                                                       "categories": cats})
        if feed.get("episodeCount") is not None:
            self.silver.metric(*k, "episode_count", feed.get("episodeCount"), "count")
        if feed.get("trendScore") is not None:
            self.silver.metric(*k, "trend_score", feed.get("trendScore"), "podcastindex_score")
        newest = feed.get("newestItemPublishTime") or feed.get("lastUpdateTime")
        if newest:
            t = datetime.fromtimestamp(int(newest), tz=timezone.utc).isoformat()
            self.silver.obs(*k, "content_changed", t, valid_from=t)
        site = norm_domain(feed.get("link"))
        if site and not any(site == h_ or site.endswith("." + h_) for h_ in HOSTING):
            self.silver.add("identity_hint", *k, to_key_type="domain", to_key_value=site,
                            match_key="shared_domain", confidence=1.0)
        self.state.put(str(feed.get("id")), h, keep_payload=False)

    def collect(self, seeds):
        key, secret = self.need("PODCASTINDEX_KEY", "PODCASTINDEX_SECRET")
        for lang in ("hi", "en-in"):
            r = self.http.get(f"{self.API}/podcasts/trending", headers=self.headers(key, secret),
                              params={"lang": lang, "max": self.trending})
            if r is not None and r.status_code == 200:
                for f in r.json().get("feeds", []):
                    self.emit(f)
        from .apps import _norm
        for s in self.take(seeds.podcasts()):
            r = self.http.get(f"{self.API}/search/byterm", headers=self.headers(key, secret),
                              params={"q": s.podcast_term, "max": 3})
            feeds = (r.json().get("feeds") if r is not None and r.status_code == 200 else None) or []
            if not feeds:
                self.log_fetch("seed", s.seed_id, "not_found")
                continue
            best = next((f for f in feeds if _norm(f.get("title")).startswith(_norm(s.podcast_term)[:12])), None)
            self.emit(best or feeds[0], s, 1.0 if best else 0.7)


# --------------------------------------------------------------------------- Apple Podcasts (V1, no key)
class ApplePodcastsConnector(Connector):
    """Apple's public iTunes Search API + the India top-podcasts chart. No key, no signup.
    Same feed_url key as Podcast Index, so both sources land on one MPID.
    Real fields only: episode count (trackCount), latest episode date, genre, India chart rank."""
    source_id = "apple_podcasts"
    SEARCH = "https://itunes.apple.com/search"
    LOOKUP = "https://itunes.apple.com/lookup"
    CHART = "https://rss.marketingtools.apple.com/api/v2/in/podcasts/top/{n}/podcasts.json"
    chart_size = 100

    def emit(self, pod: dict, seed=None, conf: float = 1.0, chart_rank=None):
        url = pod.get("feedUrl")
        if not url:
            return
        k = ("feed_url", url)
        if seed is not None:
            self.silver.add("identity_hint", "seed", seed.seed_id, to_key_type="feed_url", to_key_value=url,
                            match_key="seed_podcast_search", confidence=conf)
        payload = {"n": pod.get("trackCount"), "new": pod.get("releaseDate"), "rank": chart_rank}
        changed, h, prev = self.state.check(str(pod.get("collectionId") or url), payload)
        if not changed:
            return
        if prev is None:
            self.silver.add("property_hint", *k, display_name=pod.get("collectionName"), property_type="podcast",
                            channel="community_creator",
                            category=(seed.category if seed else None) or (pod.get("primaryGenreName") or "").lower()
                            or None, org_name=pod.get("artistName"),
                            attributes={"apple_podcast_id": pod.get("collectionId"),
                                        "apple_url": pod.get("collectionViewUrl"),
                                        "genres": pod.get("genres")})
        if pod.get("trackCount") is not None:
            self.silver.metric(*k, "episode_count", pod.get("trackCount"), "count")
        if chart_rank is not None:
            self.silver.metric(*k, "podcast_chart_rank", chart_rank, "rank")       # Apple India top chart
        if pod.get("releaseDate"):
            self.silver.obs(*k, "content_changed", pod["releaseDate"], valid_from=pod["releaseDate"])
        self.state.put(str(pod.get("collectionId") or url), h, keep_payload=False)

    def chart(self) -> dict:
        r = self.http.get(self.CHART.format(n=self.chart_size), timeout=30)
        if r is None or r.status_code != 200:
            self.log_fetch("source", "apple_podcast_chart", "http_error", getattr(r, "status_code", None))
            return {}
        entries = (r.json().get("feed") or {}).get("results") or []
        return {str(e["id"]): i + 1 for i, e in enumerate(entries) if e.get("id")}

    def lookup(self, ids) -> list:
        out = []
        ids = list(ids)
        for i in range(0, len(ids), 50):                     # one call per 50 ids
            r = self.http.get(self.LOOKUP, params={"id": ",".join(ids[i:i + 50]), "entity": "podcast",
                                                   "country": "in"})
            if r is not None and r.status_code == 200:
                out += [x for x in r.json().get("results", []) if x.get("kind") == "podcast" or x.get("feedUrl")]
        return out

    def collect(self, seeds):
        from .apps import _norm
        ranks = self.chart()
        for pod in self.lookup(ranks if self.limit is None else list(ranks)[: self.limit]):
            self.emit(pod, chart_rank=ranks.get(str(pod.get("collectionId"))))
        for s in self.take(seeds.podcasts()):
            r = self.http.get(self.SEARCH, params={"term": s.podcast_term, "media": "podcast", "country": "in",
                                                   "limit": 3})
            pods = (r.json().get("results") if r is not None and r.status_code == 200 else None) or []
            if not pods:
                self.log_fetch("seed", s.seed_id, "not_found")
                continue
            best = next((p for p in pods if _norm(p.get("collectionName")).startswith(_norm(s.podcast_term)[:12])),
                        None)
            pick = best or pods[0]
            self.emit(pick, s, 1.0 if best else 0.7, chart_rank=ranks.get(str(pick.get("collectionId"))))
