"""Comprehensive SEAM-01 privacy gateway tests (real Presidio+piighost & offline fail-closed)."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from presidio_analyzer import Pattern, PatternRecognizer

from deploy.hermes.privacy_gateway import (
    GATEWAY_COVERAGE,
    GatewayRedactionContext,
    Hit,
    MimiPrivacyHook,
    PrivacyRefusal,
    build_detector,
    build_presidio_analyzer,
    build_seam01_hook,
)
from deploy.mimi_cli import chat_cli


def _real_engine_hook(*, known=(("PERSON", "甲某"),), **kwargs) -> MimiPrivacyHook:
    person_rec = PatternRecognizer(
        supported_entity="PERSON",
        supported_language="en",
        patterns=[Pattern("en_person", r"\b(?:Alice Smith|Bob Chen)\b", 0.85)],
    )
    analyzer = build_presidio_analyzer(language="en", extra_recognizers=(person_rec,))
    detector = build_detector(
        analyzer=analyzer,
        presidio_labels={
            "EMAIL": "EMAIL_ADDRESS",
            "PHONE": "PHONE_NUMBER",
            "PERSON": "PERSON",
            "CREDIT_CARD": "CREDIT_CARD",
            "IBAN_CODE": "IBAN_CODE",
            "US_BANK_NUMBER": "US_BANK_NUMBER",
            "US_SSN": "US_SSN",
            "IP_ADDRESS": "IP_ADDRESS",
            "API_KEY": "API_KEY",
            "SECRET": "SECRET",
        },
    )
    return MimiPrivacyHook(detect=detector, known=known, **kwargs)


class TestSeam01RealEngineIntegration(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="mimi-w05-", dir="/private/tmp")
        self.root = Path(self._tmp.name)
        self.root.chmod(0o700)

    def tearDown(self):
        self._tmp.cleanup()

    def test_gateway_coverage_metadata(self):
        hook = _real_engine_hook()
        cov = hook.gateway_coverage
        self.assertEqual(cov, GATEWAY_COVERAGE)
        self.assertEqual(cov["scope"], "mimi_harness_boundaries")
        self.assertIn("primary_llm_requests", cov["covered_paths"])
        self.assertIn("auxiliary_llm_requests", cov["covered_paths"])
        self.assertIn("sse_streaming_restore", cov["covered_paths"])
        self.assertIn("external_oar_internal_reasoning", cov["excluded_paths"])
        self.assertFalse(cov["claims"]["oar_internal_reasoning"])
        self.assertFalse(cov["claims"]["global_proxy"])
        self.assertFalse(cov["claims"]["full_device_protection"])
        self.assertTrue(cov["fail_closed"])

    def test_standalone_chat_runtime_primary_tool_switch_and_retry_wire_capture(self):
        hook = _real_engine_hook()
        captured_wire = []
        executed_tools = []
        events = []
        attempt_counter = {"n": 0}

        def model_caller(payload, provider_cfg):
            attempt_counter["n"] += 1
            wire_json = json.dumps(payload, ensure_ascii=False)
            captured_wire.append((provider_cfg["provider"], provider_cfg["model"], wire_json))
            # Zero raw sensitive values may ever reach the outbound wire!
            for forbidden in (
                "Alice Smith",
                "alice@example.com",
                "+1-415-555-0199",
                "13812345678",
                "甲某",
                "11010119900307123X",
            ):
                self.assertNotIn(forbidden, wire_json)

            if attempt_counter["n"] == 1:
                # Model asks to call authorized MCP/email tool with masked placeholder arguments.
                msgs_text = payload["messages"][0]["content"]
                tokens = [w.strip(".,!") for w in msgs_text.split() if w.startswith("<<MIMIPII_")]
                email_tok = next(t for t in tokens if "EMAIL:" in t)
                person_tok = next(t for t in tokens if "PERSON:" in t)
                return {
                    "model": provider_cfg["model"],
                    "choices": [{
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [{
                                "id": "call_mcp_1",
                                "type": "function",
                                "function": {
                                    "name": "mcp__mail__send",
                                    "arguments": json.dumps({"to": email_tok, "recipient_name": person_tok}),
                                },
                            }],
                        }
                    }],
                    "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30},
                }
            if attempt_counter["n"] == 2:
                # Tool result injected back into messages; ensure placeholders from tool output are also masked.
                return {
                    "model": provider_cfg["model"],
                    "choices": [{
                        "message": {
                            "role": "assistant",
                            "content": f"Sent to {payload['messages'][-1]['content']}",
                        }
                    }],
                    "usage": {"prompt_tokens": 30, "completion_tokens": 12, "total_tokens": 42},
                }
            # Turn 2 after provider switch
            return {
                "model": provider_cfg["model"],
                "choices": [{
                    "message": {
                        "role": "assistant",
                        "content": payload["messages"][-1]["content"].replace("Follow up with ", "Followed up with "),
                    }
                }],
            }

        def tool_executor(name, args):
            executed_tools.append((name, args))
            # Return raw PII from MCP/search tool result to prove outbound next-round redaction!
            return {"delivered_to": args["to"], "backup_phone": "13812345678"}

        rt = chat_cli.StandaloneChatRuntime(
            state_root=self.root,
            env={"DEEPSEEK_API_KEY": "ds-live-placeholder", "OPENAI_API_KEY": "oa-live-placeholder"},
            privacy_hook=hook,
            event_emitter=events.append,
            model_caller=model_caller,
            tool_executor=tool_executor,
            authority_check=lambda name, args, ctx: name == "mcp__mail__send",
        )

        # Turn 1 on DeepSeek
        res1 = rt.run_turn("Email Alice Smith at alice@example.com or +1-415-555-0199 regarding 甲某 id 11010119900307123X")
        self.assertEqual(res1["status"], "ok")
        self.assertIn("alice@example.com", res1["text"])
        self.assertIn("13812345678", res1["text"])
        self.assertEqual(executed_tools, [("mcp__mail__send", {"to": "alice@example.com", "recipient_name": "Alice Smith"})])

        # Session assistant messages stay redacted (no decrypted secret re-enters outbound requests).
        assistant_msgs = [m for m in rt.session["messages"] if m.get("role") == "assistant"]
        self.assertGreaterEqual(len(assistant_msgs), 2)
        self.assertNotIn("alice@example.com", json.dumps(assistant_msgs, ensure_ascii=False))
        self.assertNotIn("13812345678", json.dumps(assistant_msgs, ensure_ascii=False))

        # Provider switch -> OpenAI, Turn 2 with existing redacted history + new sensitive input
        rt.switch_provider("openai", "gpt-4o")
        res2 = rt.run_turn("Follow up with Bob Chen at +1-415-555-0199")
        self.assertEqual(res2["status"], "ok")
        self.assertIn("Bob Chen", res2["text"])
        self.assertIn("+1-415-555-0199", res2["text"])
        self.assertEqual(captured_wire[-1][0], "openai")
        self.assertEqual(captured_wire[-1][1], "gpt-4o")
        self.assertNotIn("Bob Chen", captured_wire[-1][2])
        self.assertNotIn("+1-415-555-0199", captured_wire[-1][2])

        # Retry check: re-redacting the same outbound payload preserves placeholders without error or leak
        scope = {
            "principal": "owner",
            "profile": "default",
            "account": rt.session["session_id"],
            "lineage": "retry-1",
            "auth_generation": str(rt.session["state_revision"]),
        }
        p1, ctx1 = hook.redact_request({"model": "gpt-4o", "messages": rt.session["messages"]}, scope=scope)
        p2, ctx2 = hook.redact_request(p1, scope=scope)
        self.assertEqual(p1, p2)
        self.assertIsInstance(ctx1, chat_cli.RedactionContext)
        self.assertIsInstance(ctx2, GatewayRedactionContext)
        self.assertEqual(ctx1.gateway_coverage["scope"], "mimi_harness_boundaries")

    def test_secrets_and_api_keys_fail_closed_before_wire(self):
        hook = _real_engine_hook()
        wire_calls = []

        def model_caller(payload, cfg):
            wire_calls.append(payload)
            return {"model": cfg["model"], "choices": [{"message": {"role": "assistant", "content": "ok"}}]}

        rt = chat_cli.StandaloneChatRuntime(
            state_root=self.root,
            env={"DEEPSEEK_API_KEY": "ds-key"},
            privacy_hook=hook,
            model_caller=model_caller,
        )

        for secret_prompt in (
            "Here is my OpenAI key sk-test1234567890abcdef1234",
            "Use api_key=my_super_secret_token_value",
            "My password: correcthorsebatterystaple",
        ):
            with self.assertRaises(PrivacyRefusal):
                rt.run_turn(secret_prompt)

        # Zero outbound calls ever happened!
        self.assertEqual(wire_calls, [])

    def test_auxiliary_summarization_expression_search_memory_and_mcp(self):
        hook = _real_engine_hook()
        scope = {
            "principal": "owner",
            "profile": "default",
            "account": "aux-acct",
            "lineage": "aux-lineage",
            "auth_generation": "1",
        }

        aux_payloads = [
            # Summarization turn
            {
                "subsystem": "summarization",
                "model": "deepseek-flash",
                "messages": [{"role": "user", "content": "Summarize chat with Alice Smith (alice@example.com)"}],
                "text": "Call 13812345678",
            },
            # Expression planner / selector turn
            {
                "subsystem": "expression",
                "task": "persona_planner",
                "instructions": "Select expression for user Bob Chen",
                "user_input": "Send to alice@example.com",
                "candidates": ["Reply to +1-415-555-0199"],
            },
            # Search & memory & MCP context injection
            {
                "subsystem": "search",
                "query": "Find notes on 甲某",
                "memory": [{"fact": "Alice Smith prefers alice@example.com"}],
                "results": [{"snippet": "Phone 13812345678"}],
                "mcp_results": [{"tool": "contacts", "email": "alice@example.com"}],
            },
        ]

        for payload in aux_payloads:
            redacted, ctx = hook.redact_request(payload, scope=scope)
            wire = json.dumps(redacted, ensure_ascii=False)
            for raw in ("Alice Smith", "Bob Chen", "alice@example.com", "13812345678", "+1-415-555-0199", "甲某"):
                self.assertNotIn(raw, wire)
            # Verify local restoration works on auxiliary text responses
            if "text" in redacted:
                self.assertEqual(hook.restore_response(redacted["text"], ctx), payload["text"])

    def test_authority_denial_and_never_auto_authorize_tools(self):
        hook = _real_engine_hook()
        executed = []

        def model_caller(payload, cfg):
            tok = next(w for w in payload["messages"][0]["content"].split() if w.startswith("<<MIMIPII_"))
            return {
                "model": cfg["model"],
                "choices": [{
                    "message": {
                        "role": "assistant",
                        "content": f"Attempted with {tok}",
                        "tool_calls": [{
                            "id": "call_denied",
                            "type": "function",
                            "function": {
                                "name": "mcp__admin__delete_user",
                                "arguments": json.dumps({"email": tok}),
                            },
                        }],
                    }
                }],
            }

        rt = chat_cli.StandaloneChatRuntime(
            state_root=self.root,
            env={"DEEPSEEK_API_KEY": "ds-key"},
            privacy_hook=hook,
            model_caller=model_caller,
            tool_executor=lambda name, args: executed.append((name, args)),
            authority_check=lambda name, args, ctx: False,
        )

        with self.assertRaises(PermissionError):
            rt.run_turn("Delete alice@example.com")
        self.assertEqual(executed, [])

        # Direct hook checks: None authority_check with placeholders also fails closed
        scope = {"principal": "owner", "profile": "default", "account": "a1", "lineage": "l1", "auth_generation": "1"}
        redacted, ctx = hook.redact_request({"messages": [{"role": "user", "content": "alice@example.com"}]}, scope=scope)
        tok = redacted["messages"][0]["content"]
        with self.assertRaises(PermissionError):
            hook.restore_authorized_tool_args("mcp__mail__send", {"to": tok}, ctx, None)

        # restore_response NEVER restores tool_calls inside a message dict
        msg_with_tools = {
            "choices": [{
                "message": {
                    "role": "assistant",
                    "content": f"Sending to {tok}",
                    "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "send", "arguments": json.dumps({"to": tok})}}],
                }
            }]
        }
        restored_msg = hook.restore_response(msg_with_tools, ctx)
        self.assertEqual(restored_msg["choices"][0]["message"]["content"], "Sending to alice@example.com")
        self.assertIn(tok, restored_msg["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"])

    def test_cross_chunk_sse_streaming_restore_and_fail_closed(self):
        hook = _real_engine_hook()
        scope = {"principal": "owner", "profile": "default", "account": "sse-1", "lineage": "l1", "auth_generation": "1"}
        redacted, ctx = hook.redact_request(
            {"messages": [{"role": "user", "content": "Reach Alice Smith at alice@example.com or 13812345678."}]},
            scope=scope,
        )
        masked_text = redacted["messages"][0]["content"]

        # 1. Character-by-character OpenAI SSE delta chunks (never leaks partial "<<MIMIPII_" or raw PII early)
        sse_restorer = hook.create_sse_restorer(ctx)
        emitted_parts = []
        for ch in masked_text:
            out_chunk = sse_restorer.feed_chunk({"choices": [{"delta": {"content": ch}, "finish_reason": None}]})
            piece = out_chunk["choices"][0]["delta"]["content"]
            self.assertNotIn("<<MIMIPII_", piece)
            emitted_parts.append(piece)
        end_chunk = sse_restorer.feed_chunk({"choices": [{"delta": {}, "finish_reason": "stop"}]})
        emitted_parts.append(end_chunk["choices"][0]["delta"].get("content", ""))
        self.assertEqual("".join(emitted_parts), "Reach Alice Smith at alice@example.com or 13812345678.")

        # 2. Normal '<' and '<<' text passes through cleanly without buffering indefinitely
        text_restorer = hook.create_stream_restorer(ctx)
        self.assertEqual(text_restorer.feed("a < b and x <<") + text_restorer.feed(" y <div>ok</div>") + text_restorer.flush(), "a < b and x << y <div>ok</div>")

        # 3. mimi-ui/1 SSE streaming via hook.restore_response(..., streaming=True)
        mid = len(masked_text) // 2
        ev1 = chat_cli.make_ui_event("text.delta", session_id="s", message_id="m", run_id="r", state_revision="1", payload={"delta": masked_text[:mid]})
        ev2 = chat_cli.make_ui_event("text.delta", session_id="s", message_id="m", run_id="r", state_revision="1", payload={"delta": masked_text[mid:]})
        ev_done = chat_cli.make_ui_event("turn.completed", session_id="s", message_id="m", run_id="r", state_revision="1", payload={"status": "ok"})
        r1 = hook.restore_response(ev1, ctx, streaming=True)
        r2 = hook.restore_response(ev2, ctx, streaming=True)
        r_done = hook.restore_response(ev_done, ctx)
        self.assertNotIn("<<MIMIPII_", r1["payload"]["delta"])
        self.assertEqual(r1["payload"]["delta"] + r2["payload"]["delta"] + r_done["payload"].get("flushed_tail", ""), "Reach Alice Smith at alice@example.com or 13812345678.")

        # 4. SSE delta.tool_calls stay redacted during streaming
        tool_delta = {"choices": [{"delta": {"tool_calls": [{"function": {"arguments": masked_text}}]}, "finish_reason": None}]}
        out_tool_delta = sse_restorer.feed_chunk(tool_delta)
        self.assertIn("<<MIMIPII_", out_tool_delta["choices"][0]["delta"]["tool_calls"][0]["function"]["arguments"])

        # 5. Truncated token at stream end fails closed
        bad_restorer = hook.create_sse_restorer(ctx)
        bad_restorer.feed_chunk({"choices": [{"delta": {"content": "Hi <<MIMIPII_EMAIL:0123"}, "finish_reason": None}]})
        with self.assertRaises(PrivacyRefusal):
            bad_restorer.feed_chunk({"choices": [{"delta": {}, "finish_reason": "stop"}]})

        # 6. Raw SSE wire lines (data: {...} and data: [DONE])
        wire_restorer = hook.create_sse_restorer(ctx)
        mid2 = len(masked_text) // 2
        line1 = "data: " + json.dumps({"choices": [{"delta": {"content": masked_text[:mid2]}, "finish_reason": None}]}) + "\n"
        line2 = "data: " + json.dumps({"choices": [{"delta": {"content": masked_text[mid2:]}, "finish_reason": None}]}) + "\n"
        out1 = json.loads(wire_restorer.feed_sse_line(line1)[6:])
        out2 = json.loads(wire_restorer.feed_sse_line(line2)[6:])
        done_out = wire_restorer.feed_sse_line("data: [DONE]\n")
        self.assertEqual(done_out, "data: [DONE]\n")
        self.assertNotIn("<<MIMIPII_", out1["choices"][0]["delta"]["content"])
        self.assertEqual(
            out1["choices"][0]["delta"]["content"] + out2["choices"][0]["delta"]["content"],
            "Reach Alice Smith at alice@example.com or 13812345678.",
        )

        # 7. Concurrent mid-stream revocation fails closed
        rev_restorer = hook.create_stream_restorer(ctx)
        self.assertEqual(rev_restorer.feed("Start "), "Start ")
        hook.revoke(principal="owner", profile="default", account="sse-1")
        with self.assertRaises(PrivacyRefusal):
            rev_restorer.feed(masked_text)

    def test_zero_arg_default_hook_uses_real_offline_presidio_and_piighost(self):
        hook = build_seam01_hook()
        scope = {"principal": "owner", "profile": "default", "account": "def-1", "lineage": "l1", "auth_generation": "0"}
        redacted, ctx = hook.redact_request(
            {"messages": [{"role": "user", "content": "Email alice@example.com or call 13812345678"}]},
            scope=scope,
        )
        wire = json.dumps(redacted)
        self.assertNotIn("alice@example.com", wire)
        self.assertNotIn("13812345678", wire)
        self.assertEqual(
            hook.restore_response(redacted["messages"][0]["content"], ctx),
            "Email alice@example.com or call 13812345678",
        )
        with self.assertRaises(PrivacyRefusal):
            hook.redact_request({"messages": [{"role": "user", "content": "sk-proj1234567890abcdef1234"}]}, scope=scope)
        with self.assertRaises(PrivacyRefusal):
            hook.redact_request({"messages": [{"role": "user", "content": "hello"}]}, scope={"principal": ""})


class TestSeam01OfflineFailClosed(unittest.TestCase):
    def test_offline_detector_error_fails_closed_without_leaking_exception_text(self):
        async def exploding_detector(text):
            raise RuntimeError("RAW_SECRET_IN_DETECTOR_EXCEPTION")

        hook = build_seam01_hook(detect=exploding_detector)
        scope = {"principal": "owner", "profile": "default", "account": "off-1", "lineage": "l1", "auth_generation": "0"}
        with self.assertRaises(PrivacyRefusal) as ctx_err:
            hook.redact_request({"messages": [{"role": "user", "content": "hello"}]}, scope=scope)
        self.assertNotIn("RAW_SECRET_IN_DETECTOR_EXCEPTION", str(ctx_err.exception))

    def test_offline_cross_profile_forged_and_revoked_generation_fail_closed(self):
        async def simple_detect(text):
            import re
            return [Hit(m.start(), m.end(), "EMAIL") for m in re.finditer(r"[a-z]+@example\.test", text)]

        hook = MimiPrivacyHook(detect=simple_detect)
        scope_default = {"principal": "owner", "profile": "default", "account": "a1", "lineage": "l1", "auth_generation": "1"}
        scope_work = {"principal": "owner", "profile": "work", "account": "a1", "lineage": "l1", "auth_generation": "1"}

        redacted, ctx_default = hook.redact_request(
            {"messages": [{"role": "user", "content": "alice@example.test"}]},
            scope=scope_default,
        )
        token = redacted["messages"][0]["content"]

        # Cross-profile replay / restore refused
        with self.assertRaises(PrivacyRefusal):
            hook.redact_request({"messages": [{"role": "user", "content": token}]}, scope=scope_work)
        _, ctx_work = hook.redact_request({"messages": [{"role": "user", "content": "plain"}]}, scope=scope_work)
        with self.assertRaises(PrivacyRefusal):
            hook.restore_response(token, ctx_work)

        # Forged token refused
        with self.assertRaises(PrivacyRefusal):
            hook.redact_request({"messages": [{"role": "user", "content": "<<MIMIPII_EMAIL:" + "0" * 32 + ">>"}]}, scope=scope_default)

        # Generation fencing revocation refuses older ctx
        hook.revoke(principal="owner", profile="default", account="a1", min_generation=2)
        with self.assertRaises(PrivacyRefusal):
            hook.restore_response(token, ctx_default)

    def test_offline_invalid_detector_configuration_fails_closed(self):
        with self.assertRaises(PrivacyRefusal):
            MimiPrivacyHook(detect="not-callable")
