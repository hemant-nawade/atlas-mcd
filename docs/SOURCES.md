# Sources (generated from atlas/registry.py)

Access codes: O open, F free with key, R restricted/research, C commercial, P partner. Status from the API Guide.

| Source | Status | Access | Cadence | Owner | Built | Writes to | Notes |
|---|---|---|---|---|---|---|---|
| seed | use | O | on_change | hemant | yes | property_hint, identity_hint | seeds/india_seed.csv, human curated |
| tranco | use | O | daily | ramsha | yes | attention_metric (tranco_rank), observation | Use after licence check; store list id; ranks >100k as bands |
| commoncrawl | use | O | monthly | ramsha | yes | attention_metric (cc_urls_sampled), observation | seed domains only; never bulk download |
| crux | use | F | monthly | ramsha | yes | quality_signal (crux_*_p75) | 404 = too little traffic, store empty |
| homepage | use | O | weekly | hemant | yes | tech_signal, observation (feed_url, page_language) | Prebid/GPT/CMP/native widgets, RSS link |
| playwright_audit | use | O | weekly | ramsha | yes | ad_surface, attention_metric (ad_slots_homepage_*) | needs: pip install playwright && playwright install chromium |
| rss | use | O | daily | ramsha | yes | attention_metric (feed_items_7d), observation (content_changed) | feeds found by the homepage connector or seed |
| ads_txt | use | O | daily | hemant | yes | supply_edge, quality_signal (ads_txt_hygiene), events | seller_added / seller_dropped events |
| app_ads_txt | use | O | daily | sneha | yes | supply_edge (app-ads.txt), events | Sneha pulls, Hemant parses; daily history cannot be recovered |
| sellers_json | use | O | weekly | hemant | yes | supply_edge seller names, attention_metric (connected_publishers), quality_signal | streamed; files can be very large |
| apple | use | O | weekly | sneha | yes | property_hint, attention_metric (avg_rating, ratings_count, installs_bucket modeled), observation (app_updated) | ~20/min; 403 means too fast |
| fdroid | use | O | weekly | sneha | yes | property_hint, observation | one file download |
| google_play | legal_review | O | daily | sneha | no | – | NOT BUILT until legal clears it |
| youtube | use | F | weekly | sneha | yes | attention_metric (subscribers, total_views, views_per_video, videos_per_month) | 10,000 units/day; lookup by handle/id, no search |
| twitch | use | F | hourly | sneha | yes | attention_metric (avg_viewers) | 800 points/min |
| podcastindex | use | F | daily | sneha | yes | attention_metric (episode_count, trend_score) | signed headers |
| wikimedia | use | O | daily | hemant | yes | attention_metric (wiki_pageviews_30d) | cheap public-interest signal |
| gdelt | use | O | weekly | hemant | yes | attention_metric (news_mentions_7d) | keep calls light: 1 call / 5 s, weekly |
| osm | prototype | O | monthly | ramsha | yes | property_hint (DOOH venues), observation | public Overpass is prototype only; production = Geofabrik india-latest.osm.pbf + osmium |
| cloudflare_radar | prototype | F | weekly | ramsha | yes | observation (radar_rank_bucket) – non-commercial | internal only, never client output |
| httparchive | use | F | monthly | ramsha | no | – | V1: BigQuery, filter date+client |
| google_ads_transparency | use | F | weekly | hemant | no | – | V1: check schema first |
| meta_ad_library | use | R | weekly | sneha | no | – | V1: EU-delivered ads only; verified account |
| x_api | paid | C | - | sneha | no | – | build only if budget approved |
| reddit | blocked | R | - | sneha | no | – | blocked |
| tiktok | blocked | R | - | sneha | no | – | blocked |
