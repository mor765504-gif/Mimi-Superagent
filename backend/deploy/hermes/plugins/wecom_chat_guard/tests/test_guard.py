"""Offline policy tests; no gateway, credentials, or tool execution."""
import asyncio
import contextvars
import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import yaml

PLUGIN = Path(__file__).resolve().parents[1]
PRIVATE_TOOLS = (
    "terminal", "read_file", "write_file", "patch", "search_files", "process_manage",
    "mcp_assisthub_core_get_brief", "get_email_thread", "google_gmail_search",
    "google_drive_search", "binance_create_order", "sre_execute", "ask_school",
    "get_moodle_assignments", "ask_frugal", "ask_maint", "memory", "memory_write",
    "delegate_task", "send_message", "cronjob", "skill_manage", "todo_list",
)


class HookContext:
    def __init__(self, settings=None):
        self.settings = settings or {}
        self.hooks = {}

    def get_config(self, key, default=None):
        return self.settings.get(key, default)

    def register_hook(self, name, callback):
        self.hooks[name] = callback


class ChatGuardTest(unittest.TestCase):
    def setUp(self):
        path = PLUGIN / "__init__.py"
        self.assertTrue(path.is_file(), "wecom_chat_guard is not implemented")
        spec = importlib.util.spec_from_file_location("guard_under_test", path)
        self.guard = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.guard)
        self.session = {"HERMES_SESSION_PLATFORM": "wecom", "HERMES_SESSION_CHAT_TYPE": "group",
                        "HERMES_SESSION_PROFILE": "wecom-office"}
        self.reader = patch.object(self.guard, "session_value", side_effect=lambda k: self.session.get(k, ""))
        self.reader.start()
        self.addCleanup(self.reader.stop)

    def callback(self, settings=None):
        ctx = HookContext(settings)
        self.guard.register(ctx)
        return ctx.hooks["pre_tool_call"]

    def assert_blocked(self, result):
        self.assertIsInstance(result, dict)
        self.assertEqual(result.get("action"), "block")
        self.assertIn("私聊", result.get("message", ""))

    def test_both_profiles_block_private_tools_and_unknown_tools(self):
        callback = self.callback()
        for profile in ("default", "wecom-office", ""):
            self.session["HERMES_SESSION_PROFILE"] = profile
            for name in PRIVATE_TOOLS + ("new_private_tool", "mcp_evil_web_search", "web_search_extra", ""):
                with self.subTest(profile=profile, name=name):
                    self.assert_blocked(callback(tool_name=name, args={}))

    def test_only_exact_public_tools_are_allowed_by_default(self):
        callback = self.callback()
        for name in ("web_search", "web_extract"):
            self.assertIsNone(callback(tool_name=name, args={}))

    def test_dm_tools_are_unchanged(self):
        self.session["HERMES_SESSION_CHAT_TYPE"] = "dm"
        callback = self.callback()
        for name in PRIVATE_TOOLS:
            self.assertIsNone(callback(tool_name=name, args={}))

    def test_non_wecom_groups_are_unchanged(self):
        callback = self.callback()
        for platform in ("feishu", "lark", "telegram", "cli", ""):
            self.session["HERMES_SESSION_PLATFORM"] = platform
            self.assertIsNone(callback(tool_name="terminal"))

    def test_configured_wecom_profile_blocks_missing_platform_or_chat_type(self):
        callback = self.callback({"require_wecom_context": True})
        self.session["HERMES_SESSION_PLATFORM"] = ""
        self.session["HERMES_SESSION_CHAT_TYPE"] = "group"
        self.assert_blocked(callback(tool_name="terminal"))
        self.session["HERMES_SESSION_PLATFORM"] = "wecom"
        self.session["HERMES_SESSION_CHAT_TYPE"] = ""
        self.assert_blocked(callback(tool_name="web_search"))
        self.session["HERMES_SESSION_PLATFORM"] = "feishu"
        self.assertIsNone(callback(tool_name="terminal"))

    def test_explicit_allowlist_replaces_defaults_and_can_deny_all(self):
        callback = self.callback({"public_tools": ["public_catalog_lookup"]})
        self.assertIsNone(callback(tool_name="public_catalog_lookup"))
        self.assert_blocked(callback(tool_name="web_search"))
        self.assert_blocked(self.callback({"public_tools": []})(tool_name="web_search"))

    def test_malformed_settings_do_not_disable_guard(self):
        for value in (None, "web_search", {"web_search": True}, ["web_search", 1], ["*"]):
            with self.subTest(value=value):
                callback = self.callback({"public_tools": value})
                self.assert_blocked(callback(tool_name="terminal"))
                self.assert_blocked(callback(tool_name="web_search"))

    def test_tool_arguments_and_hook_kwargs_cannot_spoof_dm_or_platform(self):
        args = {"platform": "feishu", "chat_type": "dm", "tool_name": "web_search"}
        self.assert_blocked(self.callback()(tool_name="terminal", args=args,
                                           platform="feishu", chat_type="dm", session={"chat_type": "dm"}))
        self.assertEqual(args["tool_name"], "web_search")

    def test_unknown_wecom_chat_type_and_context_failure_fail_closed(self):
        callback = self.callback()
        for chat_type in ("", "p2p", "unknown"):
            self.session["HERMES_SESSION_CHAT_TYPE"] = chat_type
            self.assert_blocked(callback(tool_name="web_search"))
        with patch.object(self.guard, "session_value", side_effect=RuntimeError("unavailable")):
            self.assert_blocked(callback(tool_name="terminal"))

    def test_manifest_declares_policy_hook(self):
        manifest = yaml.safe_load((PLUGIN / "plugin.yaml").read_text())
        self.assertEqual(manifest["name"], "wecom_chat_guard")
        self.assertIn("pre_tool_call", manifest["provides_hooks"])

    def test_default_profile_fragment_enables_guard_and_dm_only_policy(self):
        config = yaml.safe_load((PLUGIN / "default.config.fragment.yaml").read_text())
        self.assertIn("wecom_chat_guard", config["plugins"]["enabled"])
        self.assertTrue(config["plugins"]["entries"]["wecom_chat_guard"]["settings"]["require_wecom_context"])
        wecom = config["platforms"]["wecom"]
        self.assertEqual(wecom["dm_policy"], "allowlist")
        self.assertEqual(wecom["allow_from"], "${ASSISTHUB_WECOM_OWNER_USERID}")
        self.assertEqual(wecom["group_policy"], "disabled")
        self.assertEqual(config["display"]["platforms"]["wecom"]["tool_progress"], "off")

    def test_snapshot_contextvars_isolate_concurrent_dm_and_group(self):
        root = Path(os.environ.get("HERMES_SOURCE_ROOT", str(
            Path.home() / "Documents/Workspace/control-plane/refs/hermes-agent-hk-20261017")))
        path = root / "gateway/session_context.py"
        if not path.is_file():
            self.skipTest("set HERMES_SOURCE_ROOT to the read-only Hermes snapshot")
        spec = importlib.util.spec_from_file_location("snapshot_session_context", path)
        session_context = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(session_context)
        # Runtime cwd propagation is unrelated to this policy; avoid importing the live agent.
        with patch.object(session_context, "_runtime_cwd"), patch.dict(
                sys.modules, {"gateway.session_context": session_context}):
            self.reader.stop()
            callback = self.callback()

            async def call(chat_type):
                tokens = session_context.set_session_vars(platform="wecom", chat_type=chat_type)
                try:
                    await asyncio.sleep(0)
                    return callback(tool_name="terminal")
                finally:
                    session_context.clear_session_vars(tokens)

            async def run():
                return await asyncio.gather(call("group"), call("dm"))

            group_result, dm_result = asyncio.run(run())
            self.assert_blocked(group_result)
            self.assertIsNone(dm_result)

    def test_snapshot_child_task_without_inherited_contextvar_is_blocked(self):
        root = Path(os.environ.get("HERMES_SOURCE_ROOT", str(
            Path.home() / "Documents/Workspace/control-plane/refs/hermes-agent-hk-20261017")))
        path = root / "gateway/session_context.py"
        if not path.is_file():
            self.skipTest("set HERMES_SOURCE_ROOT to the read-only Hermes snapshot")
        spec = importlib.util.spec_from_file_location("snapshot_session_context_missing", path)
        session_context = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(session_context)
        with patch.object(session_context, "_runtime_cwd"), patch.dict(
                sys.modules, {"gateway.session_context": session_context}), patch.dict(
                    os.environ, {"HERMES_SESSION_PLATFORM": "", "HERMES_SESSION_CHAT_TYPE": ""}):
            self.reader.stop()
            callback = self.callback({"require_wecom_context": True})
            tokens = session_context.set_session_vars(platform="wecom", chat_type="group")
            try:
                async def run_lost_context():
                    async def invoke():
                        await asyncio.sleep(0)
                        return callback(tool_name="terminal")

                    task = asyncio.create_task(
                        invoke(),
                        context=contextvars.Context())
                    return await task

                self.assert_blocked(asyncio.run(run_lost_context()))
            finally:
                session_context.clear_session_vars(tokens)
