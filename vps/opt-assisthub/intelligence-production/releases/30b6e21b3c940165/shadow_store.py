"""Append-only private shadow results. Migration 005 is a deployment prerequisite."""
from psycopg.types.json import Jsonb


class ShadowStore:
    def __init__(self, connection_factory):
        self.connection_factory = connection_factory

    def ready(self):
        with self.connection_factory() as conn:
            row = conn.execute("SELECT version FROM intelligence_schema_migrations WHERE version='005_shadow_results'").fetchone()
            if not row:
                raise ValueError('shadow_results_migration_required')
            if not conn.execute("SELECT version FROM intelligence_schema_migrations WHERE version='007_shadow_terminal'").fetchone():
                raise ValueError('shadow_terminal_migration_required')
            conn.execute('SELECT request_key FROM ai_shadow_results LIMIT 0')
            privileges = conn.execute("SELECT has_table_privilege(current_user,'ai_shadow_results','SELECT') AND has_table_privilege(current_user,'ai_shadow_results','INSERT') AS permitted").fetchone()
            if not privileges['permitted']:
                raise ValueError('shadow_storage_privileges_required')

    def record(self, record):
        if record.get('shadow_only') is not True or record.get('status') not in ('review', 'rejected', 'failed'):
            raise ValueError('shadow_result_required')
        with self.connection_factory() as conn:
            # Request and reservation identity are bound by the ledger row.
            inserted = conn.execute('''INSERT INTO ai_shadow_results
                (request_key,reservation_id,role,route,request_hash,payload_hash,
                 schema_version,prompt_hash,input_payload,generation_terminal,status,error_code,result,validation)
                SELECT %s,id,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s
                FROM ai_budget_reservations WHERE id=%s AND request_key=%s AND route=%s
                AND usage->>'budget_request_hash'=%s
                ON CONFLICT (request_key) DO NOTHING RETURNING request_key''',
                (record['request_key'], record['role'], record['route'], record['request_hash'],
                 record['payload_hash'], record['schema_version'], record['prompt_hash'], Jsonb(record['input_payload']),
                 record['generation_terminal'],
                 record['status'], record['error_code'],
                 Jsonb(record['result']), Jsonb(record['validation']), record['reservation_id'],
                 record['request_key'], record['route'], record['request_hash'])).fetchone()
            if not inserted:
                raise ValueError('shadow_result_identity_conflict')
