"""Real upstream piighost + Presidio AnalyzerEngine integration tests."""
import unittest

from presidio_analyzer import Pattern, PatternRecognizer

from deploy.hermes.privacy_gateway.adapters import (
    build_detector,
    build_presidio_analyzer,
    stream_decoder,
)
from deploy.hermes.privacy_gateway.gateway import Gateway, PrivacyRefusal, Scope, Vault


class TestUpstream(unittest.IsolatedAsyncioTestCase):
    async def test_regex_and_all_stream_splits(self):
        scope = Scope("p", "default", "a", "s", 1)
        gw = Gateway(Vault(scope), build_detector(), (("PERSON", "甲某"),))
        original = "甲某 alice@example.test"
        masked = await gw.mask_text(scope, original)
        self.assertNotIn("alice@example.test", masked)
        self.assertNotIn("甲某", masked)
        for split in range(len(masked) + 1):
            decoder = stream_decoder(gw, scope, lambda *_: True)
            self.assertEqual(decoder.feed(masked[:split]) + decoder.feed(masked[split:]) + decoder.flush(), original)

    async def test_real_presidio_and_piighost_engine_detection_and_refusals(self):
        person_recognizer = PatternRecognizer(
            supported_entity="PERSON",
            supported_language="en",
            patterns=[Pattern("full_name", r"\b(?:Alice Smith|Bob Chen)\b", 0.85)],
        )
        analyzer = build_presidio_analyzer(language="en", extra_recognizers=(person_recognizer,))
        detector = build_detector(analyzer=analyzer, presidio_labels={
            "EMAIL": "EMAIL_ADDRESS",
            "PHONE": "PHONE_NUMBER",
            "PERSON": "PERSON",
            "CREDIT_CARD": "CREDIT_CARD",
            "API_KEY": "API_KEY",
            "SECRET": "SECRET",
        })
        scope = Scope("owner", "default", "acct-1", "run-1", 1)
        vault = Vault(scope)
        gw = Gateway(vault, detector)

        original = "Contact Alice Smith at alice@example.com or +1-415-555-0199 or 13812345678."
        masked = await gw.mask_text(scope, original)
        self.assertNotIn("Alice Smith", masked)
        self.assertNotIn("alice@example.com", masked)
        self.assertNotIn("415-555-0199", masked)
        self.assertNotIn("13812345678", masked)
        self.assertEqual(gw.restore(scope, masked, lambda *_: True), original)

        # Credentials detected by real Presidio/piighost must fail closed.
        for bad in (
            "use sk-proj1234567890abcdef1234",
            "api_key=super_secret_token_999",
            "password: my_secret_value_123",
        ):
            with self.assertRaises(PrivacyRefusal):
                await gw.mask_text(scope, bad)

    async def test_safe_stream_decoder_fail_closed_cases(self):
        scope = Scope("p", "default", "a", "s", 1)
        gw = Gateway(Vault(scope), build_detector())
        masked = await gw.mask_text(scope, "Mail alice@example.test")

        # Every 1-char stream split restores cleanly
        dec = stream_decoder(gw, scope, lambda *_: True)
        out = "".join(dec.feed(ch) for ch in masked) + dec.flush()
        self.assertEqual(out, "Mail alice@example.test")

        # Malformed / forged token fails closed without leaking prefix
        forged_dec = stream_decoder(gw, scope, lambda *_: True)
        with self.assertRaises(PrivacyRefusal):
            forged_dec.feed("Hi <<MIMIPII_PERSON:")
            forged_dec.feed("fake>>")

        # Truncated token fails closed on flush
        trunc_dec = stream_decoder(gw, scope, lambda *_: True)
        self.assertEqual(trunc_dec.feed("Hi "), "Hi ")
        self.assertEqual(trunc_dec.feed("<<MIMIPII_EMAIL:0123"), "")
        with self.assertRaises(PrivacyRefusal):
            trunc_dec.flush()

        # Cancellation fails closed
        cancel_dec = stream_decoder(gw, scope, lambda *_: True)
        cancel_dec.cancel()
        with self.assertRaises(PrivacyRefusal):
            cancel_dec.feed("hello")
