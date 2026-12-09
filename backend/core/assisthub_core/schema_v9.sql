-- Additive subscription facts and receipts. Never drop these on code rollback.
CREATE TABLE subscription_assets (
 asset_id TEXT PRIMARY KEY, service_name TEXT NOT NULL, account_alias TEXT,
 product_plan TEXT, status TEXT NOT NULL CHECK(status IN ('active','paused','cancelled','expired','unknown')),
 billing_currency TEXT, recurring_amount_minor INTEGER CHECK(recurring_amount_minor >= 0),
 billing_period TEXT, renewal_at TEXT, auto_renew INTEGER CHECK(auto_renew IN (0,1)),
 provider_account_ref TEXT, source_refs_json TEXT NOT NULL,
 cancelled_at TEXT, access_until TEXT, version INTEGER NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE subscription_asset_versions (
 asset_id TEXT NOT NULL REFERENCES subscription_assets(asset_id), version INTEGER NOT NULL,
 snapshot_json TEXT NOT NULL, PRIMARY KEY(asset_id,version)
);
CREATE TABLE subscription_observations (
 observation_id TEXT PRIMARY KEY, asset_id TEXT NOT NULL REFERENCES subscription_assets(asset_id),
 observed_at TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('invoice','balance','usage','quota','renewal_notice','plan_change')),
 original_currency TEXT, original_value TEXT, normalized_json TEXT NOT NULL,
 source_ref TEXT NOT NULL, source_type TEXT NOT NULL, confidence REAL,
 verification TEXT NOT NULL, raw_locator TEXT NOT NULL, external_id TEXT,
 billing_period TEXT, content_hash TEXT, identity_key TEXT NOT NULL UNIQUE,
 fact_hash TEXT NOT NULL, recorded_at TEXT NOT NULL
);
CREATE INDEX subscription_observation_latest ON subscription_observations(asset_id,kind,observed_at);
CREATE TABLE subscription_requests (
 operation TEXT NOT NULL, request_key TEXT NOT NULL, payload_hash TEXT NOT NULL,
 response_json TEXT NOT NULL, PRIMARY KEY(operation,request_key)
);
CREATE TABLE subscription_reminders (
 reminder_id TEXT PRIMARY KEY, asset_id TEXT NOT NULL REFERENCES subscription_assets(asset_id),
 reminder_type TEXT NOT NULL CHECK(reminder_type IN ('renewal','balance')),
 due_at TEXT, status TEXT NOT NULL CHECK(status IN ('active','paused','cancelled','blocked')),
 source_version INTEGER NOT NULL, version INTEGER NOT NULL,
 lead_days INTEGER, threshold_value TEXT, currency TEXT,
 last_notification TEXT, next_notification TEXT, updated_at TEXT NOT NULL
);
CREATE TABLE subscription_notifications (
 event_key TEXT PRIMARY KEY, reminder_id TEXT NOT NULL REFERENCES subscription_reminders(reminder_id),
 reminder_version INTEGER NOT NULL, source_version INTEGER NOT NULL,
 job_id INTEGER NOT NULL REFERENCES jobs(id), attempt_id TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('sending','sent','failed','unknown','skipped')),
 message_id TEXT, prepared_at TEXT NOT NULL, finished_at TEXT
);
