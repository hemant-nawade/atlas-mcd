-- Atlas – Media Channel Discovery · schema v1 (DuckDB)
-- Owner: Arya (layer 3 + snapshots). Freeze together with Hemant.
-- Conventions:
--   * ids are VARCHAR (ULID/UUID strings); mpid looks like 'mp_01J…'
--   * every table that holds facts carries source_id + identity keys
--   * channel-specific fields go in attributes JSON, never new tables
--   * times are TIMESTAMPTZ in UTC
-- JSON type is built into DuckDB (no INSTALL needed)

-- 1. Where data comes from (one row per connector)
CREATE TABLE source_registry (
    source_id        VARCHAR PRIMARY KEY,            -- 'tranco', 'crux', 'ads_txt'
    name             VARCHAR NOT NULL,
    channel_hint     VARCHAR,                        -- open_web, programmatic, apps…
    access_code      VARCHAR NOT NULL CHECK (access_code IN ('O','F','R','C','P')),
    licence          VARCHAR,                        -- 'CC BY 4.0', 'ToS'
    commercial_ok    BOOLEAN NOT NULL,
    cadence          VARCHAR NOT NULL,               -- daily, weekly, monthly
    priority         VARCHAR CHECK (priority IN ('P0','P1','P2','P3')),
    status           VARCHAR NOT NULL,               -- use, prototype, legal_review, paid, blocked
    owner            VARCHAR,                        -- 'hemant'
    rate_limit       VARCHAR,
    attributes       JSON,
    created_at       TIMESTAMPTZ DEFAULT now()
);

-- 2. Company / publisher behind properties
CREATE TABLE organization (
    org_id           VARCHAR PRIMARY KEY,
    name             VARCHAR NOT NULL,
    normalized_name  VARCHAR NOT NULL,               -- lowercase, no 'pvt ltd'
    country          VARCHAR DEFAULT 'IN',
    website_domain   VARCHAR,
    attributes       JSON,
    created_at       TIMESTAMPTZ DEFAULT now()
);

-- 3. One row per media property = one MPID
CREATE TABLE media_property (
    mpid             VARCHAR PRIMARY KEY,
    org_id           VARCHAR REFERENCES organization(org_id),
    display_name     VARCHAR NOT NULL,
    property_type    VARCHAR NOT NULL,               -- website, app, yt_channel, podcast, screen, creator, newsletter
    channel          VARCHAR NOT NULL,               -- one of the 10 channels
    country          VARCHAR DEFAULT 'IN',
    primary_language VARCHAR,
    status           VARCHAR DEFAULT 'active',       -- active, merged, retired
    merged_into      VARCHAR,                        -- set when two MPIDs are merged
    first_seen_at    TIMESTAMPTZ NOT NULL,
    attributes       JSON,
    created_at       TIMESTAMPTZ DEFAULT now()
);

-- 4. Every key that points at a property (domain, bundle, seller id, handle, feed url)
CREATE TABLE identifier (
    identifier_id    VARCHAR PRIMARY KEY,
    mpid             VARCHAR REFERENCES media_property(mpid),
    key_type         VARCHAR NOT NULL,               -- domain, bundle_id, app_store_id, seller_id, yt_channel_id, handle, feed_url, osm_id
    key_value        VARCHAR NOT NULL,               -- normalized: lowercase, no www
    source_id        VARCHAR REFERENCES source_registry(source_id),
    first_seen_at    TIMESTAMPTZ NOT NULL,
    last_seen_at     TIMESTAMPTZ,
    UNIQUE (key_type, key_value)
);

