"""Controlled lifecycle evidence for the Persona adapter; no model or network.

The fixture supplies only the ContextCompressor constructor and public lifecycle
methods because this source-only test environment does not contain the pinned
Hermes compressor. These checks exercise the real Mimi bundle/session/compiler
code. Native request assembly and compression parity remain test_engine_hermes.py
checks and are not established by this fixture.
"""

from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import sys
import tempfile
import types
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
PERSONA = HERE.parent
PLUGINS = PERSONA.parent / "plugins"
sys.path.insert(0, str(PLUGINS))
sys.path.insert(0, str(PERSONA))

import build as persona_build  # noqa: E402
from mimi_tavern.compiler import estimate_tokens  # noqa: E402
from mimi_tavern.state import SessionPersonaState, save_state, state_path  # noqa: E402


class _CompressorInterface:
    """Public-interface fixture, deliberately not a compression implementation."""

    def __init__(self, **kwargs):
        self.constructor_kwargs = kwargs

    def on_session_start(self, session_id, **kwargs):
        self.native_session_id = session_id

    def on_session_reset(self):
        self.native_session_id = None


def _adapter_module():
    agent = types.ModuleType("agent")
    agent.__path__ = []
    compressor = types.ModuleType("agent.context_compressor")
    compressor.ContextCompressor = _CompressorInterface
    name = "mimi_tavern._controlled_observation_engine"
    spec = importlib.util.spec_from_file_location(name, PLUGINS / "mimi_tavern" / "engine.py")
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"agent": agent, "agent.context_compressor": compressor, name: module}):
        spec.loader.exec_module(module)
    return module


