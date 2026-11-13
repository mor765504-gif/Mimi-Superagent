"""CORE06 regressions through real normalization, pricing and Store writes."""
import math
from pathlib import Path
import tempfile
import unittest

from assisthub_core.contracts import validate_usage
from assisthub_core.store import Store
from assisthub_core.usage import normalize, pricing
from assisthub_core.usage.query import get_ai_cost

NOW = '2026-11-11T12:00:00+00:00'
ARGS = dict(attempt_id='edge', subsystem='edge', requested_model='deepseek-flash', started_at=NOW)


class UsageBoundaryTest(unittest.TestCase):
    def normalizers(self):
        return (
            (normalize.from_deepseek_usage, {}, ('prompt_tokens', 'completion_tokens', 'prompt_cache_hit_tokens')),
            (normalize.from_generic_usage, {'provider': 'deepseek'}, ('prompt_tokens', 'completion_tokens', 'prompt_cache_hit_tokens')),
            (normalize.from_generic_usage, {'provider': 'openrouter'}, ('input_tokens', 'output_tokens', 'cached_input_tokens')),
            (normalize.from_generic_usage, {'provider': 'azure'}, ('input_tokens', 'output_tokens', 'cached_input_tokens')),
        )

    def test_malformed_counts_are_rejected_before_store(self):
        bad_counts = (-100, -0.5, '-1', 'broken', 'NaN', 'Infinity', math.nan, math.inf, -math.inf, 1.5, True, [], {})
        with tempfile.TemporaryDirectory() as tmp, Store(Path(tmp) / 'db', Path(tmp) / 'blobs') as store:
            for function, extra, fields in self.normalizers():
                for field in fields:
                    for value in bad_counts:
                        raw = dict(zip(fields, (100, 10, 20)))
                        raw[field] = value
                        with self.subTest(provider=extra, field=field, value=value):
                            with self.assertRaises(ValueError):
                                rec = function(raw, **ARGS, **extra)
                                store.record_usage(pricing.price(rec))
            self.assertEqual(store.conn.execute('SELECT count(*) FROM usage_ledger').fetchone()[0], 0)

    def test_cache_details_and_bounds(self):
        shapes = (
            (normalize.from_deepseek_usage, {}, 'prompt_tokens_details'),
            (normalize.from_generic_usage, {'provider': 'deepseek'}, 'input_tokens_details'),
            (normalize.from_generic_usage, {'provider': 'openrouter'}, 'prompt_tokens_details'),
        )
        for function, extra, details in shapes:
            for cached in (-1, 101, 'bad', math.inf):
                with self.subTest(details=details, cached=cached), self.assertRaises(ValueError):
                    function({'prompt_tokens': 100, 'completion_tokens': 10, details: {'cached_tokens': cached}}, **ARGS, **extra)
        for cached in (0, 100):
            rec = normalize.from_deepseek_usage({'prompt_tokens': 100, 'completion_tokens': 0, 'prompt_cache_hit_tokens': cached}, **ARGS)
            validate_usage(pricing.price(rec))

    def test_direct_pricing_and_store_contract_cannot_bypass_validation(self):
        base = normalize.from_deepseek_usage({'prompt_tokens': 100, 'completion_tokens': 10}, **ARGS)
        with tempfile.TemporaryDirectory() as tmp, Store(Path(tmp) / 'db', Path(tmp) / 'blobs') as store:
            for field in ('input_tokens', 'output_tokens', 'cached_input_tokens'):
                for value in (-1, '1', 1.5, True, math.nan, math.inf):
                    bad = dict(base, **{field: value})
                    with self.subTest(field=field, value=value):
                        with self.assertRaises(ValueError):
                            pricing.price(bad)
                        with self.assertRaises(ValueError):
                            validate_usage(bad)
                        with self.assertRaises(ValueError):
                            store.record_usage(bad)
            for status in ('known', 'estimated'):
                for cost in (-1, math.nan, math.inf, -math.inf, True, '0'):
                    bad = dict(base, cost_status=status, cost_usd=cost, pricing_version='test')
                    with self.subTest(status=status, cost=cost):
                        with self.assertRaises(ValueError):
                            store.record_usage(bad)
            self.assertEqual(store.conn.execute('SELECT count(*) FROM usage_ledger').fetchone()[0], 0)

    def test_zero_unknown_estimated_and_known_survive_real_aggregation(self):
        with tempfile.TemporaryDirectory() as tmp:
            db, blobs = Path(tmp) / 'db', Path(tmp) / 'blobs'
            with Store(db, blobs) as store:
                raw = {'prompt_tokens': 0, 'completion_tokens': 0, 'prompt_cache_hit_tokens': 0}
                zero = pricing.price(normalize.from_deepseek_usage(raw, **ARGS))
                self.assertEqual((zero['cost_usd'], zero['cost_status']), (0, 'estimated'))
                self.assertEqual(zero['raw_usage'], raw)
                self.assertTrue(store.record_usage(zero))
                self.assertFalse(store.record_usage(zero))
                unknown = pricing.price(normalize.from_deepseek_usage({}, **dict(ARGS, attempt_id='unknown')))
                self.assertEqual((unknown['cost_usd'], unknown['cost_status']), (None, 'unknown'))
                store.record_usage(unknown)
                measured = normalize.from_generic_usage({'input_tokens': '100', 'output_tokens': 10.0}, provider='confirmed', **dict(ARGS, attempt_id='known'))
                table = {'confirmed': {'deepseek-flash': {'input': 1., 'output': 2., 'cached_input': None}}}
                known = pricing.price(measured, table=table, unconfirmed=set())
                self.assertEqual(known['cost_status'], 'known')
                store.record_usage(known)
                estimated = dict(measured, attempt_id='estimated', raw_usage={'estimated_from': 'bytes'})
                estimated = pricing.price(estimated, table=table, unconfirmed=set())
                self.assertEqual(estimated['cost_status'], 'estimated')
                store.record_usage(estimated)
            with Store(db, blobs) as store:
                result = get_ai_cost(store.conn, '2026-11-11T00:00:00+00:00', '2026-11-12T00:00:00+00:00')
                self.assertEqual(result['data']['call_count'], 4)
                self.assertEqual(result['data']['unknown_cost_calls'], 1)
                self.assertAlmostEqual(result['data']['known_cost_usd'], .00012)
                self.assertAlmostEqual(result['data']['estimated_cost_usd'], .00012)
                self.assertTrue(result['coverage_gaps'])

    def test_byte_estimate_rejects_malformed_bounds(self):
        for value in (-1, -.5, 'bad', math.inf, math.nan, True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize.estimate_from_bytes(value, provider='deepseek', **ARGS)
        for divisor in (0, -1, 0.5, math.inf, None):
            with self.subTest(divisor=divisor), self.assertRaises(ValueError):
                normalize.estimate_from_bytes(100, bytes_per_token=divisor, provider='deepseek', **ARGS)
