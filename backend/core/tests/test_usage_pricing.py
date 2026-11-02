import unittest

from assisthub_core.contracts import validate_usage
from assisthub_core.usage import normalize, pricing

NOW = "2026-09-22T08:00:00+00:00"


def _priced_deepseek(**overrides):
    usage = {"prompt_tokens": 1000, "completion_tokens": 500, "prompt_cache_hit_tokens": 200}
    rec = normalize.from_deepseek_usage(
        usage, attempt_id="p1", subsystem="s", requested_model="deepseek-flash", started_at=NOW,
    )
    rec.update(overrides)
    return rec


class UnknownModelTest(unittest.TestCase):
    def test_unknown_provider_yields_null_cost_never_zero(self):
        rec = normalize.from_generic_usage(
            {"input_tokens": 100, "output_tokens": 10}, attempt_id="u1", subsystem="s",
            provider="acme", requested_model="mystery-model", started_at=NOW,
        )
        priced = pricing.price(rec)
        self.assertIsNone(priced["cost_usd"])
        self.assertEqual(priced["cost_status"], "unknown")
        self.assertIsNone(priced["pricing_version"])
        validate_usage(priced)

    def test_no_token_counts_yields_null_cost_even_for_known_model(self):
        rec = normalize.from_deepseek_usage({}, attempt_id="u2", subsystem="s",
                                            requested_model="deepseek-flash", started_at=NOW)
        priced = pricing.price(rec)
        self.assertIsNone(priced["cost_usd"])
        self.assertEqual(priced["cost_status"], "unknown")


class AzureUnknownPricingTest(unittest.TestCase):
    def test_deployment_and_response_model_never_borrow_other_provider_prices(self):
        for requested, response in (("fixture-luna-deployment", "gpt-6-luna"),
                                    ("deepseek-flash", "deepseek-flash"),
                                    ("deepseek/deepseek-v4-flash", "deepseek/deepseek-v4-flash")):
            with self.subTest(requested=requested):
                rec = _priced_deepseek(provider="azure", requested_model=requested,
                                       response_model=response)
                priced = pricing.price(rec)
                self.assertEqual(priced["provider"], "azure")
                self.assertIsNone(priced["cost_usd"])
                self.assertEqual(priced["cost_status"], "unknown")
                self.assertIsNone(priced["pricing_version"])
                validate_usage(priced)


class DeepSeekUnconfirmedPricingTest(unittest.TestCase):
    def test_deepseek_price_is_capped_at_estimated_never_known(self):
        priced = pricing.price(_priced_deepseek())
        self.assertIsNotNone(priced["cost_usd"])
        self.assertGreater(priced["cost_usd"], 0)
        self.assertEqual(priced["cost_status"], "estimated")
        self.assertEqual(priced["pricing_version"], pricing.PRICING_VERSION)
        validate_usage(priced)

    def test_cost_accounts_for_cached_input_discount(self):
        full_price = pricing.price(_priced_deepseek())["cost_usd"]
        no_cache = _priced_deepseek()
        no_cache["cached_input_tokens"] = 0
        no_cache_price = pricing.price(no_cache)["cost_usd"]
        self.assertLess(full_price, no_cache_price)


class OpenRouterDeepSeekPricingTest(unittest.TestCase):
    def test_openrouter_deepseek_is_estimated_with_no_peak_schedule(self):
        rec = _priced_deepseek(provider="openrouter", requested_model="deepseek/deepseek-v4-flash",
                               response_model="deepseek/deepseek-v4-flash", started_at="2026-09-22T02:00:00+00:00")
        priced = pricing.price(rec)
        # 800 uncached input, 200 cached, 500 output at the pinned GMICloud rates.
        expected = round(800 * 0.091 / 1e6 + 200 * 0.0182 / 1e6 + 500 * 0.182 / 1e6, 8)
        self.assertEqual(priced["cost_usd"], expected)
        self.assertEqual(priced["cost_status"], "estimated")
        validate_usage(priced)


