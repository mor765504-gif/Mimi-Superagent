"""Single-attempt adapter over the existing shared worker ledger.

The connection factory must supply a psycopg-compatible transaction context with
mapping rows. No connections or model calls occur at import. The caller must
verify the same CountedQuote immediately before sending exactly one request;
retries require fresh keys and reservations. Migration 004 is required, even for
the legacy-named role. Reported usage is not independent invoice verification.
"""
from copy import deepcopy
from decimal import Decimal

from psycopg.types.json import Jsonb
from budget_gateway import ROLES, verify_quote
from compute_policy import BudgetExceeded
from worker import settle_budget

MIGRATION = '004_model_roles'


class SharedLedger:
    def __init__(self, connection_factory, limits):
        if not callable(connection_factory) or not isinstance(limits, dict):
            raise BudgetExceeded('explicit_ledger_configuration_required')
        if set(limits) != {'monthly', 'daily', 'per_run'}:
            raise BudgetExceeded('explicit_budget_limits_required')
        if any(not isinstance(v, Decimal) or not v.is_finite() or v < 0
               for v in limits.values()):
            raise BudgetExceeded('invalid_budget_limit')
        self.connection_factory = connection_factory
        self.limits = dict(limits)

    def reserve(self, request_key, route, body, quote):
        snapshot = deepcopy(body)
        if (not isinstance(request_key, str) or not request_key.strip()
                or route not in ROLES or snapshot.get('model') != ROLES[route][0]):
            raise BudgetExceeded('invalid_reservation_request')
        verify_quote(snapshot, quote)
        amount = quote.reserved_usd
        if amount > self.limits['per_run']:
            raise BudgetExceeded('per_run_budget_exceeded')
        try:
            with self.connection_factory() as conn:
                conn.execute("SET LOCAL TIME ZONE 'UTC'")
                conn.execute("SELECT pg_advisory_xact_lock(hashtextextended('assisthub-compute-budget',0))")
                if not conn.execute('SELECT version FROM intelligence_schema_migrations WHERE version=%s', (MIGRATION,)).fetchone():
                    raise BudgetExceeded('model_roles_migration_required')
                if conn.execute('SELECT id FROM ai_budget_reservations WHERE request_key=%s', (request_key,)).fetchone():
                    raise BudgetExceeded('reservation_already_exists')
                totals = conn.execute("""SELECT
                  COALESCE(SUM(CASE WHEN status='reserved' THEN estimated_usd ELSE COALESCE(actual_usd,estimated_usd) END)
                    FILTER (WHERE status='reserved' OR usage->>'budget_cost_uncertain'='true'
                      OR period_day=CURRENT_DATE OR settled_at::date=CURRENT_DATE),0) day_total,
                  COALESCE(SUM(CASE WHEN status='reserved' THEN estimated_usd ELSE COALESCE(actual_usd,estimated_usd) END)
                    FILTER (WHERE status='reserved' OR usage->>'budget_cost_uncertain'='true'
                      OR period_month=date_trunc('month',CURRENT_DATE)::date
                      OR date_trunc('month',settled_at)::date=date_trunc('month',CURRENT_DATE)::date),0) month_total
                  FROM ai_budget_reservations WHERE status IN ('reserved','settled','failed')""").fetchone()
                for period, field in (('daily', 'day_total'), ('monthly', 'month_total')):
                    if Decimal(str(totals[field])) + amount > self.limits[period]:
                        raise BudgetExceeded(period + '_budget_exceeded')
                row = conn.execute("""INSERT INTO ai_budget_reservations
                  (request_key,job_id,route,model,estimated_input_tokens,estimated_output_tokens,estimated_usd,usage)
                  VALUES(%s,NULL,%s,%s,%s,%s,%s,%s)
                  ON CONFLICT(request_key) DO NOTHING RETURNING *""",
                  (request_key, route, snapshot['model'], quote.input_tokens,
                   snapshot['max_output_tokens'], amount,
                   Jsonb({'budget_request_hash': quote.request_hash}))).fetchone()
                if row is None:
                    raise BudgetExceeded('reservation_already_exists')
                result = dict(row)
            # Exiting the context must commit successfully before the caller can send.
            return result
        except BudgetExceeded:
            raise
        except Exception:
            raise BudgetExceeded('budget_ledger_unavailable') from None

    def settle(self, reservation, meta, status='succeeded'):
        if status not in ('succeeded', 'failed'):
            raise BudgetExceeded('invalid_settlement_status')
        try:
            with self.connection_factory() as conn:
                conn.execute("SET LOCAL TIME ZONE 'UTC'")
                current = conn.execute('SELECT * FROM ai_budget_reservations WHERE id=%s FOR UPDATE',
                                       (reservation['id'],)).fetchone()
                if not current:
                    raise BudgetExceeded('unknown_reservation')
                if current['status'] != 'reserved':
                    return
                # Never price against caller-controlled reservation data or model identity.
                clean = deepcopy(meta) if isinstance(meta, dict) else {}
                expected = current['model']
                actual = clean.get('provider_model')
                identity_ok = (clean.get('model') == expected and isinstance(actual, str)
                               and (actual == expected or actual.startswith(expected + '-')))
                if not identity_ok:
                    clean['usage'] = {}
                    status = 'failed'
                # Binding belongs to our reservation, never to provider metadata.
                usage = clean.get('usage')
                usage = dict(usage) if isinstance(usage, dict) else {}
                usage.pop('budget_request_hash', None)
                original_usage = current.get('usage') or {}
                if isinstance(original_usage, dict) and 'budget_request_hash' in original_usage:
                    usage['budget_request_hash'] = original_usage['budget_request_hash']
                clean['usage'] = usage
                clean['model'] = expected
                if not isinstance(clean.get('attempts'), list):
                    clean['attempts'] = []
                settle_budget(conn, current, clean, status)
        except BudgetExceeded:
            raise
        except Exception:
            raise BudgetExceeded('budget_ledger_unavailable') from None