-- 5. A link between two identifiers, with how sure we are
CREATE TABLE identity_edge (
    edge_id          VARCHAR PRIMARY KEY,
    from_identifier  VARCHAR NOT NULL REFERENCES identifier(identifier_id),
    to_identifier    VARCHAR NOT NULL REFERENCES identifier(identifier_id),
    match_key        VARCHAR NOT NULL,               -- seller_ads_txt, dev_website, shared_domain, linked_handle, fuzzy_org
    source_id        VARCHAR REFERENCES source_registry(source_id),
    confidence       DOUBLE NOT NULL CHECK (confidence BETWEEN 0 AND 1),
    decision         VARCHAR NOT NULL DEFAULT 'pending', -- auto_merged, pending_review, approved, rejected
    reviewed_by      VARCHAR,
    model_version    VARCHAR,                        -- 'rules-v1', 'qwen3-reranker-0.6b'
    created_at       TIMESTAMPTZ DEFAULT now()
);

-- 6. Where an ad can show on a property (slot, pre-roll, feed card…)
CREATE TABLE ad_surface (
    surface_id       VARCHAR PRIMARY KEY,
    mpid             VARCHAR NOT NULL REFERENCES media_property(mpid),
    surface_type     VARCHAR NOT NULL,               -- display_slot, native_card, preroll, interstitial, rewarded, screen_play
    page_type        VARCHAR,                        -- homepage, article, app_screen
    device           VARCHAR,                        -- desktop, mobile, ctv
    width_px         INTEGER,
    height_px        INTEGER,
    position         VARCHAR,                        -- above_fold, in_content, sticky_bottom
    source_id        VARCHAR REFERENCES source_registry(source_id),
    observed_at      TIMESTAMPTZ NOT NULL,
    attributes       JSON
);

-- 7. Who is allowed to sell the property (ads.txt / app-ads.txt + sellers.json)
CREATE TABLE supply_edge (
    supply_id        VARCHAR PRIMARY KEY,
    mpid             VARCHAR NOT NULL REFERENCES media_property(mpid),
    ad_system_domain VARCHAR NOT NULL,               -- google.com
    seller_id        VARCHAR NOT NULL,               -- pub-123…
    relationship     VARCHAR CHECK (relationship IN ('DIRECT','RESELLER')),
    cert_authority_id VARCHAR,
    seller_name      VARCHAR,                        -- from sellers.json
    seller_type      VARCHAR,                        -- PUBLISHER, INTERMEDIARY, BOTH
    is_confidential  BOOLEAN,
    source_id        VARCHAR REFERENCES source_registry(source_id),
    first_seen_at    TIMESTAMPTZ NOT NULL,
    last_seen_at     TIMESTAMPTZ,
    UNIQUE (mpid, ad_system_domain, seller_id, relationship)
);

-- 8. Technology seen on a property (Prebid, GPT, SDKs, CMP)
CREATE TABLE tech_signal (
    tech_id          VARCHAR PRIMARY KEY,
    mpid             VARCHAR NOT NULL REFERENCES media_property(mpid),
    tech_name        VARCHAR NOT NULL,               -- prebid.js, gpt, admob_sdk
    category         VARCHAR,                        -- header_bidding, ad_server, sdk, cmp
    version          VARCHAR,
    source_id        VARCHAR REFERENCES source_registry(source_id),
    first_seen_at    TIMESTAMPTZ NOT NULL,
    last_seen_at     TIMESTAMPTZ,
    attributes       JSON
);

-- 9. Audience / attention numbers (rank, views, subscribers, LCP…)
CREATE TABLE attention_metric (
    metric_id        VARCHAR PRIMARY KEY,
    mpid             VARCHAR NOT NULL REFERENCES media_property(mpid),
    metric_name      VARCHAR NOT NULL,               -- tranco_rank, yt_subscribers, daily_pageviews
    value            DOUBLE NOT NULL,
    unit             VARCHAR NOT NULL,               -- rank, count, ms, percent
    is_measured      BOOLEAN NOT NULL,               -- TRUE measured, FALSE modeled
    period_start     DATE,
    period_end       DATE,
    source_id        VARCHAR REFERENCES source_registry(source_id),
    observed_at      TIMESTAMPTZ NOT NULL
);

