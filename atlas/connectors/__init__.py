"""All connectors, in the order a daily run should execute them (some read state written by earlier ones)."""
from .apps import AppleConnector, FDroidConnector
from .attention import GdeltConnector, WikimediaConnector
from .audit import PlaywrightAuditConnector
from .dooh import OsmConnector
from .seed import SeedConnector
from .social import ApplePodcastsConnector, PodcastIndexConnector, TwitchConnector, YouTubeConnector
from .supply import AdsTxtConnector, AppAdsTxtConnector, SellersJsonConnector
from .web import (CloudflareRadarConnector, CommonCrawlConnector, CruxConnector, EasyListConnector,
                  HomepageConnector,
                  RssConnector, TrancoConnector)

ORDER = [SeedConnector, TrancoConnector, AppleConnector, AdsTxtConnector, AppAdsTxtConnector,
         SellersJsonConnector, EasyListConnector, HomepageConnector, RssConnector, CruxConnector, CommonCrawlConnector,
         YouTubeConnector, TwitchConnector, PodcastIndexConnector, ApplePodcastsConnector, WikimediaConnector, GdeltConnector,
         OsmConnector, PlaywrightAuditConnector, FDroidConnector, CloudflareRadarConnector]
BY_ID = {c.source_id: c for c in ORDER}
