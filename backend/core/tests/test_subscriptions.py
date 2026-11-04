from core.tests.authority_fixture import trusted_tools
from assisthub_core import contracts
"""Local subscription persistence, evidence, tools and reminder acceptance."""
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from assisthub_core.store import Store, MIGRATIONS, SchemaError, _connect, _check_schema_version
from assisthub_core.tasks import TaskInputError
from assisthub_core.tools.registry import ToolContext, call_tool
from tests.test_integration_migrations import CONTEXT_V17_SQL, assert_v17_context_upgrade, seed_legacy_context, source_v18_sql

NOW = datetime(2026, 9, 30, 8, tzinfo=timezone.utc)


class SubscriptionFixture:

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='p8-', dir='/tmp')
        self.root = Path(self.tmp.name)
        self.store = Store(self.root/'db', self.root/'blobs')

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def command(self, name, **args):
        return self.store.command(name, args, NOW)

    def asset(self, **kwargs):
        args = dict(service_name='Example API', account_alias='personal', source_ref='manual:confirmed',
                    request_key='asset-1', status='active')
        args.update(kwargs)
        return self.command('record_subscription', **args)['asset']

    def observation(self, asset_id, **kwargs):
        args = dict(asset_id=asset_id, kind='invoice', original_value='20.00', original_currency='USD',
                    source_ref='bill:example', raw_locator='invoice:001/page:1', external_id='001',
                    observed_at=NOW.isoformat(), verification='unverified', source_type='document',
                    request_key='obs-1')
        args.update(kwargs)
        return self.command('record_subscription_observation', **args)


    def provider_observation(self, asset_id, **kwargs):
        """Fixture for a separately authorized host read, never the public command."""
        from assisthub_core.subscriptions.host import ObservationService
        observed = kwargs.get('observed_at', NOW.isoformat())
        status = 'unavailable' if kwargs.get('verification') == 'unavailable' else 'ok'
        return ObservationService(self.store, clock=lambda: NOW).record_provider_balance(dict(
            asset_id=asset_id, source_ref='api:fixture', raw_locator=kwargs.get('external_id', '001'),
            observed_at=observed, request_key=kwargs.get('request_key', 'obs-1'),
            response=dict(status=status, kind='balance', value=kwargs.get('original_value', '20.00'),
                          currency=kwargs.get('original_currency', 'USD'))), privileged=True)


