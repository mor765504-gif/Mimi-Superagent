"""VNext18 Privacy Gateway redaction, authorized restoration, vault:// pass-through, and revocation tests."""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys
import unittest

REPO_ROOT = Path(__file__).resolve().parents[4]
CORE_DIR = REPO_ROOT / "core"
for p in (str(REPO_ROOT), str(CORE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from assisthub_core.tools.authority import HostAuthority, HostIdentity  # noqa: E402

from adapters.plugin_gateway.security import HostAuthorityAdapter, MimiVault  # noqa: E402
from deploy.hermes.privacy_gateway.adapters import DEFAULT_REGEX_PATTERNS  # noqa: E402
from deploy.hermes.privacy_gateway.gateway import Hit, PrivacyRefusal  # noqa: E402
from deploy.hermes.privacy_gateway.seam01 import MimiPrivacyHook  # noqa: E402


async def _offline_regex_detect(text: str) -> list[Hit]:
    hits: list[Hit] = []
    for label, pattern in DEFAULT_REGEX_PATTERNS.items():
        for match in re.finditer(pattern, text):
            hits.append(Hit(match.start(), match.end(), label))
    return hits


class TestV18PrivacyGateway(unittest.TestCase):
    def setUp(self):
        self.scope = {
            "principal": "user-v18",
            "profile": "work",
            "account": "acct-v18",
            "lineage": "sess-v18",
            "auth_generation": 1,
        }
        self.hook = MimiPrivacyHook(
            detect=_offline_regex_detect,
            known=(("PERSON", "Alice Lin"),),
        )

    def test_redaction_vault_handle_passthrough_and_authorized_tool_restoration(self):
        vault = MimiVault()
        secret_val = "live_pw_super_secret_8899"
        meta = vault.store_secret(
            secret_value=secret_val,
            principal="user-v18",
            profile="work",
            account="acct-v18",
            origin="https://mail.example.com",
            scope="credential.use",
            grant_id="grant-priv-1",
        )

        # Raw secrets in text MUST fail closed with PrivacyRefusal
        with self.assertRaises(PrivacyRefusal):
            self.hook.redact_request(
                {"messages": [{"role": "user", "content": "api_key=sk-supersecret1234567890"}]},
                scope=self.scope,
            )

        # Opaque vault:// handle + PII masks PII while keeping vault:// handle intact and zero raw secret
        payload = {
            "model": "gpt-6.2-sol",
            "messages": [
                {
                    "role": "user",
                    "content": f"Send Alice Lin (alice.lin@example.com, 13812345678) using handle {meta.handle}",
                }
            ],
        }
        redacted, ctx = self.hook.redact_request(payload, scope=self.scope)
        wire = json.dumps(redacted, ensure_ascii=False)
        self.assertNotIn("Alice Lin", wire)
        self.assertNotIn("alice.lin@example.com", wire)
        self.assertNotIn("13812345678", wire)
        self.assertNotIn(secret_val, wire)
        self.assertIn(meta.handle, wire)

        email_tok = next(tok for tok, lbl in ctx.placeholders.items() if lbl == "EMAIL")
        person_tok = next(tok for tok, lbl in ctx.placeholders.items() if lbl == "PERSON")

        # Streaming SSE restoration across partial token splits
        chunks = [
            {"choices": [{"delta": {"content": "Sending to " + person_tok[:12]}}]},
            {"choices": [{"delta": {"content": person_tok[12:] + " <" + email_tok[:10]}}]},
            {"choices": [{"delta": {"content": email_tok[10:] + ">"}, "finish_reason": "stop"}]},
        ]
        restored_text = "".join(
            self.hook.restore_response(ch, ctx, streaming=True)["choices"][0]["delta"]["content"]
            for ch in chunks
        )
        self.assertEqual(restored_text, "Sending to Alice Lin <alice.lin@example.com>")

        # Authorized tool argument restoration gated by MGRS continuous delegation
        core_auth = HostAuthority()
        identity = HostIdentity(
            principal="user-v18",
            profile="work",
            account="acct-v18",
            task_scope="task-mail",
            generation=1,
        )
        host_ref = core_auth.register(current=lambda: identity, permits=lambda *_: True)
        adapter = HostAuthorityAdapter(core_auth, admin_permits=lambda *_: True)
        mgrs_grant = adapter.register_continuous_delegation(
            host_ref,
            allowed_sites=("https://mail.example.com",),
            allowed_actions=("send_email",),
        )

        def _mgrs_auth_check(tool_name: str, _args: dict, _ctx) -> bool:
            dec = adapter.evaluate_continuous_delegation(
                host_ref,
                grant_id=mgrs_grant.grant_id,
                site="https://mail.example.com",
                account="acct-v18",
                action=tool_name,
                task_scope="task-mail",
            )
            return dec.proceed_without_confirmation

        restored_args = self.hook.restore_authorized_tool_args(
            "send_email",
            {"to": email_tok, "recipient": person_tok, "credential_handle": meta.handle},
            ctx,
            authority_check=_mgrs_auth_check,
        )
        self.assertEqual(restored_args["to"], "alice.lin@example.com")
        self.assertEqual(restored_args["recipient"], "Alice Lin")
        self.assertEqual(restored_args["credential_handle"], meta.handle)

        # Unauthorized tool action denied by MGRS fails closed with PermissionError
        with self.assertRaises(PermissionError):
            self.hook.restore_authorized_tool_args(
                "delete_mailbox",
                {"to": email_tok},
                ctx,
                authority_check=_mgrs_auth_check,
            )

    def test_immediate_revocation_stops_stream_restoration_and_tool_restore(self):
        _, ctx = self.hook.redact_request(
            {"messages": [{"role": "user", "content": "Mail alice.lin@example.com"}]},
            scope=self.scope,
        )
        email_tok = next(iter(ctx.placeholders.keys()))

        # Feed partial prefix, then revoke scope immediately
        part1 = self.hook.restore_response(
            {"choices": [{"delta": {"content": "To: " + email_tok[:8]}}]},
            ctx,
            streaming=True,
        )
        self.assertEqual(part1["choices"][0]["delta"]["content"], "To: ")

        self.hook.revoke(principal="user-v18", profile="work", account="acct-v18")

        with self.assertRaises(PrivacyRefusal):
            self.hook.restore_response(
                {"choices": [{"delta": {"content": email_tok[8:]}}]},
                ctx,
                streaming=True,
            )
        with self.assertRaises(PrivacyRefusal):
            self.hook.restore_authorized_tool_args(
                "send_email",
                {"to": email_tok},
                ctx,
                authority_check=lambda *_: True,
            )


if __name__ == "__main__":
    unittest.main()
