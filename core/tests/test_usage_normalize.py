import unittest

from assisthub_core.contracts import USAGE_FIELDS, validate_usage
from assisthub_core.usage import normalize

NOW = "2026-09-22T08:00:00+00:00"


class DeepSeekNormalizeTest(unittest.TestCase):
    def test_maps_prompt_completion_and_cache_fields(self):
        usage = {"prompt_tokens": 120, "completion_tokens": 40, "prompt_cache_hit_tokens": 20,
                  "completion_tokens_details": {"reasoning_tokens": 10}}
        rec = normalize.from_deepseek_usage(
            usage, attempt_id="a1", subsystem="attendance", requested_model="deepseek-flash",
            started_at=NOW,
        )
        self.assertEqual(set(rec), set(USAGE_FIELDS))
        self.assertEqual(rec["input_tokens"], 120)
        self.assertEqual(rec["output_tokens"], 40)
        self.assertEqual(rec["cached_input_tokens"], 20)
        self.assertEqual(rec["provider"], "deepseek")
        self.assertEqual(rec["cost_status"], "unknown")
        self.assertIsNone(rec["cost_usd"])
        self.assertEqual(rec["raw_usage"], usage)  # kept verbatim
        validate_usage(rec)  # already a valid (unpriced) usage record

    def test_falls_back_to_cache_details_when_hit_field_absent(self):
        usage = {"prompt_tokens": 10, "completion_tokens": 5,
                  "prompt_tokens_details": {"cached_tokens": 3}}
        rec = normalize.from_deepseek_usage(
            usage, attempt_id="a2", subsystem="s", requested_model="deepseek-flash", started_at=NOW,
        )
        self.assertEqual(rec["cached_input_tokens"], 3)

    def test_missing_fields_yield_none_not_zero(self):
        rec = normalize.from_deepseek_usage(
            {}, attempt_id="a3", subsystem="s", requested_model="deepseek-flash", started_at=NOW,
        )
        self.assertIsNone(rec["input_tokens"])
        self.assertIsNone(rec["output_tokens"])
        self.assertIsNone(rec["cached_input_tokens"])


class GenericNormalizeTest(unittest.TestCase):
    def test_openai_style_prompt_completion_shape(self):
        rec = normalize.from_generic_usage(
            {"prompt_tokens": 7, "completion_tokens": 3}, attempt_id="g1", subsystem="s",
            provider="openai", requested_model="gpt-x", started_at=NOW,
        )
        self.assertEqual((rec["input_tokens"], rec["output_tokens"]), (7, 3))

    def test_responses_style_input_output_shape(self):
        rec = normalize.from_generic_usage(
            {"input_tokens": 120, "output_tokens": 40,
             "input_tokens_details": {"cached_tokens": 20}},
            attempt_id="g2", subsystem="s", provider="deepseek", requested_model="gpt-5.6-terra",
            started_at=NOW,
        )
        self.assertEqual((rec["input_tokens"], rec["output_tokens"], rec["cached_input_tokens"]), (120, 40, 20))

    def test_unrecognized_shape_yields_none_but_keeps_raw(self):
        raw = {"weird": 1}
        rec = normalize.from_generic_usage(
            raw, attempt_id="g3", subsystem="s", provider="mystery", requested_model="m", started_at=NOW,
        )
        self.assertIsNone(rec["input_tokens"])
        self.assertIsNone(rec["output_tokens"])
        self.assertEqual(rec["raw_usage"], raw)


class EstimateFromBytesTest(unittest.TestCase):
    def test_estimates_upper_bound_token_count(self):
        rec = normalize.estimate_from_bytes(
            400, attempt_id="e1", subsystem="s", provider="deepseek", requested_model="deepseek-flash",
            started_at=NOW, bytes_per_token=4,
        )
        self.assertEqual(rec["input_tokens"], 100)
        self.assertIsNone(rec["output_tokens"])
        self.assertEqual(rec["raw_usage"]["estimated_from"], "byte_count")
        validate_usage(rec)

    def test_none_byte_count_yields_none_tokens(self):
        rec = normalize.estimate_from_bytes(
            None, attempt_id="e2", subsystem="s", provider="deepseek", requested_model="deepseek-flash",
            started_at=NOW,
        )
        self.assertIsNone(rec["input_tokens"])


if __name__ == "__main__":
    unittest.main()