class SubscriptionState(SubscriptionFixture, unittest.TestCase):
    def test_unknown_currency_version_and_history(self):
        asset = self.asset(recurring_amount_minor=2000, billing_currency='MYR', product_plan='Basic')
        self.assertIsNone(asset['renewal_at'])
        self.assertIsNone(asset['auto_renew'])
        invoice = self.observation(asset['asset_id'])['observation']
        updated = self.command('record_subscription', asset_id=asset['asset_id'], expected_version=1,
                               product_plan='Pro', source_ref='manual:change', request_key='asset-2')['asset']
        self.assertEqual(updated['version'], 2)
        self.assertEqual(updated['billing_currency'], 'MYR')
        self.assertEqual(invoice['original_currency'], 'USD')
        history = self.store.conn.execute('SELECT snapshot_json FROM subscription_asset_versions ORDER BY version').fetchall()
        self.assertEqual([json.loads(r[0])['product_plan'] for r in history], ['Basic', 'Pro'])
        self.assertEqual(self.store.conn.execute('SELECT original_value FROM subscription_observations').fetchone()[0], '20.00')

    def test_invoice_dedupe_across_request_keys_and_conflict(self):
        aid = self.asset()['asset_id']
        first = self.observation(aid)
        repeat = self.observation(aid, request_key='different', raw_locator='copy/page:1')
        self.assertFalse(repeat['applied'])
        self.assertEqual(repeat['observation']['observation_id'], first['observation']['observation_id'])
        conflict = self.observation(aid, request_key='third', original_value='21.00')
        self.assertEqual(conflict['reason'], 'source_conflict')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM subscription_observations').fetchone()[0], 1)
        fallback = dict(external_id=None, billing_period='2026-09', content_hash='sha256:'+'a'*64)
        self.observation(aid, request_key='fallback1', **fallback)
        self.assertFalse(self.observation(aid, request_key='fallback2', **fallback)['applied'])

    def test_request_key_reuse_different_payload_rejected(self):
        self.asset()
        receipt = self.command('record_subscription', service_name='Different', source_ref='manual:confirmed', request_key='asset-1')
        self.assertEqual(receipt['reason'], 'request_conflict')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM subscription_assets').fetchone()[0], 1)

    def test_concurrent_updates_only_one_wins(self):
        aid = self.asset()['asset_id']
        def update(n):
            return self.command('record_subscription', asset_id=aid, expected_version=1,
                                product_plan=str(n), source_ref='manual:update', request_key='update-'+str(n))
        with ThreadPoolExecutor(max_workers=2) as pool:
            receipts = list(pool.map(update, (1, 2)))
        self.assertEqual(sum(r['applied'] for r in receipts), 1)
        self.assertIn('version_conflict', [r['reason'] for r in receipts])
        with self.assertRaises(TaskInputError):
            self.command('record_subscription', asset_id=aid, source_ref='manual:update', request_key='no-version')

    def test_cancel_keeps_history_and_cost_access_dates_separate(self):
        a = self.asset()
        self.observation(a['asset_id'])
        result = self.command('record_subscription', asset_id=a['asset_id'], expected_version=1,
                              status='cancelled', access_until='2026-11-01T00:00:00Z',
                              source_ref='manual:cancel', request_key='cancel')['asset']
        self.assertEqual(result['cancelled_at'], NOW.isoformat())
        self.assertEqual(result['access_until'], '2026-11-01T00:00:00+00:00')
        self.assertEqual(self.store.conn.execute('SELECT original_value FROM subscription_observations').fetchone()[0], '20.00')

    def test_unknown_balance_usage_and_staleness(self):
        aid = self.asset()['asset_id']
        self.observation(aid, kind='usage', original_value='12.4', external_id='usage1',
                         observed_at=(NOW-timedelta(days=10)).isoformat())
        self.observation(aid, kind='balance', original_value=None, original_currency=None,
                         external_id='balance1', request_key='balance', verification='unavailable', source_type='manual')
        ctx = ToolContext(lambda: _connect(self.root/'db', readonly=True), {}, now=lambda: NOW, **trusted_tools())
        result = call_tool('get_subscriptions', {}, ctx)
        item = result['data']['assets'][0]
        self.assertEqual(result['status'], 'unknown')
        self.assertIsNone(item['latest_observations']['balance']['original_value'])
        self.assertTrue(item['latest_observations']['usage']['stale'])
        self.assertIn('renewal_at', item['unknown_fields'])
        with self.assertRaises(TaskInputError):
            self.observation(aid, kind='balance', original_value='0', verification='unavailable', request_key='bad')

    def test_invoice_fallback_dedupes_decimal_formatting_and_normalized_money_is_checked(self):
        aid = self.asset()['asset_id']
        self.observation(aid, external_id=None, billing_period='2026-09', content_hash='sha256:'+'b'*64)
        duplicate = self.observation(aid, request_key='format', external_id=None, billing_period='2026-09',
                                     content_hash='sha256:'+'b'*64, original_value='20.0')
        self.assertFalse(duplicate['applied'])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM subscription_observations').fetchone()[0], 1)
        for value, normalized in ((None, {'amount_minor': 0}), ('20.00', {'amount_minor': 1})):
            with self.subTest(value=value), self.assertRaises(TaskInputError):
                self.observation(aid, original_value=value, normalized=normalized, request_key='badmoney', external_id='badmoney')

    def test_reopen_retains_assets_history_and_request_receipts(self):
        a = self.asset()
        self.observation(a['asset_id'])
        self.store.close()
        self.store = Store(self.root/'db', self.root/'blobs')
        duplicate = self.observation(a['asset_id'], request_key='after-reopen')
        self.assertFalse(duplicate['applied'])
        self.assertEqual(self.asset()['asset_id'], a['asset_id'])

    def test_bad_values_atomic_and_infra_assets_only_write_core(self):
        for changes in ({'recurring_amount_minor': ''}, {'recurring_amount_minor': True},
                        {'recurring_amount_minor': -1}, {'billing_currency': 'usd'}, {'renewal_at': '2026-10-01'},
                        {'owner': 'fake'}, {'auto_renew': ''}, {'source_ref': ''}):
            with self.subTest(changes=changes), self.assertRaises(TaskInputError):
                self.asset(**changes)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM subscription_assets').fetchone()[0], 0)
        for service in ('VPN service', 'VPS'):
            a = self.asset(service_name=service, request_key=service)
            self.assertEqual(a['service_name'], service)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM jobs').fetchone()[0], 0)


