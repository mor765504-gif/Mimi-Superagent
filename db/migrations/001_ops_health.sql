-- AssistHub ops probe, phase 0: component registry, current health, transitions,
-- incidents. Idempotent and additive. Run with the owner role.

CREATE TABLE IF NOT EXISTS ops_components (
  component_id text PRIMARY KEY,
  display_name text NOT NULL,
  kind text NOT NULL,
  desired_state text NOT NULL DEFAULT 'active' CHECK (desired_state IN ('active','maintenance','disabled')),
  desired_reason text,
  depends_on text[] NOT NULL DEFAULT '{}',
  expectations jsonb NOT NULL DEFAULT '{}',
  capabilities text[] NOT NULL DEFAULT '{}',
  updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS ops_health_current (
  component_id text PRIMARY KEY REFERENCES ops_components(component_id),
  health text NOT NULL CHECK (health IN ('healthy','degraded','failed','unknown','not_applicable')),
  reason_code text NOT NULL,
  summary text NOT NULL,
  detail jsonb NOT NULL DEFAULT '{}',
  user_action boolean NOT NULL DEFAULT false,
  since timestamptz NOT NULL,
  observed_at timestamptz NOT NULL,
  valid_until timestamptz NOT NULL,
  probe_version text NOT NULL
);

CREATE TABLE IF NOT EXISTS ops_health_transitions (
  id bigserial PRIMARY KEY,
  component_id text NOT NULL REFERENCES ops_components(component_id),
  from_health text,
  to_health text NOT NULL,
  reason_code text NOT NULL,
  summary text,
  at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ops_health_transitions_component_at ON ops_health_transitions(component_id, at DESC);

CREATE TABLE IF NOT EXISTS ops_incidents (
  id bigserial PRIMARY KEY,
  component_id text NOT NULL REFERENCES ops_components(component_id),
  status text NOT NULL CHECK (status IN ('open','resolved')),
  severity text NOT NULL CHECK (severity IN ('warning','critical')),
  reason_code text NOT NULL,
  summary text NOT NULL,
  user_action boolean NOT NULL DEFAULT false,
  inhibited boolean NOT NULL DEFAULT false,
  opened_at timestamptz NOT NULL DEFAULT now(),
  last_seen_at timestamptz NOT NULL DEFAULT now(),
  resolved_at timestamptz,
  notify_pending boolean NOT NULL DEFAULT false,
  notified_at timestamptz,
  resolve_notify_pending boolean NOT NULL DEFAULT false,
  resolve_notified_at timestamptz,
  notify_attempts int NOT NULL DEFAULT 0,
  last_notify_error text,
  evidence jsonb NOT NULL DEFAULT '{}'
);
CREATE UNIQUE INDEX IF NOT EXISTS ops_incidents_one_open ON ops_incidents(component_id) WHERE status = 'open';
CREATE INDEX IF NOT EXISTS ops_incidents_opened ON ops_incidents(opened_at DESC);

-- Readers use this view: an expired or missing observation is never green.
CREATE OR REPLACE VIEW ops_health AS
SELECT c.component_id, c.display_name, c.kind, c.desired_state, c.desired_reason,
       CASE WHEN h.component_id IS NULL THEN 'unknown' WHEN h.valid_until < now() THEN 'unknown' ELSE h.health END AS health,
       CASE WHEN h.component_id IS NULL THEN 'never_observed' WHEN h.valid_until < now() THEN 'observation_expired' ELSE h.reason_code END AS reason_code,
       h.summary, h.user_action, h.since, h.observed_at, h.valid_until,
       i.id AS open_incident_id, i.severity AS incident_severity, i.opened_at AS incident_opened_at
FROM ops_components c
LEFT JOIN ops_health_current h ON h.component_id = c.component_id
LEFT JOIN ops_incidents i ON i.component_id = c.component_id AND i.status = 'open';

COMMENT ON VIEW ops_health IS 'Current AssistHub component health from the deterministic probe (assisthub-ops-probe.timer, no model calls). Expired observations read unknown.';

INSERT INTO ops_components(component_id, display_name, kind, desired_state, desired_reason, depends_on, expectations) VALUES
  ('whatsapp-collector', 'WhatsApp 采集', 'container', 'active', NULL, '{}',
   '{"degrade_after_s": 600, "action_hint": "WhatsApp 需要重新关联设备：ssh -p 2222 root@23.27.96.23 后运行 docker logs -f assisthub-whatsapp，用手机 WhatsApp > 已关联的设备 扫描二维码"}'),
  ('moodle-full-sync', 'Moodle 完整同步', 'container', 'active', NULL, '{}',
   '{"fail_after_s": 180, "action_hint": "运行 ssh -N -L 6080:127.0.0.1:6080 -p 2222 root@23.27.96.23 ，打开 http://127.0.0.1:6080/vnc.html 重新登录 Monash"}'),
  ('attendance-watcher', '签到码监视', 'container', 'active', NULL, '{moodle-full-sync}', '{"fail_after_s": 180}'),
  ('attendance-extractor', '签到码识别', 'systemd_timer', 'active', NULL, '{}', '{}'),
  ('secretary-api', '秘书 API', 'systemd_service', 'active', NULL, '{}', '{}'),
  ('shadow-workers', '后台理解队列', 'systemd_service', 'active', NULL, '{secretary-api}', '{"degrade_after_s": 1800}'),
  ('shadow-discovery', '后台来源发现', 'systemd_timer', 'active', NULL, '{}', '{"max_age_s": 300}'),
  ('strategy-discovery', '每日策略发现', 'systemd_timer', 'active', NULL, '{}', '{"max_age_s": 93600}'),
  ('api-healthcheck', 'API 健康检查定时器', 'systemd_timer', 'active', NULL, '{}', '{"max_age_s": 900}'),
  ('host', 'VPS 主机资源', 'host', 'active', NULL, '{}', '{}'),
  ('ra-monitor', 'RA 岗位监测', 'pipeline', 'maintenance', 'awaiting_source_verification', '{}', '{"fetch_interval_s": 86400}')
ON CONFLICT (component_id) DO NOTHING;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'runcaihub_app') THEN
    GRANT SELECT ON ops_components, ops_health TO runcaihub_app;
    GRANT SELECT, INSERT, UPDATE ON ops_health_current, ops_health_transitions, ops_incidents TO runcaihub_app;
    GRANT USAGE, SELECT ON SEQUENCE ops_health_transitions_id_seq, ops_incidents_id_seq TO runcaihub_app;
    IF to_regclass('public.ai_shadow_queue') IS NOT NULL THEN GRANT SELECT ON ai_shadow_queue TO runcaihub_app; END IF;
    IF to_regclass('public.ra_sources') IS NOT NULL THEN GRANT SELECT ON ra_sources, ra_fetch_runs TO runcaihub_app; END IF;
  END IF;
END $$;
