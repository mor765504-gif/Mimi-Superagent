"""Hermes-side checks (plan W2 / E05 E07 E09 E10 on the real host code).

Runs only inside the Hermes venv, against a temporary HERMES_HOME — never a live profile:

    cd /home/hermes/.hermes/hermes-agent && venv/bin/python -m unittest discover \
        -s <repo>/deploy/hermes/persona/tests -p 'test_engine_hermes.py'

MIMI_PROFILE_CONFIG may point at a real profile's config.yaml; it is only *read* (copied
into the temp home without its mcp_servers) so compression parity uses real values.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PERSONA = HERE.parent
PLUGIN = PERSONA.parent / "plugins" / "mimi_tavern"
sys.path.insert(0, str(PERSONA))

try:
    import yaml
    from run_agent import AIAgent  # noqa: F401
    HAVE_HERMES = True
except Exception:  # pragma: no cover - outside the Hermes venv
    HAVE_HERMES = False

import build as persona_build  # noqa: E402

DEFAULT_CONFIG = {
    "model": {"default": "deepseek-flash", "provider": "deepseek"},
    "compression": {"enabled": True, "threshold": 0.5, "threshold_tokens": 256000, "target_ratio": 0.2,
                    "protect_last_n": 20, "protect_first_n": 3, "min_tail_user_messages": 1},
}
COMPARE = ("threshold_percent", "_config_threshold_percent", "threshold_tokens", "protect_first_n",
           "protect_last_n", "summary_target_ratio", "tail_mode", "min_tail_user_messages", "max_tokens",
           "threshold_tokens_cap", "proactive_prune_tokens", "proactive_prune_min_result_chars",
           "proactive_prune_min_reclaim_tokens", "abort_on_summary_failure", "context_length", "model",
           "provider", "base_url", "api_mode", "model_thresholds", "custom_providers",
           "_micro_compact_enabled", "compression_count")


def make_home(root: Path, name: str, engine: str, profile: str, source: Path) -> Path:
    home = root / name
    home.mkdir(parents=True)
    src_cfg = os.environ.get("MIMI_PROFILE_CONFIG")
    cfg = yaml.safe_load(Path(src_cfg).read_text()) if src_cfg else copy.deepcopy(DEFAULT_CONFIG)
    cfg.pop("mcp_servers", None)
    if engine != "compressor":
        cfg["context"] = {"engine": engine}
    (home / "config.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True))
    if engine == "mimi_tavern":
        (home / "plugins").mkdir()
        os.symlink(PLUGIN, home / "plugins" / "mimi_tavern")
        (home / "persona").mkdir()
        shutil.copy(root / "build" / profile / "bundle.json", home / "persona" / "bundle.json")
    return home


def new_agent(home: Path, session_id: str = "t-session"):
    from hermes_constants import reset_hermes_home_override, set_hermes_home_override
    token = set_hermes_home_override(str(home))
    try:
        agent = AIAgent(model="deepseek-flash", provider="deepseek", api_key="sk-test",
                        base_url="https://api.deepseek.com/v1", quiet_mode=True, platform="feishu",
                        skip_memory=True, skip_context_files=True, enabled_toolsets=[],
                        session_id=session_id)
    finally:
        reset_hermes_home_override(token)
    return agent


def transcript():
    return [
        {"role": "user", "content": "在吗"},
        {"role": "assistant", "content": "在呀"},
        {"role": "user", "content": "又连不上了，查一下"},
        {"role": "assistant", "content": "", "tool_calls": [
            {"id": "call_a", "type": "function", "function": {"name": "ops_overview", "arguments": "{}"}},
            {"id": "call_b", "type": "function", "function": {"name": "ops_vpn_check", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "call_a", "content": "{\"ok\": true}"},
        {"role": "tool", "tool_call_id": "call_b", "content": "{\"error\": \"timeout\"}"},
    ]


@unittest.skipUnless(HAVE_HERMES, "needs the Hermes venv")
class HermesEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        source = Path(os.environ.get("MIMI_PERSONA_SOURCE") or (HERE / "fixtures" / "src"))
        persona_build.build(source, ["default", "maint", "link-intake"], cls.root / "build")
        cls.source = source

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def home(self, name, engine="mimi_tavern", profile="default"):
        path = self.root / name
        if path.exists():
            return path
        return make_home(self.root, name, engine, profile, self.source)

    def test_plugin_loads_and_compression_matches_builtin(self):
        plain = new_agent(self.home("plain", "compressor")).context_compressor
        mimi = new_agent(self.home("mimi")).context_compressor
        self.assertEqual(type(mimi).__name__, "MimiContextEngine")
        self.assertEqual(mimi.name, "mimi_tavern")
        diffs = {k: (getattr(plain, k, "<missing>"), getattr(mimi, k, "<missing>")) for k in COMPARE
                 if getattr(plain, k, "<missing>") != getattr(mimi, k, "<missing>")}
        self.assertEqual(diffs, {})
        usage = {"prompt_tokens": 70000, "completion_tokens": 900, "total_tokens": 70900}
        plain.update_from_response(usage)
        mimi.update_from_response(usage)
        self.assertEqual(plain.last_prompt_tokens, mimi.last_prompt_tokens)
        for t in (1000, plain.threshold_tokens - 1, plain.threshold_tokens + 1):
            self.assertEqual(plain.should_compress(t), mimi.should_compress(t), t)

    def assemble(self, agent, messages, idx):
        from agent.turn_request_assembly import assemble_api_request
        agent._current_turn_timestamp = time.time()
        return assemble_api_request(
            agent, messages=messages, current_turn_user_idx=idx, _ext_prefetch_cache=None,
            _plugin_user_context="", moa_config=None, active_system_prompt="SOUL 静态前缀",
            original_user_message=messages[idx]["content"], pending_moa_prepared_request=None,
            request_logger=logging.getLogger("test"))

    def test_real_assembly_keeps_blocks_and_tool_pairs(self):
        agent = new_agent(self.home("mimi"))
        msgs = transcript()
        snapshot = copy.deepcopy(msgs)
        first = self.assemble(agent, msgs, 2).api_messages
        second = self.assemble(agent, msgs, 2).api_messages
        self.assertEqual(msgs, snapshot)  # persisted transcript untouched
        self.assertEqual(json.dumps(first, sort_keys=True), json.dumps(second, sort_keys=True))
        text = json.dumps(first, ensure_ascii=False)
        self.assertIn("<mimi_persona>", first[0]["content"] if isinstance(first[0]["content"], str) else text)
        self.assertEqual(text.count('slot=\\"turn_state\\"'), 1)
        k = next(i for i, m in enumerate(first) if m.get("tool_calls"))
        self.assertEqual([m.get("tool_call_id") for m in first[k + 1:k + 3]], ["call_a", "call_b"])
        self.assertIn("mimi_runtime_context", json.dumps(first[-1], ensure_ascii=False))
        self.assertEqual(agent.context_compressor.last_report["compile_calls"], 2)
        # Completion advances once; the next turn opens a new workspace.
        agent.context_compressor.on_turn_complete(msgs, usage=None, turn_id="t1")
        self.assertEqual(agent.context_compressor._persona.state.completed_user_turns, 1)
        agent.context_compressor.on_turn_complete(msgs, usage=None, turn_id="t1")
        self.assertEqual(agent.context_compressor._persona.state.completed_user_turns, 1)

    def test_profiles_isolated_under_gateway_style_override(self):
        d = new_agent(self.home("mimi")).context_compressor
        m = new_agent(self.home("mimi-maint", profile="maint")).context_compressor
        self.assertEqual(d._persona.bundle.profile_id, "default")
        self.assertEqual(m._persona.bundle.profile_id, "maint")
        self.assertNotEqual(d._persona.path.parent, m._persona.path.parent)
        clone = m.clone_for_agent()
        self.assertIsNone(clone._persona)
        self.assertIs(clone._bundle, m._bundle)

    def test_planner_off_makes_no_auxiliary_calls(self):
        import agent.auxiliary_client as aux
        import agent.oneshot as oneshot
        calls = []
        orig_llm, orig_one = aux.call_llm, oneshot.run_oneshot
        aux.call_llm = lambda *a, **k: calls.append(("call_llm", k.get("task"))) or orig_llm(*a, **k)
        oneshot.run_oneshot = lambda *a, **k: calls.append(("oneshot", k.get("task"))) or ""
        try:
            agent = new_agent(self.home("mimi"))
            msgs = [{"role": "user", "content": "你今天怎么不像你了"}]
            for _ in range(3):
                self.assemble(agent, msgs, 0)
        finally:
            aux.call_llm, oneshot.run_oneshot = orig_llm, orig_one
        self.assertEqual(calls, [])

    def test_session_reset_starts_fresh_state(self):
        agent = new_agent(self.home("mimi"), session_id="reset-me")
        eng = agent.context_compressor
        msgs = [{"role": "user", "content": "在吗"}]
        self.assemble(agent, msgs, 0)
        eng.on_turn_complete(msgs, turn_id="a")
        eng.on_session_reset()
        self.assertIsNone(eng._persona)
        eng.on_session_start("fresh", hermes_home=str(self.home("mimi")))
        self.assertEqual(eng._persona.state.completed_user_turns, 0)
        self.assertEqual(eng.compression_count, 0)


if __name__ == "__main__":
    unittest.main()
