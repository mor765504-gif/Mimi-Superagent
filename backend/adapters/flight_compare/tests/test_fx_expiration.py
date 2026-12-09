"""Durable regressions promoted from the original adapter triage evidence."""
import unittest
from unittest.mock import patch
from adapters.flight_compare.fx import BocRates
from adapters.flight_compare.tests.test_fx import BOC_PAGE

class Regressions(unittest.TestCase):

    def test_F05_expired_failure(self):
        clock = [0]
        fetches = [BOC_PAGE, OSError('offline')]

        def fetch():
            value = fetches.pop(0)
            if isinstance(value, Exception):
                raise value
            return value
        with patch('adapters.flight_compare.fx.time.monotonic', side_effect=lambda: clock[0]):
            fx = BocRates(ttl_s=10, fetch=fetch)
            self.assertIn('HKD', fx.rates({'HKD'}))
            clock[0] = 11
            self.assertEqual(fx.rates({'HKD'}), {})

    def test_exact_expiration_empty_refresh_and_recovery(self):
        clock = [0]
        responses = iter([BOC_PAGE, '<html>maintenance</html>', BOC_PAGE])
        with patch('adapters.flight_compare.fx.time.monotonic', side_effect=lambda: clock[0]):
            rates = BocRates(ttl_s=10, fetch=lambda: next(responses))
            original = rates.rates({'HKD'})
            clock[0] = 9
            self.assertEqual(rates.rates({'HKD'}), original)
            clock[0] = 10
            self.assertEqual(rates.rates({'HKD'}), {})
            self.assertEqual(rates.rates({'HKD'}), original)
