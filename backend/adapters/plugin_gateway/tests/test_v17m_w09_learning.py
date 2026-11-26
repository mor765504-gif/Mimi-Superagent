"""Comprehensive Tests for V17M-W09 Learning Business Semantics, Concept Mastery Evidence & Tutor Stances.

Covers:
1. Honest reading vs mastery (`build_lesson` defaults `mark_read=False`, NEVER auto-marks read;
   explicit user read confirmation or verified `read_evidence` sets `read=True` without `mastered=True`).
2. Concept-level mastery evidence binding `(concept_id, material_hash, outline_revision, question_id,
   actual_answer, citation_evidence, independent_check)` — answering 1 concept NEVER marks the
   entire lesson or session as `mastered`; full mastery requires all concepts across all sections.
3. Material file modification, outline revision edits, and later wrong answers (counter-evidence)
   invalidate affected concept mastery (`needs_recheck`) while preserving full append-only history.
4. Adaptive stuck-pivot & W10 `mode_policy.py` consumption (`study` mode):
   - `stuck_count` escalation (`hint` -> `explanation` + `worked_example` -> `direct_answer_and_walkthrough`
     -> fresh `independent_application` check)
   - Explicit confusion cues ("I don't understand" / "我不懂") never accidentally pass rubric and
     pivot immediately away from quizzing with zero extra LLM classifier calls
   - Scaffolded pass stays `needs_independent_check` until a fresh `independent_application` check passes
   - S3 `v17m-turn-context/1` read-only sanitization with zero permission elevation
5. Restart persistence across fresh `CanonicalMcpManager` + stdio MCP subprocess with zero shadow SQLite DBs.
6. Local HTTP OpenAI-compatible tutor backend compatibility (exact 1 HTTP call per op, zero extra
   classifier calls, honest requested/observed model metadata, secret non-persistence, fabricated
   citation fail-closed rejection) & legacy V17P session JSON upgrade compatibility.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import threading
import unittest

REPO_ROOT = Path(__file__).resolve().parents[3]
CORE_DIR = REPO_ROOT / "core"
for p in (str(REPO_ROOT), str(CORE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from assisthub_core.tools.authority import HostAuthority, HostIdentity  # noqa: E402
from deploy.hermes.plugins.mimi_tavern import mode_policy as w10_mode_policy  # noqa: E402

from adapters.plugin_gateway.contracts import (  # noqa: E402
    FORBIDDEN_DB_EXTENSIONS,
    PluginContractError,
    PluginStoreLayout,
    validate_plugin_descriptor,
)
from adapters.plugin_gateway.mcp import CanonicalMcpManager  # noqa: E402
from adapters.plugin_gateway.security import HostAuthorityAdapter  # noqa: E402
from adapters.plugin_gateway.verticals.learning_workflow import (  # noqa: E402
    LEARNING_PLUGIN_ID,
    LearningEngine,
    OpenAICompatibleTutorBackend,
    SourceDocument,
    build_learning_plugin_descriptor,
    mount_learning_mcp_session,
)

ARTICLE_V1 = (
    "# Distributed Consensus and Leasing\n"
    "\n"
    "## Fencing Tokens\n"
    "A fencing token is a monotonically increasing integer issued by the lock service on every lease grant.\n"
    "Storage servers reject any write request carrying a stale fencing token lower than the highest seen token.\n"
    "\n"
    "## Heartbeats and Quorums\n"
    "A quorum requires a strict majority of replicas to acknowledge each committed log entry before confirmation.\n"
    "Network partitions can isolate a former leader, making monotonic fencing essential for linearizability.\n"
)

ARTICLE_V2 = (
    "# Distributed Consensus and Leasing\n"
    "\n"
    "## Fencing Tokens\n"
    "A fencing epoch combines a monotonically increasing integer with a term identifier issued on every lease grant.\n"
    "Storage servers reject any write request carrying a stale epoch lower than the highest persisted fencing epoch.\n"
    "\n"
    "## Heartbeats and Quorums\n"
    "A quorum requires a strict majority of replicas to acknowledge each committed log entry before confirmation.\n"
    "Network partitions can isolate a former leader, making monotonic fencing essential for linearizability.\n"
)


def _make_authority() -> tuple[HostAuthorityAdapter, str]:
    core_auth = HostAuthority()
    identity = HostIdentity(
        principal="user-w09",
        profile="default",
        account="acct-w09",
        task_scope="task-w09",
        generation=1,
    )
    host_ref = core_auth.register(
        current=lambda: identity,
        permits=lambda _ident, _domain, _op: True,
    )
    adapter = HostAuthorityAdapter(
        core_auth,
        admin_permits=lambda _ident, _action, _pid: True,
    )
    return adapter, host_ref


def _assert_no_sqlite_files(root: Path) -> None:
    for p in root.rglob("*"):
        if p.is_file():
            lower = p.name.lower()
            for ext in FORBIDDEN_DB_EXTENSIONS:
                if lower.endswith(ext):
                    raise AssertionError(f"Forbidden shadow SQLite DB file created: {p}")


class _MockLiveTutorHandler(BaseHTTPRequestHandler):
    hits: list[dict] = []
    fabricate_citation: bool = False

    def log_message(self, format: str, *args) -> None:  # noqa: A003
        return

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        user_msg = json.loads(body["messages"][-1]["content"])
        task = user_msg.get("task")
        self.__class__.hits.append(
            {
                "task": task,
                "model": body.get("model"),
                "concept_id": user_msg.get("concept_id"),
                "check_kind": user_msg.get("check_kind"),
            }
        )

        if task == "create_outline":
            doc = user_msg["documents"][0]
            lines = doc["numbered_text"].splitlines()
            sections = []
            for idx, ln in enumerate(lines, start=1):
                if ": ## " in ln:
                    title = ln.split(": ## ", 1)[1].strip()
                    sections.append(
                        {
                            "section_id": f"live-sec-{len(sections) + 1}",
                            "title": title,
                            "source_id": doc["source_id"],
                            "source_name": doc["name"],
                            "line_start": idx,
                            "line_end": min(len(lines), idx + 2),
                            "summary": f"Live summary of {title}",
                            "key_terms": [w.lower() for w in re.findall(r"[A-Za-z]{4,}", title)],
                        }
                    )
            out = {"title": "Live Course Outline", "sections": sections}
        elif task == "build_lesson":
            sec = user_msg["section"]
            if self.__class__.fabricate_citation:
                out = {
                    "title": sec["title"],
                    "explanation": "Fabricated.",
                    "key_concepts": ["hallucinated"],
                    "citations": [{"line_start": 4, "line_end": 4, "quote": "NOT IN SOURCE FILE"}],
                }
            else:
                lines = user_msg["numbered_text"].splitlines()
                target_line_num = min(len(lines), int(sec["line_start"]) + 1)
                raw_line = lines[target_line_num - 1].split(": ", 1)[1]
                out = {
                    "title": sec["title"],
                    "explanation": f"Grounded live lesson at L{target_line_num}.",
                    "key_concepts": list(sec.get("key_terms") or ["concept"]),
                    "citations": [
                        {
                            "line_start": target_line_num,
                            "line_end": target_line_num,
                            "quote": raw_line,
                        }
                    ],
                }
        elif task == "ask_question":
            cites = user_msg["lesson"]["citations"]
            cid = user_msg.get("concept_id") or "live-concept"
            ck = user_msg.get("check_kind") or "understanding_check"
            out = {
                "question_id": f"q-live-{cid}-{ck}",
                "prompt": f"Explain {cid} ({ck}) based on the cited line.",
                "source_citations": cites,
                "rubric": [
                    {"criterion_id": "c1", "description": "Mentions source mechanism", "required_keyword": "source"},
                ],
                "pass_threshold": 0.7,
            }
        elif task == "evaluate_answer":
            ans = str(user_msg.get("answer", "")).lower()
            ok = any(k in ans for k in ("monotonic", "stale", "quorum", "majority", "linearizability", "fencing"))
            out = {
                "score": 1.0 if ok else 0.0,
                "passed": ok,
                "matched_criteria": ["c1"] if ok else [],
                "missing_criteria": [] if ok else ["c1"],
                "feedback": "Grounded answer." if ok else "Missing core source mechanism.",
            }
        else:
            out = {}

        resp = {
            "id": "chatcmpl-w09-test",
            "object": "chat.completion",
            "model": "mgrs-tutor-observed-w09",
            "usage": {"prompt_tokens": 90, "completion_tokens": 45, "total_tokens": 135},
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": json.dumps(out)},
                    "finish_reason": "stop",
                }
            ],
        }
        raw = json.dumps(resp).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class V17MW09LearningSemanticsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="v17m-w09-", dir="/tmp")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(os.path.realpath(self.tmp.name))
        self.state_root = self.root / "state"
        self.docs_root = self.root / "docs"
        self.state_root.mkdir(parents=True, exist_ok=True)
        self.docs_root.mkdir(parents=True, exist_ok=True)
        self.article_path = self.docs_root / "consensus_leasing.md"
        self.article_path.write_text(ARTICLE_V1, encoding="utf-8")

    def test_descriptor_keeps_exact_six_backward_compatible_mcp_tools(self) -> None:
        desc = build_learning_plugin_descriptor()
        validated = validate_plugin_descriptor(desc.to_dict())
        self.assertEqual(validated.plugin_id, LEARNING_PLUGIN_ID)
        self.assertEqual(
            {c.raw_name for c in validated.capabilities},
            {
                "learning_create_outline",
                "learning_edit_outline",
                "learning_build_lesson",
                "learning_ask_question",
                "learning_submit_answer",
                "learning_get_progress",
            },
        )
        build_cap = next(c for c in validated.capabilities if c.raw_name == "learning_build_lesson")
        self.assertFalse(build_cap.input_schema["properties"]["mark_read"]["default"])

    def test_build_lesson_never_auto_marks_read_until_explicit_confirmation(self) -> None:
        authority, host_ref = _make_authority()
        sess_id = "w09-read-honesty"
        mgr = CanonicalMcpManager()
        try:
            wf = mount_learning_mcp_session(
                manager=mgr,
                authority=authority,
                host_ref=host_ref,
                state_root=self.state_root,
                allowed_roots=[self.docs_root],
                installation_id="inst-w09-read",
            )
            created, _, _ = wf.call_tool(
                "learning_create_outline",
                {"session_id": sess_id, "source_paths": [str(self.article_path)]},
            )
            sec1 = created["outline"]["sections"][0]["section_id"]
            self.assertEqual(created["status"], "outlined")
            self.assertFalse(created["read_completed"])
            self.assertFalse(created["mastered"])

            # Default learning_build_lesson MUST NOT mark material as read!
            built_default, _, _ = wf.call_tool(
                "learning_build_lesson",
                {"session_id": sess_id, "section_id": sec1},
            )
            self.assertFalse(built_default["read"])
            self.assertFalse(built_default["read_confirmed"])
            self.assertFalse(built_default["read_completed"])
            self.assertFalse(built_default["lesson"]["read"])
            self.assertEqual(built_default["status"], "lesson_built")
            self.assertFalse(built_default["mastered"])

            # Unverified read_evidence MUST NOT mark material as read!
            built_unverified, _, _ = wf.call_tool(
                "learning_build_lesson",
                {
                    "session_id": sess_id,
                    "section_id": sec1,
                    "read_evidence": {"verified": False, "confirmed": False},
                },
            )
            self.assertFalse(built_unverified["read"])
            self.assertFalse(built_unverified["read_completed"])
            self.assertEqual(built_unverified["status"], "lesson_built")

            # Explicit verified reading evidence marks that section read (NEVER mastered!)
            built_confirmed, _, _ = wf.call_tool(
                "learning_build_lesson",
                {
                    "session_id": sess_id,
                    "section_id": sec1,
                    "read_evidence": {
                        "confirmed_by": "user",
                        "verified": True,
                        "lines_reviewed": [4, 5],
                    },
                },
            )
            self.assertTrue(built_confirmed["read"])
            self.assertTrue(built_confirmed["read_confirmed"])
            self.assertTrue(built_confirmed["read_completed"])
            self.assertFalse(built_confirmed["all_sections_read"])  # sec-2 still unread!
            self.assertEqual(built_confirmed["status"], "read")
            self.assertFalse(built_confirmed["mastered"])

            prog, _, _ = wf.call_tool("learning_get_progress", {"session_id": sess_id})
            self.assertEqual(len(prog["read_history"]), 1)
            self.assertEqual(prog["read_history"][0]["evidence_kind"], "verified_reading_evidence")
            self.assertTrue(prog["section_reading"][sec1]["read"])
            sec2 = created["outline"]["sections"][1]["section_id"]
            self.assertFalse(prog["section_reading"][sec2]["read"])
        finally:
            mgr.dispose()

        # Direct confirm_read API also works cleanly
        engine = LearningEngine(self.state_root, allowed_roots=[self.docs_root])
        conf = engine.confirm_read(session_id=sess_id, section_id="sec-2")
        self.assertTrue(conf["read"])
        self.assertTrue(conf["all_sections_read"])
        self.assertFalse(conf["mastered"])
        _assert_no_sqlite_files(self.state_root)

    def test_one_concept_never_marks_whole_lesson_or_session_mastered(self) -> None:
        engine = LearningEngine(self.state_root, allowed_roots=[self.docs_root])
        sess_id = "w09-concept-binding"
        created = engine.create_outline(session_id=sess_id, source_paths=[str(self.article_path)])
        mat_hash = created["material_hash"]
        self.assertTrue(mat_hash.startswith("sha256:"))
        sections = created["outline"]["sections"]
        self.assertEqual(len(sections), 2)
        sec1, sec2 = sections[0]["section_id"], sections[1]["section_id"]

        built1 = engine.build_lesson(session_id=sess_id, section_id=sec1)
        self.assertFalse(built1["read"])
        sec1_concepts = built1["concept_ids"]
        self.assertGreaterEqual(len(sec1_concepts), 2)

        # Answer concept 1 correctly
        q1_res = engine.ask_question(session_id=sess_id, section_id=sec1, concept_id=sec1_concepts[0])
        q1_id = q1_res["question"]["question_id"]
        ans1 = (
            "A fencing token is a monotonically increasing integer issued by the lock service "
            "on every lease grant, and storage servers reject any write request with a stale token."
        )
        sub1 = engine.submit_answer(session_id=sess_id, question_id=q1_id, answer=ans1)
        self.assertTrue(sub1["evaluation"]["passed"])
        self.assertTrue(sub1["independent_check"])

        # Concept 1 is mastered with full evidence binding
        c1_rec = sub1["concept_mastery"]
        self.assertEqual(c1_rec["concept_id"], sec1_concepts[0])
        self.assertEqual(c1_rec["status"], "mastered")
        self.assertTrue(c1_rec["mastered"])
        self.assertEqual(c1_rec["material_hash"], mat_hash)
        self.assertEqual(c1_rec["outline_revision"], 1)
        self.assertEqual(c1_rec["question_id"], q1_id)
        self.assertEqual(c1_rec["actual_answer"], ans1)
        self.assertGreaterEqual(len(c1_rec["citation_evidence"]), 1)
        self.assertTrue(c1_rec["independent_check"])

        # STRICT INVARIANT: 1 concept != whole lesson mastered AND != whole session mastered!
        self.assertFalse(sub1["section_mastery"][sec1]["mastered"])
        self.assertEqual(sub1["section_mastery"][sec1]["status"], "partial_mastery")
        self.assertFalse(sub1["mastered"])
        self.assertIsNone(sub1["mastered_at"])
        self.assertEqual(sub1["status"], "partial_mastery")
        self.assertEqual(sub1["mastery_summary"]["mastered_concepts"], 1)
        self.assertGreaterEqual(sub1["mastery_summary"]["total_concepts"], 4)

        # Complete remaining concepts in sec-1 -> sec-1 mastered, session STILL partial_mastery!
        for cid in sec1_concepts[1:]:
            q_res = engine.ask_question(session_id=sess_id, section_id=sec1, concept_id=cid)
            res = engine.submit_answer(session_id=sess_id, question_id=q_res["question"]["question_id"], answer=ans1)
            self.assertTrue(res["evaluation"]["passed"])
            self.assertEqual(res["concept_mastery"]["status"], "mastered")

        prog_mid = engine.get_progress(session_id=sess_id)
        self.assertTrue(prog_mid["section_mastery"][sec1]["mastered"])
        self.assertFalse(prog_mid["section_mastery"][sec2]["mastered"])
        self.assertFalse(prog_mid["mastered"])
        self.assertEqual(prog_mid["status"], "partial_mastery")

        # Complete all concepts in sec-2 -> NOW whole session earns mastered!
        built2 = engine.build_lesson(session_id=sess_id, section_id=sec2)
        ans2 = (
            "A quorum requires a strict majority of replicas to acknowledge each committed log entry "
            "before confirmation, and network partitions can isolate a former leader so monotonic fencing "
            "is essential for linearizability."
        )
        for cid in built2["concept_ids"]:
            q_res = engine.ask_question(session_id=sess_id, section_id=sec2, concept_id=cid)
            res = engine.submit_answer(session_id=sess_id, question_id=q_res["question"]["question_id"], answer=ans2)
            self.assertTrue(res["evaluation"]["passed"])

        prog_final = engine.get_progress(session_id=sess_id)
        self.assertTrue(prog_final["mastered"])
        self.assertEqual(prog_final["status"], "mastered")
        self.assertIsNotNone(prog_final["mastered_at"])
        self.assertTrue(prog_final["mastery_summary"]["all_concepts_mastered"])

    def test_material_change_outline_revision_and_counter_evidence_preserve_history(self) -> None:
        engine = LearningEngine(self.state_root, allowed_roots=[self.docs_root])
        sess_id = "w09-recheck-history"
        created = engine.create_outline(session_id=sess_id, source_paths=[str(self.article_path)])
        original_hash = created["material_hash"]
        sec1, sec2 = created["outline"]["sections"][0]["section_id"], created["outline"]["sections"][1]["section_id"]

        ans1 = (
            "A fencing token is a monotonically increasing integer issued by the lock service "
            "on every lease grant, and storage servers reject any write request carrying a stale fencing token."
        )
        ans2 = (
            "A quorum requires a strict majority of replicas to acknowledge each committed log entry "
            "before confirmation, while network partitions isolate former leaders making monotonic fencing "
            "essential for linearizability."
        )

        # Master all concepts across both sections
        b1 = engine.build_lesson(session_id=sess_id, section_id=sec1, mark_read=True)
        for cid in b1["concept_ids"]:
            q = engine.ask_question(session_id=sess_id, section_id=sec1, concept_id=cid)
            engine.submit_answer(session_id=sess_id, question_id=q["question"]["question_id"], answer=ans1)
        b2 = engine.build_lesson(session_id=sess_id, section_id=sec2, mark_read=True)
        for cid in b2["concept_ids"]:
            q = engine.ask_question(session_id=sess_id, section_id=sec2, concept_id=cid)
            engine.submit_answer(session_id=sess_id, question_id=q["question"]["question_id"], answer=ans2)

        prog_mastered = engine.get_progress(session_id=sess_id)
        self.assertTrue(prog_mastered["mastered"])
        initial_attempts = prog_mastered["assessment_attempts"]
        self.assertEqual(initial_attempts, len(b1["concept_ids"]) + len(b2["concept_ids"]))

        # 1) Counter-evidence: later WRONG answer on an already-mastered concept invalidates ONLY that concept
        target_cid = b1["concept_ids"][0]
        q_recheck = engine.ask_question(session_id=sess_id, section_id=sec1, concept_id=target_cid)
        wrong_sub = engine.submit_answer(
            session_id=sess_id,
            question_id=q_recheck["question"]["question_id"],
            answer="Unrelated guess about bananas and umbrellas.",
        )
        self.assertFalse(wrong_sub["evaluation"]["passed"])
        self.assertEqual(wrong_sub["concept_mastery"]["status"], "needs_recheck")
        self.assertEqual(wrong_sub["concept_mastery"]["invalidation_reason"], "counter_evidence")
        self.assertFalse(wrong_sub["concept_mastery"]["mastered"])
        self.assertEqual(wrong_sub["status"], "needs_recheck")
        self.assertFalse(wrong_sub["mastered"])
        # Unaffected sec-2 remains mastered!
        self.assertTrue(wrong_sub["section_mastery"][sec2]["mastered"])
        # Full history preserved (never deleted!)
        prog_after_wrong = engine.get_progress(session_id=sess_id)
        self.assertEqual(prog_after_wrong["assessment_attempts"], initial_attempts + 1)
        self.assertGreaterEqual(len(prog_after_wrong["recheck_history"]), 1)
        self.assertEqual(prog_after_wrong["recheck_history"][-1]["reason"], "counter_evidence")

        # Re-master target_cid cleanly
        q_fix = engine.ask_question(session_id=sess_id, section_id=sec1, concept_id=target_cid, check_kind="independent_application")
        engine.submit_answer(session_id=sess_id, question_id=q_fix["question"]["question_id"], answer=ans1)
        self.assertTrue(engine.get_progress(session_id=sess_id)["mastered"])

        # 2) Outline revision editing sec-1 invalidates sec-1 mastery & reading, leaving sec-2 intact
        edited = engine.edit_outline(
            session_id=sess_id,
            rename={sec1: "Fencing Tokens (Revised Scope)"},
        )
        self.assertEqual(edited["outline_revision"], 2)
        self.assertEqual(edited["affected_section_ids"], [sec1])
        self.assertEqual(edited["status"], "needs_recheck")
        self.assertFalse(edited["mastered"])
        self.assertFalse(edited["section_mastery"][sec1]["mastered"])
        self.assertEqual(edited["section_mastery"][sec1]["status"], "needs_recheck")
        self.assertTrue(edited["section_mastery"][sec2]["mastered"])
        prog_after_outline = engine.get_progress(session_id=sess_id)
        self.assertEqual(prog_after_outline["assessment_attempts"], initial_attempts + 2)
        self.assertEqual(len(prog_after_outline["read_history"]), 2)  # read history preserved!
        self.assertFalse(prog_after_outline["section_reading"][sec1]["read"])
        self.assertTrue(prog_after_outline["section_reading"][sec2]["read"])

        # 3) Source material edit on disk changes material_hash and invalidates affected mastery
        # First open a question on sec-2 bound to old material_hash, then mutate the source file
        q_stale = engine.ask_question(session_id=sess_id, section_id=sec2, concept_id=b2["concept_ids"][0])
        self.article_path.write_text(ARTICLE_V2, encoding="utf-8")

        prog_after_mat = engine.get_progress(session_id=sess_id)
        self.assertNotEqual(prog_after_mat["material_hash"], original_hash)
        self.assertEqual(len(prog_after_mat["material_history"]), 1)
        self.assertEqual(prog_after_mat["material_history"][0]["old_material_hash"], original_hash)
        self.assertEqual(prog_after_mat["status"], "needs_recheck")
        self.assertFalse(prog_after_mat["mastered"])
        self.assertEqual(prog_after_mat["section_mastery"][sec2]["status"], "needs_recheck")
        # Full attempt history is strictly append-only!
        self.assertEqual(prog_after_mat["assessment_attempts"], initial_attempts + 2)

        # Answering the stale question bound to the superseded material_hash MUST NOT award mastery!
        stale_sub = engine.submit_answer(
            session_id=sess_id,
            question_id=q_stale["question"]["question_id"],
            answer=ans2,
        )
        self.assertTrue(stale_sub["stale_question"])
        self.assertFalse(stale_sub["evaluation"]["passed"])
        self.assertEqual(stale_sub["concept_mastery"]["status"], "needs_recheck")
        self.assertFalse(stale_sub["concept_mastery"]["mastered"])

    def test_stuck_pivot_w10_mode_policy_and_independent_application_check(self) -> None:
        engine = LearningEngine(self.state_root, allowed_roots=[self.docs_root])
        sess_id = "w09-stuck-pivot"
        created = engine.create_outline(session_id=sess_id, source_paths=[str(self.article_path)])
        sec1 = created["outline"]["sections"][0]["section_id"]
        built = engine.build_lesson(session_id=sess_id, section_id=sec1)
        c1, c2 = built["concept_ids"][0], built["concept_ids"][1]

        s3_turn_context = {
            "schema_version": "v17m-turn-context/1",
            "mode": "study",
            "origin": {
                "session_id": sess_id,
                "branch_path": "main",
                "message_id": "msg-10",
                "host_path": "/etc/passwd",  # must be stripped by W10 mode_policy
            },
            "objects": [
                {
                    "kind": "material",
                    "ref_id": "src-1",
                    "version": "1",
                    "checksum": created["material_hash"],
                    "title": "consensus_leasing.md",
                }
            ],
            "confirmed_state": {"section_id": sec1},
            "draft_state": None,
        }

        # --- Escalation ladder on concept 1: wrong -> hint -> wrong -> worked_example -> wrong -> walkthrough ---
        q1_res = engine.ask_question(
            session_id=sess_id,
            section_id=sec1,
            concept_id=c1,
            turn_context=s3_turn_context,
        )
        q1_id = q1_res["question"]["question_id"]
        self.assertEqual(q1_res["tutor_guidance"]["policy_schema_version"], w10_mode_policy.POLICY_SCHEMA_VERSION)
        self.assertEqual(q1_res["tutor_guidance"]["extra_llm_calls"], 0)
        self.assertEqual(q1_res["tutor_guidance"]["permissions_granted"], [])
        self.assertFalse(q1_res["tutor_guidance"]["spawns_mimi_air"])
        self.assertNotIn("host_path", q1_res["tutor_guidance"]["turn_context_summary"]["origin"])

        # Wrong #1 -> stuck_count=1 -> W10 hint_and_reframe -> tutor_stance="hint"
        w1 = engine.submit_answer(
            session_id=sess_id,
            question_id=q1_id,
            answer="Maybe it uses random timestamps to shuffle disks.",
            turn_context=s3_turn_context,
        )
        self.assertFalse(w1["evaluation"]["passed"])
        self.assertEqual(w1["concept_mastery"]["stuck_count"], 1)
        self.assertEqual(w1["tutor_stance"], "hint")
        self.assertEqual(w1["tutor_guidance"]["approach"], "hint_and_reframe")
        self.assertTrue(w1["tutor_guidance"]["hint"])
        self.assertTrue(w1["tutor_guidance"]["reframe"])
        self.assertTrue(w1["tutor_guidance"]["forbid_repeating_prior_question"])
        self.assertEqual(w1["tutor_guidance"]["extra_llm_calls"], 0)

        # Wrong #2 -> stuck_count=2 -> W10 explanation_and_worked_example -> tutor_stance="worked_example"
        w2 = engine.submit_answer(
            session_id=sess_id,
            question_id=q1_id,
            answer="Still guessing maybe round robin retries.",
            turn_context=s3_turn_context,
        )
        self.assertEqual(w2["concept_mastery"]["stuck_count"], 2)
        self.assertEqual(w2["tutor_stance"], "worked_example")
        self.assertEqual(w2["tutor_guidance"]["approach"], "explanation_and_worked_example")
        self.assertEqual(w2["tutor_guidance"]["max_questions_per_turn"], 0)
        self.assertTrue(w2["tutor_guidance"]["explanation"])
        self.assertTrue(w2["tutor_guidance"]["worked_example"])
        self.assertEqual(w2["tutor_guidance"]["next_step"], "independent_application")
        self.assertTrue(w2["concept_mastery"]["awaiting_independent_check"])

        # Wrong #3 -> stuck_count=3 -> W10 direct_answer_and_walkthrough
        w3 = engine.submit_answer(
            session_id=sess_id,
            question_id=q1_id,
            answer="I have no idea what happens next.",
            turn_context=s3_turn_context,
        )
        self.assertEqual(w3["concept_mastery"]["stuck_count"], 3)
        self.assertEqual(w3["tutor_stance"], "direct_answer_and_walkthrough")
        self.assertEqual(w3["tutor_guidance"]["approach"], "direct_answer_and_walkthrough")
        self.assertEqual(w3["tutor_guidance"]["max_questions_per_turn"], 0)
        self.assertTrue(w3["tutor_guidance"]["direct_answer"])
        self.assertIn("independent_application_check", w3["tutor_guidance"]["next_help_moves"])

        # Echoing the correct answer on the ALREADY-SCAFFOLDED q1 MUST NOT grant mastery!
        good_ans = (
            "A fencing token is a monotonically increasing integer issued by the lock service "
            "on every lease grant, and storage servers reject any write request carrying a stale fencing token."
        )
        echo_res = engine.submit_answer(session_id=sess_id, question_id=q1_id, answer=good_ans)
        self.assertTrue(echo_res["evaluation"]["passed"])
        self.assertFalse(echo_res["independent_check"])
        self.assertEqual(echo_res["concept_mastery"]["status"], "needs_independent_check")
        self.assertFalse(echo_res["concept_mastery"]["mastered"])

        # Asking next question automatically switches to a FRESH independent_application check!
        q2_res = engine.ask_question(session_id=sess_id, section_id=sec1, concept_id=c1)
        self.assertFalse(q2_res["question_suppressed"])
        self.assertEqual(q2_res["check_kind"], "independent_application")
        self.assertTrue(q2_res["independent_check"])
        q2_id = q2_res["question"]["question_id"]
        self.assertNotEqual(q2_id, q1_id)
        self.assertNotEqual(q2_res["question"]["prompt"], q1_res["question"]["prompt"])

        # Passing the fresh independent_application check earns mastery for concept 1 ONLY!
        indep_pass = engine.submit_answer(session_id=sess_id, question_id=q2_id, answer=good_ans)
        self.assertTrue(indep_pass["evaluation"]["passed"])
        self.assertTrue(indep_pass["independent_check"])
        self.assertEqual(indep_pass["concept_mastery"]["status"], "mastered")
        self.assertTrue(indep_pass["concept_mastery"]["mastered"])
        self.assertEqual(indep_pass["concept_mastery"]["stuck_count"], 0)
        self.assertFalse(indep_pass["concept_mastery"]["awaiting_independent_check"])
        self.assertFalse(indep_pass["mastered"])  # c2 and sec-2 still unverified!

        # --- Explicit "I don't understand" on concept 2 pivots immediately (even if answer mentions keywords!) ---
        q_c2 = engine.ask_question(session_id=sess_id, section_id=sec1, concept_id=c2)
        confused_sub = engine.submit_answer(
            session_id=sess_id,
            question_id=q_c2["question"]["question_id"],
            answer="I don't understand fencing token monotonically lease grant at all!",
        )
        self.assertFalse(confused_sub["evaluation"]["passed"])
        self.assertEqual(confused_sub["tutor_stance"], "worked_example")
        self.assertEqual(confused_sub["tutor_guidance"]["approach"], "explanation_and_worked_example")
        self.assertEqual(confused_sub["tutor_guidance"]["max_questions_per_turn"], 0)
        self.assertTrue(confused_sub["tutor_guidance"]["explanation"])
        self.assertTrue(confused_sub["tutor_guidance"]["worked_example"])
        self.assertTrue(confused_sub["concept_mastery"]["awaiting_independent_check"])

        # Calling ask_question with Chinese confusion cue suppresses quizzing instead of looping!
        suppressed = engine.ask_question(
            session_id=sess_id,
            section_id=sec1,
            concept_id=c2,
            user_message="我不懂，能直接举例讲吗？",
        )
        self.assertTrue(suppressed["question_suppressed"])
        self.assertIsNone(suppressed["question"])
        self.assertEqual(suppressed["tutor_guidance"]["max_questions_per_turn"], 0)
        self.assertTrue(suppressed["tutor_guidance"]["worked_example"])

        # Pushback cue acknowledges and pivots cleanly
        pushed = engine.ask_question(
            session_id=sess_id,
            section_id=sec1,
            concept_id=c2,
            user_message="I don't accept this format, stop asking.",
        )
        self.assertTrue(pushed["question_suppressed"])
        self.assertEqual(pushed["tutor_stance"], "acknowledge_and_pivot")
        self.assertEqual(pushed["tutor_guidance"]["max_questions_per_turn"], 0)

    def test_restart_persistence_over_real_stdio_mcp_preserves_concepts_and_stuck_state(self) -> None:
        authority, host_ref = _make_authority()
        sess_id = "w09-restart-mcp"

        # Phase 1: Create outline, build lesson (unread), confirm read, master c1, stall on c2
        mgr1 = CanonicalMcpManager()
        try:
            wf1 = mount_learning_mcp_session(
                manager=mgr1,
                authority=authority,
                host_ref=host_ref,
                state_root=self.state_root,
                allowed_roots=[self.docs_root],
                installation_id="inst-w09-restart",
            )
            created, _, _ = wf1.call_tool(
                "learning_create_outline",
                {"session_id": sess_id, "source_paths": [str(self.article_path)]},
            )
            sec1 = created["outline"]["sections"][0]["section_id"]
            b1, _, _ = wf1.call_tool("learning_build_lesson", {"session_id": sess_id, "section_id": sec1})
            self.assertFalse(b1["read"])
            c1, c2 = b1["concept_ids"][0], b1["concept_ids"][1]

            q1, _, _ = wf1.call_tool(
                "learning_ask_question",
                {"session_id": sess_id, "section_id": sec1, "concept_id": c1},
            )
            good_ans = (
                "A fencing token is a monotonically increasing integer issued by the lock service "
                "on every lease grant, and storage servers reject stale fencing tokens."
            )
            sub1, _, _ = wf1.call_tool(
                "learning_submit_answer",
                {"session_id": sess_id, "question_id": q1["question"]["question_id"], "answer": good_ans},
            )
            self.assertEqual(sub1["concept_mastery"]["status"], "mastered")
            self.assertFalse(sub1["mastered"])

            q2, _, _ = wf1.call_tool(
                "learning_ask_question",
                {"session_id": sess_id, "section_id": sec1, "concept_id": c2},
            )
            stuck2, _, _ = wf1.call_tool(
                "learning_submit_answer",
                {
                    "session_id": sess_id,
                    "question_id": q2["question"]["question_id"],
                    "answer": "I don't understand this concept, please explain with an example.",
                },
            )
            self.assertEqual(stuck2["tutor_stance"], "worked_example")
            self.assertTrue(stuck2["concept_mastery"]["awaiting_independent_check"])
        finally:
            mgr1.dispose()

        # Phase 2: Fresh CanonicalMcpManager + fresh stdio MCP subprocess -> verify full state restored!
        mgr2 = CanonicalMcpManager()
        try:
            wf2 = mount_learning_mcp_session(
                manager=mgr2,
                authority=authority,
                host_ref=host_ref,
                state_root=self.state_root,
                allowed_roots=[self.docs_root],
                installation_id="inst-w09-restart",
            )
            prog, _, _ = wf2.call_tool("learning_get_progress", {"session_id": sess_id})
            self.assertEqual(prog["status"], "partial_mastery")
            self.assertFalse(prog["mastered"])
            self.assertFalse(prog["read_completed"])
            self.assertEqual(prog["concept_mastery"][c1]["status"], "mastered")
            self.assertTrue(prog["concept_mastery"][c1]["independent_check"])
            self.assertEqual(prog["concept_mastery"][c2]["stuck_count"], 1)
            self.assertTrue(prog["concept_mastery"][c2]["awaiting_independent_check"])
            self.assertEqual(prog["assessment_attempts"], 2)

            # Complete c2 via fresh independent_application check after restart
            q2_indep, _, _ = wf2.call_tool(
                "learning_ask_question",
                {"session_id": sess_id, "section_id": sec1, "concept_id": c2},
            )
            self.assertEqual(q2_indep["check_kind"], "independent_application")
            self.assertTrue(q2_indep["independent_check"])
            res2, _, _ = wf2.call_tool(
                "learning_submit_answer",
                {
                    "session_id": sess_id,
                    "question_id": q2_indep["question"]["question_id"],
                    "answer": good_ans,
                },
            )
            self.assertEqual(res2["concept_mastery"]["status"], "mastered")
            self.assertTrue(res2["section_mastery"][sec1]["mastered"])
            self.assertFalse(res2["mastered"])  # sec-2 still unverified
        finally:
            mgr2.dispose()

        _assert_no_sqlite_files(self.state_root)

    def test_http_openai_tutor_zero_extra_classifier_calls_and_fabricated_citation_rejection(self) -> None:
        _MockLiveTutorHandler.hits = []
        _MockLiveTutorHandler.fabricate_citation = False
        server = ThreadingHTTPServer(("127.0.0.1", 0), _MockLiveTutorHandler)
        port = server.server_address[1]
        thr = threading.Thread(target=server.serve_forever, daemon=True)
        thr.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)

        endpoint = f"http://127.0.0.1:{port}/v1/chat/completions"
        authority, host_ref = _make_authority()
        sess_id = "w09-http-live"

        mgr = CanonicalMcpManager()
        try:
            wf = mount_learning_mcp_session(
                manager=mgr,
                authority=authority,
                host_ref=host_ref,
                state_root=self.state_root,
                allowed_roots=[self.docs_root],
                installation_id="inst-w09-live",
                tutor_endpoint_url=endpoint,
                tutor_model="mgrs-tutor-w09-requested",
                tutor_api_key="live-secret-key-must-never-persist-987654321",
            )
            out_res, _, _ = wf.call_tool(
                "learning_create_outline",
                {"session_id": sess_id, "source_paths": [str(self.article_path)]},
            )
            self.assertEqual(len(_MockLiveTutorHandler.hits), 1)
            self.assertEqual(out_res["tutor_metadata"]["mode"], "live_model")
            self.assertTrue(out_res["tutor_metadata"]["live_model_verified"])
            self.assertEqual(out_res["tutor_metadata"]["observed_model"], "mgrs-tutor-observed-w09")

            # Build lesson without mark_read -> read=False, 1 HTTP call
            sec1 = out_res["outline"]["sections"][0]["section_id"]
            b1, _, _ = wf.call_tool("learning_build_lesson", {"session_id": sess_id, "section_id": sec1})
            self.assertEqual(len(_MockLiveTutorHandler.hits), 2)
            self.assertFalse(b1["read"])
            self.assertEqual(b1["status"], "lesson_built")

            # Ask question -> 1 HTTP call (zero extra classifier calls)
            q1, _, _ = wf.call_tool("learning_ask_question", {"session_id": sess_id, "section_id": sec1})
            self.assertEqual(len(_MockLiveTutorHandler.hits), 3)

            # Confused submission -> 1 evaluate HTTP call, ZERO extra classifier calls, W10 pivots to worked_example
            sub_conf, _, _ = wf.call_tool(
                "learning_submit_answer",
                {
                    "session_id": sess_id,
                    "question_id": q1["question"]["question_id"],
                    "answer": "I don't understand fencing tokens.",
                },
            )
            self.assertEqual(len(_MockLiveTutorHandler.hits), 4)
            self.assertFalse(sub_conf["evaluation"]["passed"])
            self.assertEqual(sub_conf["tutor_stance"], "worked_example")
            self.assertEqual(sub_conf["tutor_guidance"]["extra_llm_calls"], 0)

            # Fresh independent check + pass -> concept 1 mastered, session still partial_mastery
            q1_indep, _, _ = wf.call_tool("learning_ask_question", {"session_id": sess_id, "section_id": sec1})
            self.assertEqual(len(_MockLiveTutorHandler.hits), 5)
            self.assertEqual(q1_indep["check_kind"], "independent_application")
            sub_ok, _, _ = wf.call_tool(
                "learning_submit_answer",
                {
                    "session_id": sess_id,
                    "question_id": q1_indep["question"]["question_id"],
                    "answer": "Monotonic fencing tokens let storage reject stale writes.",
                },
            )
            self.assertEqual(len(_MockLiveTutorHandler.hits), 6)
            self.assertEqual(sub_ok["concept_mastery"]["status"], "mastered")
            self.assertFalse(sub_ok["mastered"])
            self.assertEqual(sub_ok["status"], "partial_mastery")

            # Verify API key was NEVER persisted to disk
            layout = PluginStoreLayout(self.state_root)
            disk_text = (layout.domain_dir_for(LEARNING_PLUGIN_ID) / "sessions" / f"{sess_id}.json").read_text("utf-8")
            self.assertNotIn("live-secret-key-must-never-persist-987654321", disk_text)
        finally:
            mgr.dispose()

        # Fabricated citation fails closed with E_BAD_MANIFEST
        _MockLiveTutorHandler.fabricate_citation = True
        doc = SourceDocument(
            source_id="src-1",
            path=str(self.article_path),
            name=self.article_path.name,
            sha256="a" * 64,
            lines=tuple(ARTICLE_V1.splitlines()),
        )
        backend = OpenAICompatibleTutorBackend(endpoint_url=endpoint, model="mgrs-tutor-w09-requested")
        with self.assertRaises(PluginContractError) as err_ctx:
            backend.build_lesson([doc], {"section_id": "s1", "title": "Fencing", "source_id": "src-1", "line_start": 3, "line_end": 5})
        self.assertEqual(err_ctx.exception.code, "E_BAD_MANIFEST")

    def test_legacy_v17p_session_json_hydrates_cleanly(self) -> None:
        engine = LearningEngine(self.state_root, allowed_roots=[self.docs_root])
        legacy_payload = {
            "schema_version": "v17p-learning-session/1",
            "plugin_id": LEARNING_PLUGIN_ID,
            "version": "1.0.0",
            "session_id": "legacy-v17p-01",
            "status": "read",
            "read_completed": True,
            "mastered": False,
            "mastered_at": None,
            "created_at": "2026-11-26T00:00:00Z",
            "updated_at": "2026-11-26T00:00:00Z",
            "tutor_metadata": {"mode": "local_fixture", "live_model_verified": False},
            "source_files": [
                {
                    "source_id": "src-1",
                    "path": str(self.article_path),
                    "name": self.article_path.name,
                    "sha256": engine._load_authorized_documents([str(self.article_path)])[0].sha256,
                    "line_count": len(ARTICLE_V1.splitlines()),
                }
            ],
            "outline_revision": 1,
            "outline": {
                "title": "Legacy Course",
                "sections": [
                    {
                        "section_id": "sec-1",
                        "title": "Fencing Tokens",
                        "source_id": "src-1",
                        "source_name": self.article_path.name,
                        "line_start": 3,
                        "line_end": 5,
                        "summary": "Fencing summary",
                        "key_terms": ["fencing", "token"],
                    }
                ],
            },
            "lessons": {"sec-1": {"section_id": "sec-1", "title": "Fencing Tokens", "citations": []}},
            "active_section_id": "sec-1",
            "active_question": None,
            "assessment_history": [],
        }
        engine.store.write_json(legacy_payload, "sessions", "legacy-v17p-01.json")
        prog = engine.get_progress(session_id="legacy-v17p-01")
        self.assertEqual(prog["status"], "read")
        self.assertTrue(prog["read_completed"])
        self.assertFalse(prog["mastered"])
        self.assertTrue(prog["material_hash"].startswith("sha256:"))
        self.assertGreaterEqual(len(prog["concept_mastery"]), 2)


if __name__ == "__main__":
    unittest.main()
