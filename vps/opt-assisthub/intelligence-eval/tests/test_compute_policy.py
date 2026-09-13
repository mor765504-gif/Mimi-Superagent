import io
import json
import os
import unittest
from decimal import Decimal
from copy import deepcopy
from unittest.mock import patch

from compute_policy import (ASTRA, LUNA, SOL, TERRA, BudgetExceeded,
                            estimate_cost, reservation_estimate, route_for,
                            route_enabled, hard_limits)
from provider import Provider


class ComputePolicy(unittest.TestCase):
    def test_formal_route_preserves_terra_sol(self):
        route = route_for()
        self.assertEqual((route['model'], route['fallback']), (TERRA, SOL))

    def test_shadow_route_is_luna_without_fallback(self):
        route = route_for('crawl_shadow_screen')
        self.assertEqual(route['model'], LUNA)
        self.assertIsNone(route['fallback'])

    def test_astra_requires_explicit_route(self):
        self.assertEqual(route_for(explicit_complex=True)['model'], ASTRA)

    def test_reservation_rounds_up_and_includes_fallback(self):
        amount = reservation_estimate('canonical_extraction', {'facts': ['x']})
        self.assertGreaterEqual(amount, 0)
        self.assertEqual(amount.as_tuple().exponent, -2)
        self.assertGreater(estimate_cost(TERRA, 1000, 100), estimate_cost(LUNA, 1000, 100))

    def test_routes_are_disabled_by_default(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(route_enabled('crawl_shadow_screen'))

    def test_budget_limits_can_be_configured_without_code_change(self):
        with patch.dict(os.environ, {'ASSISTHUB_BUDGET_PER_RUN_USD':'0.07'}, clear=True):
            self.assertEqual(hard_limits()['per_run'], Decimal('0.07'))


class ProviderRouting(unittest.TestCase):
    def opener(self, response):
        calls = []
        def open_(req, timeout):
            calls.append(json.loads(req.data))
            return io.BytesIO(json.dumps(response).encode())
        return calls, open_

    def test_shadow_calls_luna(self):
        calls, open_ = self.opener({'status':'completed','model':LUNA,'output_text':
            '{"needs_formal_extraction":true,"complexity":"normal","reason":"x"}'})
        p = Provider('https://provider.example','key',opener=open_)
        result, meta = p.shadow_screen({'facts': []})
        self.assertTrue(result['needs_formal_extraction'])
        self.assertEqual((calls[0]['model'], meta['route']), (LUNA, 'crawl_shadow_screen'))

    def test_astra_requires_explicit_flag(self):
        calls, open_ = self.opener({'status':'completed','model':ASTRA,'output_text':
            '{"summary":"ok","recommendations":[]}'})
        p = Provider('https://provider.example','key',opener=open_)
        with self.assertRaises(ValueError):
            p.synthesize({'facts': []})
        result, meta = p.synthesize({'facts': []}, explicit=True)
        self.assertEqual(result['summary'], 'ok')
        self.assertEqual((calls[0]['model'], meta['route']), (ASTRA, 'complex_synthesis'))


if __name__ == '__main__':
    unittest.main()
