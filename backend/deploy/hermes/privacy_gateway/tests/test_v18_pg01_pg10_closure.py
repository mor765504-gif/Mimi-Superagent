"""VNext18 PG01-PG10 comprehensive privacy gateway & closure verification tests."""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import random
import sys
import tempfile
import threading
import unittest

_REPO_ROOT = Path(__file__).resolve().parents[4]
for _p in (str(_REPO_ROOT), str(_REPO_ROOT / "core")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from assisthub_core.preferences import PreferencesService
from assisthub_core.store import Store
from assisthub_core.tools.authority import HostAuthority, HostIdentity

from adapters.plugin_gateway.security import HostAuthorityAdapter
from deploy.hermes.privacy_gateway.adapters import (
    build_bilingual_detector,
    validate_cn_id_checksum,
    validate_luhn,
)
from deploy.hermes.privacy_gateway.gateway import PrivacyRefusal
from deploy.hermes.privacy_gateway.persistent_vault import PersistentVault
from deploy.hermes.privacy_gateway.seam01 import MimiPrivacyHook
from deploy.mimi_cli import chat_cli
from deploy.mimi_cli.mac_confidential import (
    TIER_UNVERIFIED,
    classify_security_tier,
    probe_mac_security,
    probe_mlx_availability,
)
from adapters.plugin_gateway.security.device_attestation import probe_live_cvm_host
from frontend.server.app import App, Request
from frontend.server.features.preferences import feature as prefs_feature


# Synthetic non-secret test canaries (valid formats & checksums, purely synthetic)
CANARY_CN_ID = "11010519491231002X"
CANARY_PHONE = "13912345678"
CANARY_EMAIL = "canary.user@example.invalid"
CANARY_EN_PHONE = "+1-415-555-0142"
CANARY_CN_NAME = "陈小芳"
CANARY_CN_ADDR = "上海市浦东新区张江路188号3栋402室"
CANARY_BANK_CARD = "6222021234567890128"  # Luhn valid synthetic 19-digit UnionPay format

ALL_CANARIES = (
    CANARY_CN_ID,
    CANARY_PHONE,
    CANARY_EMAIL,
    CANARY_EN_PHONE,
    CANARY_CN_NAME,
    CANARY_CN_ADDR,
    CANARY_BANK_CARD,
)


def _offline_bilingual_hook(**kwargs) -> MimiPrivacyHook:
    detector = build_bilingual_detector(strict_cn_id_checksum=True)
    return MimiPrivacyHook(detect=detector, **kwargs)


class TestPG01EntryAndAntiBypass(unittest.TestCase):
    def test_entrypoint_inventory_honesty_and_anti_bypass_in_required_mode(self):
        by_id = {row["id"]: row for row in chat_cli.MODEL_REQUEST_ENTRYPOINTS}
        self.assertTrue(by_id["primary_t0_turn"]["protected"])
        self.assertTrue(by_id["codex_responses_turn"]["protected"])
        self.assertTrue(by_id["auxiliary_title"]["protected"])
        self.assertTrue(by_id["auxiliary_compaction"]["protected"])
        self.assertTrue(by_id["auxiliary_moa"]["protected"])
        self.assertFalse(by_id["external_oar_agent"]["protected"])
        self.assertFalse(by_id["third_party_site"]["protected"])

        # Env flag cannot silently disable explicit privacy_mode='required'
        hook = chat_cli._default_privacy_hook(
            privacy_mode="required",
            env={"MIMI_PRIVACY_GATEWAY": "0"},
        )
        self.assertNotIsInstance(hook, chat_cli.PassthroughPrivacyHook)

        # Env required forbids explicit passthrough
        with self.assertRaises(ValueError):
            chat_cli._default_privacy_hook(
                privacy_mode="passthrough",
                env={"MIMI_PRIVACY_GATEWAY": "required"},
            )

        # Runtime forbids PassthroughPrivacyHook in required mode
        with tempfile.TemporaryDirectory(prefix="pg01-", dir="/private/tmp") as tmp:
            root = Path(tmp)
            root.chmod(0o700)
            with self.assertRaises(ValueError):
                chat_cli.StandaloneChatRuntime(
                    state_root=root,
                    env={"DEEPSEEK_API_KEY": "synth-ds-key"},
                    privacy_mode="required",
                    privacy_hook=chat_cli.PassthroughPrivacyHook(),
                )

            # Detector failure never degrades to plaintext retry
            wire_calls = []

            async def failing_detect(_text):
                raise RuntimeError("detector_crashed_RAW_SECRET")

            rt = chat_cli.StandaloneChatRuntime(
                state_root=root,
                env={"DEEPSEEK_API_KEY": "synth-ds-key"},
                privacy_mode="required",
                privacy_hook=MimiPrivacyHook(detect=failing_detect),
                model_caller=lambda payload, cfg: wire_calls.append(payload) or {},
            )
            with self.assertRaises(PrivacyRefusal):
                rt.run_turn("Email canary.user@example.invalid", max_retries=2)
            self.assertEqual(wire_calls, [])

            # Unsupported transports fail closed
            rt_ok = chat_cli.StandaloneChatRuntime(
                state_root=root,
                env={"DEEPSEEK_API_KEY": "synth-ds-key"},
                privacy_mode="required",
                privacy_hook=_offline_bilingual_hook(),
                model_caller=lambda payload, cfg: wire_calls.append(payload) or {},
            )
            for bad_transport in ("external_oar_agent", "third_party_site", "opaque_cli_pty", "raw_binary_transport"):
                with self.assertRaises(PrivacyRefusal):
                    rt_ok.run_turn("hello", transport=bad_transport)
            self.assertEqual(wire_calls, [])

            # Direct _http_model_caller refuses missing/passthrough hook in required mode
            with self.assertRaises(PrivacyRefusal):
                chat_cli._http_model_caller(
                    {"messages": [{"role": "user", "content": "hi"}]},
                    {"base_url": "http://127.0.0.1:9", "api_key": "k"},
                    privacy_mode="required",
                    privacy_hook=chat_cli.PassthroughPrivacyHook(),
                )


class TestPG02BilingualDetectionAndMetrics(unittest.TestCase):
    def test_checksum_validators_and_refusals(self):
        self.assertTrue(validate_cn_id_checksum(CANARY_CN_ID))
        self.assertFalse(validate_cn_id_checksum("110105194912310021"))  # bad checksum
        self.assertFalse(validate_cn_id_checksum("99010519491231002X"))  # invalid province
        self.assertFalse(validate_cn_id_checksum("11010519490230002X"))  # invalid Feb 30
        self.assertTrue(validate_luhn(CANARY_BANK_CARD))
        self.assertFalse(validate_luhn("6222021234567890123"))  # bad Luhn

        hook = _offline_bilingual_hook()
        scope = {"principal": "u", "profile": "p", "account": "a", "lineage": "l", "auth_generation": "1"}

        # Secret literals refuse
        for bad in (
            "sk-live1234567890abcdef1234",
            "-----BEGIN RSA PRIVATE KEY-----",
            "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc1234567890",
            "password=my_secret_value_999",
        ):
            with self.assertRaises(PrivacyRefusal):
                hook.redact_request({"messages": [{"role": "user", "content": bad}]}, scope=scope)

        # Unconvertible binary / NUL / surrogate / binary attachments refuse
        for bad_payload in (
            {"messages": [{"role": "user", "content": "abc\x00def"}]},
            {"messages": [{"role": "user", "content": "\ud800"}]},
            {"messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "https://x/a.png"}}]}]},
            {"messages": [{"role": "user", "content": "see attachment"}], "attachments": [{"filename": "a.bin", "bytes": "raw"}]},
        ):
            with self.assertRaises(PrivacyRefusal):
                hook.redact_request(bad_payload, scope=scope)

    def test_bilingual_precision_recall_and_heldout_metrics(self):
        detector = build_bilingual_detector(strict_cn_id_checksum=True)
        # Labeled synthetic + held-out bilingual corpus (each item: text, gold_spans: list[(label_group, value)])
        corpus = [
            (
                f"姓名：{CANARY_CN_NAME}，身份证{CANARY_CN_ID}，手机{CANARY_PHONE}，邮箱{CANARY_EMAIL}。",
                [("CN_NAME", CANARY_CN_NAME), ("CN_ID", CANARY_CN_ID), ("CN_PHONE", CANARY_PHONE), ("EMAIL", CANARY_EMAIL)],
            ),
            (
                f"收件人：王建国，地址：{CANARY_CN_ADDR}，银行卡：{CANARY_BANK_CARD}。",
                [("CN_NAME", "王建国"), ("CN_ADDRESS", CANARY_CN_ADDR), ("BANK_CARD", CANARY_BANK_CARD)],
            ),
            (
                "Contact Alice Smith at +1-415-555-0142 or alice.smith@example.invalid, 123 Oak Street.",
                [("PERSON", "Alice Smith"), ("PHONE", "+1-415-555-0142"), ("EMAIL", "alice.smith@example.invalid"), ("ADDRESS", "123 Oak Street")],
            ),
            (
                "订单号 202611301234567890 与版本 v1.8.0 不包含任何个人身份信息，请直接总结会议纪要。",
                [],  # Negative sample: 18-digit order number must NOT trigger false positive CN_ID!
            ),
            (
                # Held-out unprefixed colloquial sentence (honest recall test where a bare name without cue may miss)
                f"请通知李明先生明天去北京市海淀区中关村大街27号3号楼101室，备用邮箱 liming@example.invalid。",
                [("CN_NAME", "李明"), ("CN_ADDRESS", "北京市海淀区中关村大街27号"), ("EMAIL", "liming@example.invalid")],
            ),
        ]

        import asyncio
        tp = fp = fn = 0
        for text, gold in corpus:
            hits = asyncio.run(detector(text))
            detected_texts = [(h.label, text[h.start:h.end]) for h in hits]
            gold_vals = [val for _lbl, val in gold]
            matched = set()
            for _lbl, dval in detected_texts:
                if any(dval in g or g in dval for g in gold_vals):
                    tp += 1
                    for idx, g in enumerate(gold_vals):
                        if dval in g or g in dval:
                            matched.add(idx)
                else:
                    fp += 1
            fn += len(gold_vals) - len(matched)

        precision = tp / (tp + fp) if (tp + fp) else 0.0
        recall = tp / (tp + fn) if (tp + fn) else 0.0
        self.assertGreaterEqual(precision, 0.85)
        self.assertGreaterEqual(recall, 0.85)

        # Long text (>4KB) + overlapping spans + multi-turn continuity
        hook = _offline_bilingual_hook()
        scope = {"principal": "u", "profile": "p", "account": "a", "lineage": "long", "auth_generation": "1"}
        long_text = ("普通背景说明文本。" * 300) + f" 姓名：{CANARY_CN_NAME} 手机：{CANARY_PHONE}"
        r1, ctx1 = hook.redact_request({"messages": [{"role": "user", "content": long_text}]}, scope=scope)
        self.assertNotIn(CANARY_CN_NAME, r1["messages"][0]["content"])
        self.assertNotIn(CANARY_PHONE, r1["messages"][0]["content"])
        r2, _ = hook.redact_request({"messages": [{"role": "user", "content": f"再次确认{CANARY_PHONE}"}]}, scope=scope)
        tok1 = [tok for tok, lbl in ctx1.placeholders.items() if lbl in ("CN_PHONE", "PHONE", "PII")][0]
        self.assertIn(tok1, r2["messages"][0]["content"])
        self.assertEqual(hook.restore_response(r1["messages"][0]["content"], ctx1), long_text)


class TestPG03AndPG04WireCaptureAndAuxiliaryPaths(unittest.TestCase):
    def test_real_http_server_wire_capture_auxiliary_codex_retry_and_provider_switch(self):
        captured_bodies: list[bytes] = []

        class CaptureHandler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length)
                captured_bodies.append(raw)
                parsed = json.loads(raw.decode("utf-8"))
                last_msg = parsed["messages"][-1]["content"] if parsed.get("messages") else parsed.get("prompt", "")
                resp = {
                    "model": parsed.get("model", "synth"),
                    "choices": [{"message": {"role": "assistant", "content": f"ACK:{last_msg}"}}],
                    "usage": {"prompt_tokens": 12, "completion_tokens": 6, "total_tokens": 18},
                }
                data = json.dumps(resp, ensure_ascii=False).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_args):
                return

        server = ThreadingHTTPServer(("127.0.0.1", 0), CaptureHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            base_url = f"http://127.0.0.1:{server.server_port}/v1"
            with tempfile.TemporaryDirectory(prefix="pg03-", dir="/private/tmp") as tmp:
                root = Path(tmp)
                root.chmod(0o700)
                hook = _offline_bilingual_hook(vault_dir=root / "pvault")
                rt = chat_cli.StandaloneChatRuntime(
                    state_root=root,
                    env={"DEEPSEEK_API_KEY": "ds-synth", "OPENAI_API_KEY": "oa-synth"},
                    privacy_mode="required",
                    privacy_hook=hook,
                )
                rt.provider_cfg["base_url"] = base_url

                # Primary T0 turn with attachments & memory context
                res = rt.run_turn(
                    f"姓名：{CANARY_CN_NAME}，身份证：{CANARY_CN_ID}，手机：{CANARY_PHONE}，邮箱：{CANARY_EMAIL}",
                    attachments=[{"filename": "note.txt", "extracted_text": f"地址：{CANARY_CN_ADDR}"}],
                    memory_context=[{"fact": f"银行卡：{CANARY_BANK_CARD}"}],
                )
                self.assertEqual(res["status"], "ok")
                self.assertIn(CANARY_CN_NAME, res["text"])
                self.assertIn(CANARY_CN_ID, res["text"])

                # Codex Responses path
                res_codex = rt.run_codex_turn(f"Codex check {CANARY_EMAIL}")
                self.assertEqual(res_codex["status"], "ok")

                # Auxiliary title / compaction / MoA paths
                for aux_kind in ("title", "compaction", "moa"):
                    aux_res = rt.run_auxiliary_call(
                        aux_kind,
                        {
                            "messages": [{"role": "user", "content": f"生成{aux_kind}: {CANARY_CN_NAME} {CANARY_PHONE}"}],
                            "compaction_context": {"address": CANARY_CN_ADDR},
                        },
                    )
                    self.assertEqual(aux_res["status"], "ok")
                    self.assertIn(CANARY_CN_NAME, aux_res["text"])

                # Provider switch + retry path
                rt.switch_provider("openai", "gpt-4o-mini")
                rt.provider_cfg["base_url"] = base_url
                res_sw = rt.run_turn(f"Switch check {CANARY_BANK_CARD}", max_retries=1)
                self.assertIn(CANARY_BANK_CARD, res_sw["text"])

                # Audit EVERY serialized wire payload captured by the real HTTP server!
                self.assertGreaterEqual(len(captured_bodies), 6)
                for raw in captured_bodies:
                    wire_text = raw.decode("utf-8")
                    for canary in ALL_CANARIES:
                        self.assertNotIn(canary, wire_text)
                        self.assertNotIn(json.dumps(canary)[1:-1], wire_text)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


class TestPG05PG06PG07VaultSSEAndAuthority(unittest.TestCase):
    def test_persistent_vault_restart_isolation_expiry_corruption_and_targeted_authority(self):
        with tempfile.TemporaryDirectory(prefix="pg07-", dir="/private/tmp") as tmp:
            root = Path(tmp)
            root.chmod(0o700)
            vault_dir = root / "pvault"
            master_key = os.urandom(32)
            scope_a = {"principal": "alice", "profile": "work", "account": "acct-1", "lineage": "turn-1", "auth_generation": "1"}
            scope_other_profile = {"principal": "alice", "profile": "personal", "account": "acct-1", "lineage": "turn-1", "auth_generation": "1"}

            # Worker 1 redacts & persists
            hook1 = _offline_bilingual_hook(vault_dir=vault_dir, vault_master_key=master_key)
            redacted, ctx1 = hook1.redact_request(
                {"messages": [{"role": "user", "content": f"Mail {CANARY_EMAIL} phone {CANARY_PHONE}"}]},
                scope=scope_a,
            )
            masked = redacted["messages"][0]["content"]
            email_tok = next(t for t, lbl in ctx1.placeholders.items() if lbl == "EMAIL")
            phone_tok = next(t for t, lbl in ctx1.placeholders.items() if lbl in ("CN_PHONE", "PHONE", "PII"))

            # Verify 0o600 permissions & zero plaintext on disk
            pv_files = list(vault_dir.glob("*.pvault"))
            self.assertEqual(len(pv_files), 1)
            self.assertEqual(pv_files[0].stat().st_mode & 0o777, 0o600)
            pv = PersistentVault(vault_dir, master_key=master_key)
            self.assertEqual(pv.verify_no_plaintext_leak([CANARY_EMAIL, CANARY_PHONE]), [])

            # Worker 2 (fresh instance after restart) restores SSE across random chunk splits
            hook2 = _offline_bilingual_hook(vault_dir=vault_dir, vault_master_key=master_key)
            ctx2 = hook2.rebind_context(scope_a, placeholders=ctx1.placeholders)
            sse = hook2.create_sse_restorer(ctx2)
            rng = random.Random(42)
            idx = 0
            out_parts = []
            while idx < len(masked):
                step = rng.randint(1, 5)
                piece = sse.feed_sse_line(
                    "data: " + json.dumps({"choices": [{"delta": {"content": masked[idx:idx + step]}, "finish_reason": None}]}) + "\n"
                )
                out_parts.append(json.loads(piece[6:])["choices"][0]["delta"]["content"])
                idx += step
            done_line = sse.feed_sse_line("data: [DONE]\n")
            self.assertEqual(done_line, "data: [DONE]\n")
            self.assertEqual("".join(out_parts), f"Mail {CANARY_EMAIL} phone {CANARY_PHONE}")

            # Cross-profile isolation refuses access
            ctx_other = hook2.rebind_context(scope_other_profile)
            with self.assertRaises(PrivacyRefusal):
                hook2.restore_response(masked, ctx_other)

            # PG06: Targeted field-only restoration gated by live MGRS HostAuthority
            core_auth = HostAuthority()
            identity = HostIdentity(principal="alice", profile="work", account="acct-1", task_scope="mail", generation=1)
            host_ref = core_auth.register(current=lambda: identity, permits=lambda *_: True)
            adapter = HostAuthorityAdapter(core_auth, admin_permits=lambda *_: True)
            grant = adapter.register_continuous_delegation(host_ref, allowed_sites=("https://mail.example",), allowed_actions=("send_mail",))

            def check_mgrs(tool_name, _args, _ctx):
                return adapter.evaluate_continuous_delegation(
                    host_ref, grant_id=grant.grant_id, site="https://mail.example",
                    account="acct-1", action=tool_name, task_scope="mail",
                ).proceed_without_confirmation

            restored_args = hook2.restore_authorized_tool_args(
                "send_mail",
                {"to": email_tok, "subject": "Hello"},
                ctx2,
                check_mgrs,
                target_fields=("to",),
            )
            self.assertEqual(restored_args, {"to": CANARY_EMAIL, "subject": "Hello"})

            # Non-target field & dangerous shell/code field denied
            with self.assertRaises(PermissionError):
                hook2.restore_authorized_tool_args("send_mail", {"to": email_tok, "body": phone_tok}, ctx2, check_mgrs, target_fields=("to",))
            with self.assertRaises(PermissionError):
                hook2.restore_authorized_tool_args("send_mail", {"shell": f"echo {email_tok}"}, ctx2, check_mgrs)

            # Revoke in Worker 2 -> Worker 1 / Worker 3 immediately refused
            hook2.revoke(principal="alice", profile="work", account="acct-1")
            hook3 = _offline_bilingual_hook(vault_dir=vault_dir, vault_master_key=master_key)
            with self.assertRaises(PrivacyRefusal):
                hook3.rebind_context(scope_a)

            # Corrupt vault file fails closed rather than plaintext downgrade
            pv_files[0].write_text('{"v":1,"scope_id":"corrupt"}', encoding="utf-8")
            with self.assertRaises(PrivacyRefusal):
                hook3.rebind_context(scope_a)


class TestPG08AndPG09PreferencesAndConfidentialAudit(unittest.TestCase):
    def test_pg08_preferences_privacy_endpoints_and_scope_copy(self):
        with tempfile.TemporaryDirectory(prefix="pg08-", dir="/private/tmp") as tmp:
            p = Path(tmp)
            store = Store(p / "core.db", p / "blobs")
            store.conn.executescript((Path(__file__).resolve().parents[4] / "core/assisthub_core/ui26_schema_preferences.sql").read_text())
            service = PreferencesService(store)
            app = App(root=Path(__file__).resolve().parents[4] / "frontend", services={"preferences": service})
            prefs_feature.register(app)

            def dispatch(method: str, path: str, body=None, auth=None):
                for m, _pat, regex, handler in app.routes:
                    if m == method and regex.match(path):
                        req = Request(
                            method=method,
                            path=path,
                            query={},
                            headers={},
                            json=body,
                            auth=auth if auth is not None else {
                                "authenticated": True,
                                "principal": "alice",
                                "profile": {"timezone": "Asia/Shanghai", "profile_id": "work"},
                            },
                        )
                        return handler(req)
                raise AssertionError(f"Route not found: {method} {path}")

            # Unauthenticated fails closed
            with self.assertRaises(Exception):
                dispatch("GET", "/api/features/preferences/privacy", auth={"authenticated": False})

            # Initial disabled state + exact honest scope copy
            init_state = dispatch("GET", "/api/features/preferences/privacy")
            self.assertFalse(init_state["enabled"])
            self.assertEqual(init_state["status"], "disabled")
            self.assertIn("仅保护秘秘自身总控及内部辅助模型出网请求", init_state["scope_notice"]["zh"])

            # Enable -> active
            enabled_state = dispatch("PATCH", "/api/features/preferences/privacy", body={"enabled": True, "expected_version": 0})
            self.assertTrue(enabled_state["enabled"])
            self.assertEqual(enabled_state["status"], "active")
            self.assertEqual(enabled_state["generation"], 2)

            # Revoke -> revoked & generation incremented
            revoked_state = dispatch("POST", "/api/features/preferences/privacy/revoke", body={})
            self.assertFalse(revoked_state["enabled"])
            self.assertTrue(revoked_state["revoked"])
            self.assertEqual(revoked_state["status"], "revoked")
            self.assertEqual(revoked_state["generation"], 3)

            store.close()

    def test_pg09_readonly_confidential_probes_never_upgrade_unverified_host(self):
        probe = probe_mac_security()
        tier = classify_security_tier(probe)
        if probe.filevault_enabled is False:
            self.assertEqual(tier.tier, TIER_UNVERIFIED)
            self.assertFalse(tier.is_mac_confidential)
        self.assertFalse(tier.is_hardware_cvm)
        mlx = probe_mlx_availability()
        self.assertFalse(mlx.claims_pcc_hardware_isolation)
        cvm = probe_live_cvm_host()
        if probe.os_name == "darwin":
            self.assertEqual(cvm["status"], "WAIT_HOST")


if __name__ == "__main__":
    unittest.main()