class SubscriptionMigrations(unittest.TestCase):
    def test_zero_to_current_and_newer_refused(self):
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td)/'db', Path(td)/'blobs') as st:
                self.assertEqual(st.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], str(contracts.SCHEMA_VERSION))
                st.conn.execute("UPDATE schema_meta SET value=? WHERE key='schema_version'", (str(contracts.SCHEMA_VERSION + 1),))
                with self.assertRaises(SchemaError):
                    _check_schema_version(st.conn, readonly=False)
                with self.assertRaises(SchemaError):
                    _check_schema_version(st.conn, readonly=True)

    def test_v8_upgrade_preserves_all_table_definitions_and_rows(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td)/'db'
            with sqlite3.connect(db) as conn:
                for version, path in MIGRATIONS:
                    if version <= 8:
                        conn.executescript(path.read_text())
                conn.execute("INSERT INTO schema_meta VALUES ('schema_version','8')")
                conn.execute("INSERT INTO travel_requests VALUES ('sentinel','op','request','{\"ok\":true}')")
                conn.execute("INSERT INTO travel_ingress VALUES ('i','owner','op','msg','{}','2026-09-30')")
                conn.execute("INSERT INTO travel_watches VALUES ('w','owner',1,'active','{}',NULL,'2027-01-01',NULL,'today','today')")
                conn.execute("INSERT INTO blobs VALUES ('sentinel','text/plain',1,'today')")
                seed_legacy_context(conn)
                tables = dict(conn.execute("SELECT name, sql FROM sqlite_master WHERE type='table'"))
                before = {t: conn.execute('SELECT * FROM "'+t+'"').fetchall() for t in tables if t != 'schema_meta'}
            with Store(db, Path(td)/'blobs') as st:
                for table, sql in tables.items():
                    if table in CONTEXT_V17_SQL:
                        assert_v17_context_upgrade(self, st.conn, table, sql, before[table])
                        continue
                    if table == 'source_events':
                        sql = source_v18_sql(sql)
                        before[table] = [tuple(r) + (None, None, None) for r in before[table]]
                    self.assertEqual(st.conn.execute('SELECT sql FROM sqlite_master WHERE name=?', (table,)).fetchone()[0], sql)
                for table, rows in before.items():
                    expected = [tuple(r) + ('legacy', 'shared') for r in rows] if table in CONTEXT_V17_SQL else rows
                    if table == 'context_events':
                        # v20 leaves legacy events without an original request digest.
                        expected = [tuple(r) + (None,) for r in expected]
                    self.assertEqual([tuple(r) for r in st.conn.execute('SELECT * FROM "'+table+'"')], expected)
                self.assertEqual(st.conn.execute('PRAGMA foreign_key_check').fetchall(), [])
                self.assertEqual(st.conn.execute('PRAGMA integrity_check').fetchone()[0], 'ok')

    def test_failed_v9_is_atomic_and_preserves_v8(self):
        from assisthub_core.store import _apply_migrations
        with tempfile.TemporaryDirectory() as td:
            with sqlite3.connect(':memory:') as conn:
                conn.isolation_level = None
                for version, path in MIGRATIONS:
                    if version <= 8:
                        conn.executescript(path.read_text())
                conn.execute("INSERT INTO schema_meta VALUES ('schema_version','8')")
                conn.execute("INSERT INTO travel_requests VALUES ('owner','op','request','{}')")
                migration = Path(td)/'bad.sql'
                migration.write_text(next(p for v, p in MIGRATIONS if v == 9).read_text()+'\nINVALID SQL;\n')
                with self.assertRaises(sqlite3.OperationalError):
                    _apply_migrations(conn, [(9, migration)])
                self.assertEqual(conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '8')
                self.assertEqual(conn.execute('SELECT count(*) FROM travel_requests').fetchone()[0], 1)
                self.assertIsNone(conn.execute("SELECT name FROM sqlite_master WHERE name='subscription_assets'").fetchone())
