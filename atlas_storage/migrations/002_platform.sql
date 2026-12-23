-- Migration 002: schema v1 -> v1.1 (platform per metric inside one MPID)
-- Run once on an existing atlas_write.duckdb. Safe to re-run.
ALTER TABLE identifier       ADD COLUMN IF NOT EXISTS platform VARCHAR;
ALTER TABLE ad_surface       ADD COLUMN IF NOT EXISTS platform VARCHAR;
ALTER TABLE tech_signal      ADD COLUMN IF NOT EXISTS platform VARCHAR;
ALTER TABLE attention_metric ADD COLUMN IF NOT EXISTS platform VARCHAR;
ALTER TABLE quality_signal   ADD COLUMN IF NOT EXISTS platform VARCHAR;
ALTER TABLE observation      ADD COLUMN IF NOT EXISTS platform VARCHAR;

-- Backfill platform from the identity key already on each row
UPDATE identifier SET platform = CASE
    WHEN key_type IN ('domain')                          THEN 'web'
    WHEN key_type IN ('ios_bundle_id','app_store_id')    THEN 'ios'
    WHEN key_type IN ('android_package')                 THEN 'android'
    ELSE 'other' END
WHERE platform IS NULL;

UPDATE observation SET platform = CASE
    WHEN key_type IN ('domain')                          THEN 'web'
    WHEN key_type IN ('ios_bundle_id','app_store_id')    THEN 'ios'
    WHEN key_type IN ('android_package')                 THEN 'android'
    ELSE 'other' END
WHERE platform IS NULL;

CREATE OR REPLACE VIEW property_metrics_by_platform AS
SELECT m.mpid, p.display_name, p.channel,
       coalesce(m.platform, 'other') AS platform,
       m.metric_name, arg_max(m.value, m.observed_at) AS latest_value,
       any_value(m.unit) AS unit, bool_and(m.is_measured) AS is_measured,
       max(m.observed_at) AS last_observed_at
FROM attention_metric m JOIN media_property p USING (mpid)
GROUP BY ALL;