class PersonaObservation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.adapter = _adapter_module()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        persona_build.build(HERE / "fixtures" / "src", ["default", "maint"], self.root / "build")
        self.enterContext(patch.object(self.adapter, "_hermes_home", return_value=None))
        self.enterContext(patch.object(self.adapter, "compressor_kwargs", return_value={}))
        self.enterContext(patch.object(self.adapter, "_hermes_estimator", return_value=estimate_tokens))
        self.enterContext(patch.object(self.adapter, "_planner_call", return_value=self._no_model))
        self.engine = self.adapter.MimiContextEngine()

    def _no_model(self, *_args, **_kwargs):
        self.fail("observation checks must not call a model")

    def home(self, name="primary", profile="default", revision="fixture-v1", marker="VERSION_A"):
        home = self.root / name
        (home / "persona").mkdir(parents=True, exist_ok=True)
        raw = json.loads((self.root / "build" / profile / "bundle.json").read_text())
        raw["persona_revision"] = revision
        raw["card"]["data"]["extensions"]["assisthub"]["persona_revision"] = revision
        for entry in raw["card"]["data"]["character_book"]["entries"]:
            if entry["id"] == "core-style":
                entry["content"] = marker
        (home / "persona" / "bundle.json").write_text(json.dumps(raw, ensure_ascii=False, indent=1))
        return home

    def start(self, home, session="session-a", **kwargs):
        self.engine.on_session_start(session, hermes_home=str(home), **kwargs)
        if self.engine._persona is not None:
            self.engine._persona.clock = lambda: datetime(2026, 11, 9, 10, 0, tzinfo=timezone.utc)

    def select(self, *, engine=None, budget=128000):
        engine = engine or self.engine
        request = [{"role": "system", "content": "Synthetic static prefix"},
                   {"role": "user", "content": "在吗"}]
        before = copy.deepcopy(request)
        out = engine.select_context(request, incoming_message=request[-1], budget_tokens=budget)
        self.assertEqual(request, before)
        return out

    def digest(self, home):
        return hashlib.sha256((home / "persona" / "bundle.json").read_bytes()).hexdigest()

    def test_report_binds_loaded_bundle_profile_session_and_compiled_stage(self):
        self.assertIsNone(getattr(self.engine, "last_report", "missing"))
        home = self.home(profile="maint")
        self.start(home, "maint-session")
        self.assertIsNone(self.engine.last_report)
        self.assertIsNotNone(self.select())
        report = self.engine.last_report
        self.assertEqual(report["profile_id"], "maint")
        self.assertEqual(report["session_id"], "maint-session")
        self.assertEqual(report["persona_revision"], "fixture-v1")
        self.assertEqual(report["bundle_sha256"], self.digest(home))
        self.assertEqual(report["bundle_source"], "bundle_file")
        self.assertEqual(report["evidence_stage"], "compiled")
        self.engine.on_turn_complete([], turn_id="t1")
        self.assertEqual(self.engine.last_report["evidence_stage"], "compiled")
        self.assertNotIn("accepted", self.engine.last_report)
        self.assertNotIn("observed", self.engine.last_report)

    def test_session_start_reset_and_clone_clear_previous_report(self):
        home = self.home()
        self.start(home)
        self.select()
        original = copy.deepcopy(self.engine.last_report)
        clone = self.engine.clone_for_agent()
        self.assertIsNone(clone.last_report)
        self.assertIsNone(clone._persona)
        self.assertEqual(self.engine.last_report, original)
        self.start(home, "session-b")
        self.assertIsNone(self.engine.last_report)
        self.select()
        self.assertEqual(self.engine.last_report["session_id"], "session-b")
        self.engine.on_session_reset()
        self.assertIsNone(self.engine.last_report)
        self.assertIsNone(self.select())

    def test_selection_exception_and_budget_failure_clear_previous_report(self):
        self.start(self.home())
        self.select()
        with patch.object(self.engine._persona, "select", side_effect=ValueError("synthetic failure")):
            self.assertIsNone(self.select())
        self.assertIsNone(self.engine.last_report)
        self.select()
        self.assertIsNone(self.select(budget=1))
        self.assertIsNone(self.engine.last_report)

    def test_failed_or_interrupted_turn_does_not_retain_success_report(self):
        self.start(self.home())
        for flag in ("failed", "interrupted"):
            self.select()
            self.engine.on_turn_complete([], turn_id=flag, **{flag: True})
            self.assertIsNone(self.engine.last_report)

    def test_missing_bundle_on_new_same_home_session_clears_report(self):
        home = self.home()
        self.start(home)
        self.select()
        (home / "persona" / "bundle.json").unlink()
        self.start(home, "unavailable-session")
        self.assertIsNone(self.engine._persona)
        self.assertIsNone(self.engine.last_report)
        self.assertIsNone(self.select())

    def test_same_revision_change_is_seen_next_session_not_inside_tool_loop(self):
        home = self.home()
        self.start(home)
        first = self.select()
        old_digest = self.digest(home)
        self.home(revision="fixture-v1", marker="VERSION_B")
        self.assertNotEqual(self.digest(home), old_digest)
        same_turn = self.select()
        self.assertEqual(same_turn, first)
        self.assertEqual(self.engine.last_report.get("bundle_sha256"), old_digest)
        self.start(home, "session-b")
        self.assertIsNone(self.engine.last_report)
        changed = self.select()
        self.assertIn("VERSION_B", json.dumps(changed))
        self.assertNotIn("VERSION_A", json.dumps(changed))
        self.assertEqual(self.engine.last_report["persona_revision"], "fixture-v1")
        self.assertEqual(self.engine.last_report["bundle_sha256"], self.digest(home))

    def test_revision_change_and_rollback_preserve_compatible_state_and_report_rebind(self):
        home = self.home(revision="fixture-v2", marker="VERSION_B")
        old = SessionPersonaState.initial("fixture-character", "default", "fixture-v1", "secretary")
        raw = json.loads((home / "persona" / "bundle.json").read_text())
        old.character_id = raw["card"]["data"]["extensions"]["assisthub"]["character_id"]
        old.completed_user_turns = 7
        old.activation_state = {"timed": {"sticky_until": 9, "cooldown_until": 11}}
        old.scene["speech_act"] = "correction"
        old.last_committed_turn_id = "previous-turn"
        save_state(state_path(home, "continued"), old)
        self.start(home, "continued")
        self.assertEqual(self.engine._persona.state.completed_user_turns, 7)
        self.assertEqual(self.engine._persona.state.activation_state, old.activation_state)
        self.assertEqual(self.engine._persona.state.scene, old.scene)
        self.assertEqual(self.engine._persona.state.last_committed_turn_id, "previous-turn")
        self.assertEqual(self.engine._persona.state.persona_revision, "fixture-v2")
        self.select()
        self.assertEqual(self.engine.last_report["state_revision"], {
            "previous": "fixture-v1", "current": "fixture-v2", "changed": True,
            "policy": "preserve_compatible_state"})
        self.engine.on_turn_complete([], turn_id="v2-turn")
        self.assertEqual(self.engine._persona.state.completed_user_turns, 8)
        self.home(revision="fixture-v1", marker="VERSION_A")
        self.start(home, "continued")
        out = self.select()
        self.assertIn("VERSION_A", json.dumps(out))
        self.assertNotIn("VERSION_B", json.dumps(out))
        self.assertEqual(self.engine._persona.state.completed_user_turns, 8)
        self.assertEqual(self.engine.last_report["bundle_sha256"], self.digest(home))
        self.assertEqual(self.engine.last_report["state_revision"]["previous"], "fixture-v2")
        self.assertEqual(self.engine.last_report["state_revision"]["current"], "fixture-v1")

    def test_compression_same_home_and_bundle_carries_state_but_not_report(self):
        home = self.home()
        self.start(home)
        self.select()
        self.engine.on_turn_complete([], turn_id="original")
        persona = self.engine._persona
        self.start(home, "compressed-child", boundary_reason="compression")
        self.assertIs(self.engine._persona, persona)
        self.assertEqual(persona.state.completed_user_turns, 1)
        self.assertEqual(persona.path, state_path(home, "compressed-child"))
        self.assertIsNone(self.engine.last_report)
        self.select()
        self.assertEqual(self.engine.last_report["session_id"], "compressed-child")

    def test_compression_different_home_with_identical_bundle_does_not_carry_state(self):
        home_a, home_b = self.home("a"), self.home("b")
        self.assertEqual(self.digest(home_a), self.digest(home_b))
        self.start(home_a)
        self.select()
        self.engine.on_turn_complete([], turn_id="private-a")
        self.select()  # A pending turn still cannot cross the home boundary.
        old = self.engine._persona
        self.start(home_b, "child-b", boundary_reason="compression")
        self.assertIsNot(self.engine._persona, old)
        self.assertEqual(self.engine._persona.home, home_b)
        self.assertEqual(self.engine._persona.state.completed_user_turns, 0)
        self.assertEqual(self.engine._persona.path, state_path(home_b, "child-b"))
        self.assertIsNone(self.engine.last_report)
        self.assertFalse(state_path(home_a, "child-b").exists())
        self.select()
        self.assertEqual(self.engine.last_report["session_id"], "child-b")

    def test_compression_changed_bundle_does_not_reuse_old_persona_state(self):
        home = self.home()
        self.start(home)
        self.select()
        self.engine.on_turn_complete([], turn_id="version-a")
        old = self.engine._persona
        self.home(revision="fixture-v2", marker="VERSION_B")
        self.start(home, "changed-child", boundary_reason="compression")
        self.assertIsNot(self.engine._persona, old)
        self.assertEqual(self.engine._persona.state.completed_user_turns, 0)
        out = self.select()
        self.assertIn("VERSION_B", json.dumps(out))
        self.assertEqual(self.engine.last_report["bundle_sha256"], self.digest(home))

    def test_pending_fourth_turn_compression_keeps_loaded_bundle_and_workspace(self):
        home = self.home()
        self.start(home)
        for turn in range(1, 4):
            self.select()
            self.engine.on_turn_complete([], turn_id=f"completed-{turn}")
        before = self.select()
        persona = self.engine._persona
        bundle, workspace = persona.bundle, persona.ws
        old_digest = self.digest(home)
        self.assertEqual(persona.state.completed_user_turns, 3)
        self.assertEqual(self.engine.last_report["turn_number"], 4)
        self.assertEqual(self.engine.last_report["compile_calls"], 1)

        self.home(revision="fixture-v1", marker="VERSION_B")
        new_digest = self.digest(home)
        self.assertNotEqual(new_digest, old_digest)
        self.start(home, "compressed-child", boundary_reason="compression")
        self.assertIsNone(self.engine.last_report)
        self.assertIs(self.engine._persona, persona)
        self.assertIs(persona.bundle, bundle)
        self.assertIs(persona.ws, workspace)
        self.assertEqual(persona.state.completed_user_turns, 3)
        continued = self.select()
        self.assertEqual(continued, before)
        self.assertIn("VERSION_A", json.dumps(continued))
        self.assertNotIn("VERSION_B", json.dumps(continued))
        self.assertEqual(self.engine.last_report["bundle_sha256"], old_digest)
        self.assertEqual(self.engine.last_report["session_id"], "compressed-child")
        self.assertEqual(self.engine.last_report["turn_number"], 4)
        self.assertEqual(self.engine.last_report["compile_calls"], 2)
        self.engine.on_turn_complete([], turn_id="completed-4")
        self.assertEqual(persona.state.completed_user_turns, 4)

        self.start(home, "ordinary-new-session")
        changed = self.select()
        self.assertIn("VERSION_B", json.dumps(changed))
        self.assertNotIn("VERSION_A", json.dumps(changed))
        self.assertEqual(self.engine.last_report["bundle_sha256"], new_digest)
        self.assertIsNot(self.engine._persona, persona)

    def test_pending_compression_different_profile_does_not_carry_workspace(self):
        home = self.home()
        self.start(home)
        self.select()
        self.engine.on_turn_complete([], turn_id="old-profile-turn")
        self.select()
        previous = self.engine._persona
        workspace = previous.ws
        self.home(profile="maint", marker="MAINT_VERSION")
        self.start(home, "maint-child", boundary_reason="compression")
        self.assertIsNone(self.engine.last_report)
        self.assertIsNot(self.engine._persona, previous)
        self.assertIsNot(self.engine._persona.ws, workspace)
        self.assertEqual(self.engine._persona.state.completed_user_turns, 0)
        changed = self.select()
        self.assertIn("MAINT_VERSION", json.dumps(changed))
        self.assertNotIn("VERSION_A", json.dumps(changed))
        self.assertEqual(self.engine.last_report["profile_id"], "maint")
        self.assertEqual(self.engine.last_report["turn_number"], 1)
        self.assertEqual(self.engine.last_report["compile_calls"], 1)


if __name__ == "__main__":
    unittest.main()
