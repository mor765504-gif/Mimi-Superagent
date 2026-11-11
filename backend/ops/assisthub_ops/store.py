"""Neon/Postgres store with the MemoryStore contract. Autocommit: every write is durable on its own."""
from __future__ import annotations

import json
from typing import Optional

from psycopg.types.json import Jsonb

INCIDENT_FIELDS = {'status', 'severity', 'reason_code', 'summary', 'user_action', 'inhibited', 'last_seen_at', 'resolved_at',
                   'notify_pending', 'notified_at', 'resolve_notify_pending', 'resolve_notified_at', 'notify_attempts',
                   'last_notify_error'}


def _json(value):
    return Jsonb(json.loads(json.dumps(value, default=str)))


class PgStore:
    def __init__(self, conn):
        self.conn = conn

    def components(self):
        return self.conn.execute(
            'SELECT component_id, display_name, desired_state, depends_on, expectations FROM ops_components ORDER BY component_id').fetchall()

    def current_health(self, cid) -> Optional[dict]:
        return self.conn.execute('SELECT health, reason_code, since, observed_at, valid_until FROM ops_health_current WHERE component_id = %s', (cid,)).fetchone()

    def upsert_current(self, row):
        self.conn.execute(
            """INSERT INTO ops_health_current(component_id, health, reason_code, summary, detail, user_action, since, observed_at, valid_until, probe_version)
               VALUES (%(component_id)s, %(health)s, %(reason_code)s, %(summary)s, %(detail)s, %(user_action)s, %(since)s, %(observed_at)s, %(valid_until)s, %(probe_version)s)
               ON CONFLICT (component_id) DO UPDATE SET health = EXCLUDED.health, reason_code = EXCLUDED.reason_code,
                 summary = EXCLUDED.summary, detail = EXCLUDED.detail, user_action = EXCLUDED.user_action, since = EXCLUDED.since,
                 observed_at = EXCLUDED.observed_at, valid_until = EXCLUDED.valid_until, probe_version = EXCLUDED.probe_version""",
            {**row, 'detail': _json(row['detail'])})

    def add_transition(self, row):
        self.conn.execute(
            """INSERT INTO ops_health_transitions(component_id, from_health, to_health, reason_code, summary, at)
               VALUES (%(component_id)s, %(from_health)s, %(to_health)s, %(reason_code)s, %(summary)s, %(at)s)""", row)

    def open_incident(self, cid) -> Optional[dict]:
        return self.conn.execute("SELECT * FROM ops_incidents WHERE component_id = %s AND status = 'open'", (cid,)).fetchone()

    def insert_incident(self, row):
        self.conn.execute(
            """INSERT INTO ops_incidents(component_id, status, severity, reason_code, summary, user_action, inhibited,
                                         opened_at, last_seen_at, notify_pending, evidence)
               VALUES (%(component_id)s, %(status)s, %(severity)s, %(reason_code)s, %(summary)s, %(user_action)s, %(inhibited)s,
                       %(opened_at)s, %(last_seen_at)s, %(notify_pending)s, %(evidence)s)
               ON CONFLICT (component_id) WHERE status = 'open' DO NOTHING""",
            {**row, 'evidence': _json(row['evidence'])})

    def update_incident(self, incident_id, fields):
        unknown = set(fields) - INCIDENT_FIELDS
        if unknown:
            raise ValueError(f'unknown incident fields {sorted(unknown)}')
        assignments = ', '.join(f'{name} = %({name})s' for name in fields)
        self.conn.execute(f'UPDATE ops_incidents SET {assignments} WHERE id = %(id)s', {**fields, 'id': incident_id})

    def pending_notifications(self):
        return self.conn.execute(
            'SELECT * FROM ops_incidents WHERE notify_pending OR resolve_notify_pending ORDER BY id').fetchall()

    def health_view(self):
        return self.conn.execute('SELECT * FROM ops_health ORDER BY component_id').fetchall()