-- 10. Quality signals (speed, brand safety, ad density, language)
CREATE TABLE quality_signal (
    signal_id        VARCHAR PRIMARY KEY,
    mpid             VARCHAR NOT NULL REFERENCES media_property(mpid),
    signal_name      VARCHAR NOT NULL,               -- crux_lcp_p75, brand_safety, ad_density
    value            DOUBLE,
    label            VARCHAR,                        -- 'safe', 'good'
    unit             VARCHAR NOT NULL,
    is_measured      BOOLEAN NOT NULL,
    model_version    VARCHAR,                        -- 'qwen3guard-4b' when modeled
    source_id        VARCHAR REFERENCES source_registry(source_id),
    observed_at      TIMESTAMPTZ NOT NULL
);

-- 11. Which advertisers were seen running ads on / via the property
CREATE TABLE advertiser_observation (
    adv_obs_id       VARCHAR PRIMARY KEY,
    mpid             VARCHAR REFERENCES media_property(mpid),
    advertiser_name  VARCHAR NOT NULL,
    advertiser_ext_id VARCHAR,                       -- Google 'AR…', Meta page_id
    creative_id      VARCHAR,
    format           VARCHAR,                        -- image, video, text
    first_shown      DATE,
    last_shown       DATE,
    region           VARCHAR,
    source_id        VARCHAR REFERENCES source_registry(source_id),
    observed_at      TIMESTAMPTZ NOT NULL,
    attributes       JSON
);

-- 12. THE main bitemporal log – handoff line between Group A and Group B
CREATE TABLE observation (
    obs_id           VARCHAR PRIMARY KEY,
    mpid             VARCHAR REFERENCES media_property(mpid),  -- NULL until resolved
    key_type         VARCHAR NOT NULL,               -- identity key on every row
    key_value        VARCHAR NOT NULL,
    field            VARCHAR NOT NULL,               -- 'tranco_rank', 'ads_txt_line', 'yt_subscribers'
    value_num        DOUBLE,
    value_text       VARCHAR,
    value_json       JSON,
    unit             VARCHAR,
    is_measured      BOOLEAN NOT NULL,
    observed_at      TIMESTAMPTZ NOT NULL,           -- when WE saw it (system time)
    valid_from       TIMESTAMPTZ NOT NULL,           -- when it became TRUE in the world
    valid_to         TIMESTAMPTZ,                    -- NULL = still true
    content_hash     VARCHAR NOT NULL,               -- change detection
    source_id        VARCHAR NOT NULL REFERENCES source_registry(source_id),
    bronze_path      VARCHAR,                        -- raw file it came from
    request_cost     DOUBLE,
    licence          VARCHAR,
    commercial_ok    BOOLEAN
);

-- 13. Weekly (or on-demand) state + scores per MPID
CREATE TABLE snapshot (
    snapshot_id      VARCHAR PRIMARY KEY,            -- 'snap_2026w51_mp_…'
    mpid             VARCHAR NOT NULL REFERENCES media_property(mpid),
    snapshot_week    VARCHAR NOT NULL,               -- '2026-W51'
    as_of            TIMESTAMPTZ NOT NULL,           -- facts valid at this time
    kind             VARCHAR DEFAULT 'weekly',       -- weekly, on_demand
    state_json       JSON NOT NULL,                  -- rank, sellers, techs, metrics
    scores_json      JSON,                           -- {reach,…,confidence,model_version}
    prev_snapshot_id VARCHAR,
    events_json      JSON,                           -- movement events vs previous
    created_at       TIMESTAMPTZ DEFAULT now(),
    UNIQUE (mpid, snapshot_week, kind)
);

CREATE INDEX idx_obs_mpid_field ON observation(mpid, field);
CREATE INDEX idx_obs_key ON observation(key_type, key_value);
CREATE INDEX idx_ident_mpid ON identifier(mpid);
