-- Atlas schema v1 PATCH (proposed by Hemant for Arya to accept before the freeze).
-- Additive only: Arya's schema_v1.sql is untouched. Every column Sharvani's scoring reads still exists.
--   1. supply_edge.source_file      ads.txt vs app-ads.txt
--   2. ad_surface.is_measured / model_version, tech_signal.is_measured   (rule: measured/modeled flag on every metric)
--   3. identity_edge.decision default -> 'pending_review' (the comment lists pending_review, the default said 'pending')
--   4. property_hint     names/channel/category proposed by connectors, keyed by identity (input to MPID resolution)
--   5. fetch_log         per-entity fetch status, so unchanged days are still provable (daily app history)
--   6. movement_event    flattened snapshot events for the API/frontend (snapshot.events_json stays the record)
--   7. loaded_file       which silver Parquet files are already loaded (idempotent loads)
ALTER TABLE supply_edge ADD COLUMN source_file VARCHAR;
ALTER TABLE ad_surface ADD COLUMN is_measured BOOLEAN;
ALTER TABLE ad_surface ADD COLUMN model_version VARCHAR;
ALTER TABLE tech_signal ADD COLUMN is_measured BOOLEAN;
ALTER TABLE identity_edge ALTER COLUMN decision SET DEFAULT 'pending_review';

CREATE TABLE property_hint (
    key_type       VARCHAR NOT NULL,
    key_value      VARCHAR NOT NULL,
    display_name   VARCHAR,
    property_type  VARCHAR,
    channel        VARCHAR,
    category       VARCHAR,
    language       VARCHAR,
    org_name       VARCHAR,
    attributes     JSON,
    source_id      VARCHAR,
    observed_at    TIMESTAMPTZ,
    PRIMARY KEY (key_type, key_value, source_id)
);

-- every identity link a connector proposed (input to MPID resolution; identity_edge holds links between
-- identifiers that belong to a property). DuckDB cannot UPDATE identifier.mpid once an edge references it,
-- so the resolver decides the MPID BEFORE an identifier row is written.
CREATE TABLE identity_hint (
    key_type       VARCHAR NOT NULL,
    key_value      VARCHAR NOT NULL,
    to_key_type    VARCHAR NOT NULL,
    to_key_value   VARCHAR NOT NULL,
    match_key      VARCHAR NOT NULL,
    confidence     DOUBLE,
    source_id      VARCHAR,
    observed_at    TIMESTAMPTZ,
    PRIMARY KEY (key_type, key_value, to_key_type, to_key_value, match_key)
);

CREATE TABLE fetch_log (
    source_id      VARCHAR,
    key_type       VARCHAR,
    key_value      VARCHAR,
    status         VARCHAR,
    http_status    INTEGER,
    content_hash   VARCHAR,
    changed        BOOLEAN,
    detail         VARCHAR,
    observed_at    TIMESTAMPTZ
);

CREATE TABLE movement_event (
    event_id       VARCHAR PRIMARY KEY,
    mpid           VARCHAR,
    snapshot_id    VARCHAR,
    snapshot_week  VARCHAR,
    event_type     VARCHAR,          -- property_born, monetization_on, seller_added, seller_dropped, sdk_added,
                                     -- tech_added, rank_jump, attention_spike, quality_drop
    detail         JSON,
    created_at     TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE loaded_file (
    path           VARCHAR PRIMARY KEY,
    rows           INTEGER,
    loaded_at      TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE schema_meta (k VARCHAR PRIMARY KEY, v VARCHAR);
INSERT INTO schema_meta VALUES ('patch', 'v1.0-hemant-1');

CREATE INDEX idx_att_mpid ON attention_metric(mpid);
CREATE INDEX idx_qs_mpid ON quality_signal(mpid);
CREATE INDEX idx_sup_mpid ON supply_edge(mpid);
CREATE INDEX idx_mev_mpid ON movement_event(mpid);
