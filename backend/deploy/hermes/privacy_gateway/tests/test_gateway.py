import json
import re
import unittest
from deploy.hermes.privacy_gateway.gateway import Gateway, Hit, PrivacyRefusal, Scope, Vault


async def detect(text):
    return [Hit(m.start(), m.end(), "EMAIL") for m in re.finditer(r"[a-z]+@example\.test", text)]


class TestGateway(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.scope = Scope("p", "default", "a", "lineage", 1)
        self.vault = Vault(self.scope)
        self.gw = Gateway(self.vault, detect, (("PERSON", "甲某"), ("PASSWORD", "synth-secret")))

    async def test_stable_and_copy(self):
        msg = [{"role": "user", "content": "甲某 alice@example.test"}, {"role": "tool", "tool_call_id": "t1", "content": "甲某"}]
        result = await self.gw.prepare_messages(self.scope, msg)
        self.assertEqual(result[0]["content"].split()[0], result[1]["content"])
        self.assertNotIn("alice@example.test", json.dumps(result))
        self.assertEqual(msg[1]["content"], "甲某")
        self.assertEqual(self.gw.restore(self.scope, result[0]["content"], lambda *_: True), msg[0]["content"])

    async def test_tool_json(self):
        msg = [{"role": "assistant", "content": None, "tool_calls": [{"id": "call_1", "type": "function", "function": {"name": "send", "arguments": '{"to":"alice@example.test","amount":12}'}}]}]
        result = await self.gw.prepare_messages(self.scope, msg)
        args = json.loads(result[0]["tool_calls"][0]["function"]["arguments"])
        self.assertEqual(args["amount"], 12)
        with self.assertRaises(PrivacyRefusal):
            self.gw.restore(self.scope, args["to"], lambda *_: False)
        self.assertEqual(self.gw.restore(self.scope, args["to"], lambda _, label: label == "EMAIL"), "alice@example.test")

    async def test_scope_and_revoke(self):
        token = await self.gw.mask_text(self.scope, "甲某")
        other = Scope("p", "work", "a", "lineage", 1)
        with self.assertRaises(PrivacyRefusal):
            self.gw.restore(other, token, lambda *_: True)
        with self.assertRaises(PrivacyRefusal):
            Gateway(Vault(self.scope), detect).restore(self.scope, token, lambda *_: True)
        self.vault.close()
        with self.assertRaises(PrivacyRefusal):
            self.gw.restore(self.scope, token, lambda *_: True)

    async def test_refusals(self):
        for text in ("synth-secret", "<<MIMIPII_PERSON:fake>>"):
            with self.assertRaises(PrivacyRefusal):
                await self.gw.mask_text(self.scope, text)
        with self.assertRaises(PrivacyRefusal):
            self.gw.restore(self.scope, "<<MIMIPII_PERSON:" + "0" * 32 + ">>", lambda *_: True)
        with self.assertRaises(PrivacyRefusal):
            await self.gw.prepare_messages(self.scope, [{"role": "user", "content": [{"type": "image_url"}]}])
        with self.assertRaises(PrivacyRefusal):
            await self.gw.mask_json(self.scope, {"甲某": 1})

    async def test_detector_failure_and_overlap(self):
        async def broken(_):
            raise RuntimeError("private payload")
        with self.assertRaisesRegex(PrivacyRefusal, "detector failed"):
            await Gateway(self.vault, broken).mask_text(self.scope, "synthetic")
        async def overlap(_):
            return [Hit(0, 3, "PERSON"), Hit(2, 5, "ADDRESS")]
        value = await Gateway(self.vault, overlap).mask_text(self.scope, "abcde")
        self.assertEqual(self.gw.restore(self.scope, value, lambda *_: True), "abcde")
