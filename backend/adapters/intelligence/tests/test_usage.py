import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

from assisthub_core.contracts import USAGE_FIELDS, validate_usage
from assisthub_core.usage import ledger
from adapters.intelligence.usage import UsageSink, map_usage, new_attempt


def mapped(body=None):
    attempt, started = new_attempt()
    return map_usage(body, attempt_id=attempt, started_at=started,
                     requested_model='fake/requested', outcome='response', http_status=200)


class UsageTests(unittest.TestCase):
    def test_accounting_inclusive_counts_and_provenance(self):
        record = mapped({'model': 'actual/model', 'provider': 'actual-provider', 'id': 'resp-test',
                         'usage': {'prompt_tokens': 100, 'completion_tokens': 20,
                                   'prompt_tokens_details': {'cached_tokens': 60},
                                   'completion_tokens_details': {'reasoning_tokens': 12}, 'cost': 0.004,
                                   'prompt': 'private', 'api_key': 'private'}})
        validate_usage(record)
        self.assertEqual(set(record), set(USAGE_FIELDS))
        self.assertEqual((record['input_tokens'], record['cached_input_tokens'], record['output_tokens']), (100, 60, 20))
        self.assertEqual(record['raw_usage']['reasoning_tokens'], 12)
        self.assertEqual(record['provider'], 'actual-provider')
        self.assertEqual(record['raw_usage']['gateway'], 'openrouter')
        self.assertEqual(record['cost_status'], 'known')
        self.assertEqual(record['pricing_version'], 'openrouter:response.usage.cost:USD')
        self.assertNotIn('private', json.dumps(record))

    def test_absent_invalid_billing_and_provider_unknown(self):
        for cost in (None, -1, '0.1', True, float('nan'), float('inf')):
            with self.subTest(cost=cost):
                record = mapped({'usage': {'cost': cost}})
                validate_usage(record)
                self.assertIsNone(record['cost_usd'])
                self.assertEqual(record['cost_status'], 'unknown')
                self.assertIsNone(record['pricing_version'])
                self.assertEqual(record['provider'], 'unknown')
                self.assertIsNone(record['response_model'])
        record = mapped()
        for key in ('input_tokens', 'cached_input_tokens', 'output_tokens', 'cost_usd'):
            self.assertIsNone(record[key])
        self.assertEqual(mapped({'usage': {'cost': 0}})['cost_status'], 'known')

    def test_real_ledger_spool_replay_and_ambiguous_ack_idempotency(self):
        # Local SQLite exercises the real Core contracts/ledger implementation.
        # Minimal usage table fixture mirrors fields and primary-key semantics;
        # no production database or schema/migration file is touched.
        db = sqlite3.connect(':memory:')
        columns = [name for name in USAGE_FIELDS if name != 'raw_usage'] + ['raw_usage_json']
        db.execute('CREATE TABLE usage_ledger (' + ','.join(
            name + (' TEXT PRIMARY KEY' if name == 'attempt_id' else '') for name in columns) + ')')
        record = mapped({'usage': {'prompt_tokens': 10, 'completion_tokens': 3}})
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp) / 'usage'
            def offline(record):
                raise OSError('Core unavailable')
            sink = UsageSink(offline, directory)
            sink.record(record)
            paths = list(directory.glob('*.json'))
            self.assertEqual(len(paths), 1)
            self.assertEqual(os.stat(paths[0]).st_mode & 0o777, 0o600)
            self.assertEqual(os.stat(directory).st_mode & 0o777, 0o700)
            def lost_ack(record):
                ledger.record(db, record)
                raise OSError('ack lost after commit')
            sink.submit = lost_ack
            self.assertEqual(sink.replay(), 0)
            self.assertEqual(db.execute('SELECT count(*) FROM usage_ledger').fetchone()[0], 1)
            sink = UsageSink(lambda r: ledger.record(db, r), directory)
            self.assertEqual(sink.replay(), 1)
            self.assertEqual(sink.replay(), 0)
            sink.record(record)
            self.assertEqual(db.execute('SELECT count(*) FROM usage_ledger').fetchone()[0], 1)
            row = db.execute('SELECT input_tokens,cost_usd,cost_status,provider FROM usage_ledger').fetchone()
            self.assertEqual(row, (10, None, 'unknown', 'unknown'))
        db.close()

    def test_bounded_spool_and_conflicting_attempt(self):
        with tempfile.TemporaryDirectory() as tmp:
            def offline(record):
                raise OSError('offline')
            sink = UsageSink(offline, Path(tmp) / 'usage', max_files=1)
            record = mapped()
            sink.record(record)
            sink.record(record)
            with self.assertRaises(OSError):
                sink.record(mapped())
            with self.assertRaises(ValueError):
                sink.record(dict(record, input_tokens=5))
            self.assertEqual(len(list(sink.directory.glob('*.json'))), 1)
            sink.submit = lambda r: None  # No valid ack; retain.
            self.assertEqual(sink.replay(), 0)
            sink.submit = lambda r: True
            self.assertEqual(sink.replay(), 1)

    def test_invalid_record_never_spooled(self):
        with tempfile.TemporaryDirectory() as tmp:
            sink = UsageSink(lambda r: True, Path(tmp) / 'usage')
            with self.assertRaises(ValueError):
                sink.record({'attempt_id': 'bad'})
            self.assertFalse(list(sink.directory.glob('*.json')))