class DeepSeekPeakPricingTest(unittest.TestCase):
    """Official DeepSeek table (2026-09-23): peak is 01-04 and 06-10 UTC on weekdays,
    off-peak is half. 800 billed + 200 cached input, 500 output."""

    def cost_at(self, started_at):
        return pricing.price(_priced_deepseek(started_at=started_at))["cost_usd"]

    def test_weekday_peak_window_uses_peak_rates(self):
        self.assertAlmostEqual(self.cost_at("2026-09-22T02:30:00+00:00"), 0.0008412)
        self.assertAlmostEqual(self.cost_at("2026-09-22T09:59:00+00:00"), 0.0008412)

    def test_outside_window_and_weekend_use_off_peak_rates(self):
        self.assertAlmostEqual(self.cost_at("2026-09-22T04:00:00+00:00"), 0.0004206)
        self.assertAlmostEqual(self.cost_at("2026-09-22T12:00:00+00:00"), 0.0004206)
        self.assertAlmostEqual(self.cost_at("2026-09-26T02:30:00+00:00"), 0.0004206)  # Saturday

    def test_window_is_read_in_utc(self):
        # 10:30 +08 is 02:30 UTC on a Tuesday: peak.
        self.assertAlmostEqual(self.cost_at("2026-09-22T10:30:00+08:00"), 0.0008412)

    def test_unknown_time_is_billed_at_peak(self):
        self.assertAlmostEqual(self.cost_at(None), 0.0008412)

    def test_retired_model_names_and_unlisted_models(self):
        rec = _priced_deepseek(requested_model="deepseek-v4-flash", response_model="deepseek-v4-flash",
                               started_at="2026-09-22T02:30:00+00:00")
        self.assertAlmostEqual(pricing.price(rec)["cost_usd"], 0.0008412)
        rec = _priced_deepseek(requested_model="deepseek-chat", response_model="deepseek-chat")
        self.assertEqual(pricing.price(rec)["cost_status"], "unknown")


class ConfirmedProviderKnownStatusTest(unittest.TestCase):
    """A hypothetical controller-confirmed table proves 'known' is reachable
    (production only ships the unconfirmed DeepSeek placeholder table)."""

    def test_confirmed_table_yields_known_status(self):
        rec = normalize.from_generic_usage(
            {"input_tokens": 1000, "output_tokens": 1000}, attempt_id="k1", subsystem="s",
            provider="test-confirmed", requested_model="test-model", started_at=NOW,
        )
        table = {"test-confirmed": {"test-model": {"input": 1.0, "cached_input": None, "output": 2.0}}}
        priced = pricing.price(rec, table=table, unconfirmed=frozenset())
        self.assertEqual(priced["cost_status"], "known")
        self.assertAlmostEqual(priced["cost_usd"], 0.003)
        validate_usage(priced)

    def test_estimated_tokens_stay_estimated_even_on_confirmed_table(self):
        # Simulate a byte-count-estimated input alongside a (also estimated,
        # e.g. from a prior similar call) output token count: both token
        # counts are present, so pricing *could* compute a number, but the
        # estimated_from marker must still cap the status at "estimated".
        rec = normalize.from_generic_usage(
            {"input_tokens": 1000, "output_tokens": 1000}, attempt_id="k2", subsystem="s",
            provider="test-confirmed", requested_model="test-model", started_at=NOW,
        )
        rec["raw_usage"] = dict(rec["raw_usage"], estimated_from="byte_count")
        table = {"test-confirmed": {"test-model": {"input": 1.0, "cached_input": None, "output": 2.0}}}
        priced = pricing.price(rec, table=table, unconfirmed=frozenset())
        self.assertIsNotNone(priced["cost_usd"])
        self.assertEqual(priced["cost_status"], "estimated")


if __name__ == "__main__":
    unittest.main()
