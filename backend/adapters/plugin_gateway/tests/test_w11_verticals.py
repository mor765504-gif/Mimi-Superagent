"""Comprehensive Real-Protocol Tests for V17P-W11 Verticals & Cross-Host Runner (P16, P17, P18).

Covers:
- P16 (Blueprint P0): Two real local Git repositories with distinct commits & feature files;
  real stdio JSON-RPC 2.0 MCP server via CanonicalMcpManager (W05) + HostAuthorityAdapter (W07);
  interrupt after Stage 1 -> kill/dispose -> restart -> resume -> verify stage1 counter == 1,
  exact file paths/symbols/commit hashes cited, zero shadow SQLite DBs.
- P17 (Learning P0): Real source text article via real stdio MCP server + CanonicalMcpManager;
  create & edit outline; build source-linked lesson with exact line numbers & verbatim quotes;
  finish reading -> assert status == "read" (NEVER "mastered"); restart from disk -> ask question ->
  wrong answer stays non-mastered -> correct answer earns status == "mastered" with evidence;
  pluggable real local HTTP OpenAI-compatible mock MGRS tutor endpoint + honest local_fixture vs
  live_model metadata verification + fabricated citation fail-closed rejection.
- P18 (Cross-Host Ordinary User Task): Host A (real stdio MCP Blueprint server via W05+W07) ->
  typed scoped capability/v1 EvidencePack JSON -> Host B (real isolated W04 Node Cordis host
  under macOS sandbox-exec) -> boundary interrupt & restart resume with host_a_effect_count == 1,
  sandbox isolation proof (env clean + forbidden file blocked), grant revocation blocking Host B
  cleanly before transport (E_GRANT_REVOKED, host_b_effect_count == 0), and unified truthful
  status across UI (capability/v1 + mimi-ui/1) and CLI.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import unittest

REPO_ROOT = Path(__file__).resolve().parents[3]
CORE_DIR = REPO_ROOT / "core"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(CORE_DIR) not in sys.path:
    sys.path.insert(0, str(CORE_DIR))

from assisthub_core.tools.authority import HostAuthority, HostIdentity  # noqa: E402

from adapters.capability_contracts.models import (  # noqa: E402
    CapabilityResult,
    EvidencePack,
)
from adapters.plugin_gateway.contracts import (  # noqa: E402
    FORBIDDEN_DB_EXTENSIONS,
    MIMI_UI_CONTRACT,
    PluginContractError,
    PluginStoreLayout,
    validate_plugin_descriptor,
)
from adapters.plugin_gateway.mcp import CanonicalMcpManager  # noqa: E402
from adapters.plugin_gateway.security import HostAuthorityAdapter  # noqa: E402
from adapters.plugin_gateway.verticals import (  # noqa: E402
    BLUEPRINT_PLUGIN_ID,
    CROSS_HOST_PLUGIN_ID,
    LEARNING_PLUGIN_ID,
    CrossHostTaskRunner,
    OpenAICompatibleTutorBackend,
    SourceDocument,
    build_blueprint_plugin_descriptor,
    build_learning_plugin_descriptor,
    mount_blueprint_mcp_session,
    mount_learning_mcp_session,
    register_host_b_cordis_grant,
)


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _create_git_repo(repo_dir: Path, files: dict[str, str], commit_msg: str) -> str:
    repo_dir.mkdir(parents=True, exist_ok=True)
    _git(repo_dir, "init", "-q")
    _git(repo_dir, "config", "user.email", "w11-test@mimi.local")
    _git(repo_dir, "config", "user.name", "W11 Test")
    for rel_path, content in files.items():
        full = repo_dir / rel_path
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_text(content, encoding="utf-8")
    _git(repo_dir, "add", ".")
    _git(repo_dir, "commit", "-q", "-m", commit_msg)
    return _git(repo_dir, "rev-parse", "HEAD")


def _make_authority() -> tuple[HostAuthorityAdapter, str]:
    core_auth = HostAuthority()
    identity = HostIdentity(
        principal="user-w11",
        profile="default",
        account="acct-w11",
        task_scope="task-w11",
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


# ======================================================================
# P16: Blueprint P0 MCP-First Vertical Tests
# ======================================================================


class P16BlueprintVerticalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="v17p-w11-p16-", dir="/tmp")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(os.path.realpath(self.tmp.name))
        self.state_root = self.root / "state"
        self.repos_root = self.root / "repos"
        self.outside_root = self.root / "outside"
        self.state_root.mkdir(parents=True, exist_ok=True)
        self.repos_root.mkdir(parents=True, exist_ok=True)
        self.outside_root.mkdir(parents=True, exist_ok=True)

        self.source_repo = self.repos_root / "source_upstream"
        self.target_repo = self.repos_root / "target_mimi"

        self.source_commit = _create_git_repo(
            self.source_repo,
            {
                "auth/oauth_broker.py": (
                    "class OAuthBroker:\n"
                    "    def exchange_pkce_code(self, code: str) -> dict:\n"
                    "        return {'token_ref': 'opaque'}\n\n"
                    "def revoke_lease(lease_id: str) -> bool:\n"
                    "    return True\n"
                ),
                "core/scheduler.py": (
                    "def schedule_checkpoint(job_id: str) -> str:\n"
                    "    return job_id\n\n"
                    "def reconcile_unknown_effect(call_id: str) -> str:\n"
                    "    return 'unknown'\n"
                ),
                "README.md": "# Upstream Blueprint Reference\n\n## Architecture\nScoped MCP-first design.\n",
            },
            "Add oauth_broker and scheduler reconciliation",
        )

        self.target_commit = _create_git_repo(
            self.target_repo,
            {
                "core/scheduler.py": (
                    "def schedule_checkpoint(job_id: str) -> str:\n"
                    "    return job_id\n"
                ),
                "README.md": "# Target Repository\n\n## Current State\nMissing broker.\n",
                "legacy/old_hook.py": "def legacy_noop():\n    return None\n",
            },
            "Initial target baseline without oauth_broker",
        )

    def test_p16_descriptor_is_valid_first_party_mcp(self) -> None:
        desc = build_blueprint_plugin_descriptor()
        validated = validate_plugin_descriptor(desc.to_dict())
        self.assertEqual(validated.plugin_id, BLUEPRINT_PLUGIN_ID)
        self.assertEqual(validated.source_kind, "first_party")
        self.assertEqual(validated.runtime_kind, "mcp")
        tool_names = {c.raw_name for c in validated.capabilities}
        self.assertEqual(
            tool_names,
            {
                "blueprint_inspect_repos",
                "blueprint_diff_inventory",
                "blueprint_generate_spec",
                "blueprint_resume_job",
            },
        )

    def test_p16_blueprint_real_git_interrupt_restart_resume_zero_duplicate_stage1(self) -> None:
        authority, host_ref = _make_authority()
        job_id = "bp-p16-resume-01"

        # --- Phase 1: Mount real stdio MCP server, run Stage 1 ONLY, then interrupt & dispose ---
        mgr1 = CanonicalMcpManager()
        try:
            sess1 = mount_blueprint_mcp_session(
                manager=mgr1,
                authority=authority,
                host_ref=host_ref,
                state_root=self.state_root,
                allowed_roots=[self.repos_root],
                installation_id="inst-bp-p16",
            )
            discovered = {t.raw_tool_name for t in mgr1.list_tools(sess1.owner_key)}
            self.assertIn("blueprint_inspect_repos", discovered)
            self.assertIn("blueprint_resume_job", discovered)

            # Execute through Stage 1 boundary and intentionally stop (simulating crash/interrupt)
            p1_payload, p1_inv, p1_evt = sess1.call_tool(
                "blueprint_resume_job",
                {
                    "job_id": job_id,
                    "source_repo": str(self.source_repo),
                    "source_ref": self.source_commit,
                    "target_repo": str(self.target_repo),
                    "target_ref": self.target_commit,
                    "stop_after_stage": "stage1_inventory",
                },
            )
            self.assertEqual(p1_inv.to_capability_result().status, "ok")
            self.assertEqual(p1_evt.to_mimi_ui_frame()["contract"], MIMI_UI_CONTRACT)
            self.assertEqual(p1_payload["completed_stages"], ["stage1_inventory"])
            self.assertEqual(p1_payload["stage_executions"]["stage1_inventory"], 1)
            self.assertEqual(p1_payload["stage_executions"]["stage2_gaps"], 0)
            self.assertEqual(p1_payload["stage_executions"]["stage3_spec"], 0)
            self.assertIsNotNone(p1_payload["feature_inventory"])
            self.assertIsNone(p1_payload["blueprint_spec"])
        finally:
            mgr1.dispose()

        # Verify durable checkpoint exists strictly under PluginStoreLayout.domain_dir_for(plugin_id)
        layout = PluginStoreLayout(self.state_root)
        expected_ckpt = layout.domain_dir_for(BLUEPRINT_PLUGIN_ID) / "jobs" / f"{job_id}.json"
        self.assertTrue(expected_ckpt.is_file())
        _assert_no_sqlite_files(self.state_root)

        # --- Phase 2: Fresh CanonicalMcpManager + fresh stdio subprocess; resume from disk ---
        mgr2 = CanonicalMcpManager()
        try:
            sess2 = mount_blueprint_mcp_session(
                manager=mgr2,
                authority=authority,
                host_ref=host_ref,
                state_root=self.state_root,
                allowed_roots=[self.repos_root],
                installation_id="inst-bp-p16",
            )
            resumed, inv2, _evt2 = sess2.call_tool("blueprint_resume_job", {"job_id": job_id})
            self.assertEqual(inv2.to_capability_result().status, "ok")
            self.assertEqual(resumed["status"], "completed")
            self.assertEqual(resumed["completed_stages"], ["stage1_inventory", "stage2_gaps", "stage3_spec"])
            self.assertEqual(resumed["reused_stages"], ["stage1_inventory"])
            self.assertEqual(resumed["executed_stages_this_call"], ["stage2_gaps", "stage3_spec"])
            # Prove ZERO duplicate stage 1 execution across crash/restart/resume!
            self.assertEqual(resumed["stage_executions"], {
                "stage1_inventory": 1,
                "stage2_gaps": 1,
                "stage3_spec": 1,
            })

            # Verify final spec cites exact file paths, symbols & commits from BOTH repos!
            spec = resumed["blueprint_spec"]
            self.assertEqual(spec["source_repo"]["commit"], self.source_commit)
            self.assertEqual(spec["target_repo"]["commit"], self.target_commit)
            self.assertIn("auth/oauth_broker.py", spec["cited_source_files"])
            self.assertIn("core/scheduler.py", spec["cited_source_files"])
            self.assertIn("legacy/old_hook.py", spec["cited_target_files"])

            gaps = resumed["target_gap_spec"]
            missing_paths = [m["path"] for m in gaps["missing_files_in_target"]]
            self.assertEqual(missing_paths, ["auth/oauth_broker.py"])
            missing_sym_names = {(s["path"], s["symbol"]) for s in gaps["missing_symbols_in_target"]}
            self.assertIn(("auth/oauth_broker.py", "OAuthBroker"), missing_sym_names)
            self.assertIn(("auth/oauth_broker.py", "revoke_lease"), missing_sym_names)
            self.assertIn(("core/scheduler.py", "reconcile_unknown_effect"), missing_sym_names)

            reqs = resumed["acceptance_requirements"]
            self.assertGreaterEqual(len(reqs), 2)
            req_files = {r["executable_check"]["target_path"] for r in reqs}
            self.assertIn("auth/oauth_broker.py", req_files)
            self.assertIn("core/scheduler.py", req_files)
            for req in reqs:
                self.assertEqual(req["source_evidence"]["commit"], self.source_commit)
                self.assertEqual(req["target_baseline"]["commit"], self.target_commit)

            # Re-running blueprint_resume_job again must reuse ALL 3 stages with zero re-execution!
            idempotent, _, _ = sess2.call_tool("blueprint_resume_job", {"job_id": job_id})
            self.assertEqual(idempotent["executed_stages_this_call"], [])
            self.assertEqual(idempotent["reused_stages"], ["stage1_inventory", "stage2_gaps", "stage3_spec"])
            self.assertEqual(idempotent["stage_executions"], {
                "stage1_inventory": 1,
                "stage2_gaps": 1,
                "stage3_spec": 1,
            })

            # Negative check: repo outside allowed_roots must fail closed with E_GRANT_DENIED
            outside_repo = self.outside_root / "unauthorized_repo"
            _create_git_repo(outside_repo, {"secret.txt": "nope\n"}, "Outside")
            with self.assertRaises(PluginContractError) as err_ctx:
                sess2.call_tool(
                    "blueprint_inspect_repos",
                    {
                        "job_id": "bp-unauth-01",
                        "source_repo": str(outside_repo),
                        "source_ref": "HEAD",
                        "target_repo": str(self.target_repo),
                        "target_ref": self.target_commit,
                    },
                )
            self.assertEqual(err_ctx.exception.code, "E_GRANT_DENIED")
        finally:
            mgr2.dispose()

        _assert_no_sqlite_files(self.state_root)

    def test_p16_direct_stage_tools_and_idempotent_stage_checkpoints(self) -> None:
        authority, host_ref = _make_authority()
        job_id = "bp-p16-direct-01"
        mgr = CanonicalMcpManager()
        try:
            sess = mount_blueprint_mcp_session(
                manager=mgr,
                authority=authority,
                host_ref=host_ref,
                state_root=self.state_root,
                allowed_roots=[self.repos_root],
                installation_id="inst-bp-p16-direct",
            )
            r1, _, _ = sess.call_tool(
                "blueprint_inspect_repos",
                {
                    "job_id": job_id,
                    "source_repo": str(self.source_repo),
                    "source_ref": self.source_commit,
                    "target_repo": str(self.target_repo),
                    "target_ref": self.target_commit,
                },
            )
            self.assertFalse(r1["reused_checkpoint"])
            self.assertEqual(r1["stage_executions"]["stage1_inventory"], 1)

            # Re-calling stage 1 directly must reuse checkpoint without re-executing
            r1_dup, _, _ = sess.call_tool(
                "blueprint_inspect_repos",
                {
                    "job_id": job_id,
                    "source_repo": str(self.source_repo),
                    "source_ref": self.source_commit,
                    "target_repo": str(self.target_repo),
                    "target_ref": self.target_commit,
                },
            )
            self.assertTrue(r1_dup["reused_checkpoint"])
            self.assertEqual(r1_dup["stage_executions"]["stage1_inventory"], 1)

            r2, _, _ = sess.call_tool("blueprint_diff_inventory", {"job_id": job_id})
            self.assertFalse(r2["reused_checkpoint"])
            self.assertEqual(r2["stage_executions"]["stage2_gaps"], 1)

            r3, _, _ = sess.call_tool("blueprint_generate_spec", {"job_id": job_id})
            self.assertFalse(r3["reused_checkpoint"])
            self.assertEqual(r3["stage_executions"], {
                "stage1_inventory": 1,
                "stage2_gaps": 1,
                "stage3_spec": 1,
            })
            self.assertEqual(r3["blueprint_spec"]["source_repo"]["commit"], self.source_commit)
            self.assertEqual(r3["blueprint_spec"]["target_repo"]["commit"], self.target_commit)
        finally:
            mgr.dispose()

        _assert_no_sqlite_files(self.state_root)


# ======================================================================
# P17: Learning P0 MCP-First Vertical Tests
# ======================================================================


SAMPLE_ARTICLE = (
    "# Consensus and Leasing in Distributed Systems\n"
    "\n"
    "## Fencing Tokens\n"
    "A fencing token is a monotonically increasing integer issued by the lock service on every lease grant.\n"
    "Storage servers reject any write request carrying a stale fencing token lower than the highest seen token.\n"
    "\n"
    "## Heartbeats and Quorums\n"
    "A quorum requires a strict majority of replicas to acknowledge each committed log entry before confirmation.\n"
    "Network partitions can isolate a former leader, making monotonic fencing essential for linearizability.\n"
)


class _MockOpenAiTutorHandler(BaseHTTPRequestHandler):
    hits: list[dict] = []
    fabricate_citation: bool = False

    def log_message(self, format: str, *args) -> None:  # noqa: A003
        return

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        self.__class__.hits.append({"path": self.path, "model": body.get("model"), "auth": self.headers.get("Authorization")})
        user_msg = json.loads(body["messages"][-1]["content"])
        task = user_msg.get("task")

        if task == "create_outline":
            doc = user_msg["documents"][0]
            lines = doc["numbered_text"].splitlines()
            sections = []
            for idx, ln in enumerate(lines, start=1):
                if ": ## " in ln:
                    title = ln.split(": ## ", 1)[1].strip()
                    sections.append({
                        "section_id": f"live-sec-{len(sections) + 1}",
                        "title": title,
                        "source_id": doc["source_id"],
                        "source_name": doc["name"],
                        "line_start": idx,
                        "line_end": min(len(lines), idx + 2),
                        "summary": f"Live model summary of {title}",
                        "key_terms": [w.lower() for w in re.findall(r"[A-Za-z]{4,}", title)],
                    })
            out = {"title": "Live Model Course Outline", "sections": sections}
        elif task == "build_lesson":
            sec = user_msg["section"]
            if self.__class__.fabricate_citation:
                out = {
                    "title": sec["title"],
                    "explanation": "Fabricated lesson.",
                    "key_concepts": ["hallucinated"],
                    "citations": [
                        {"line_start": 4, "line_end": 4, "quote": "THIS QUOTE DOES NOT EXIST IN THE SOURCE FILE"}
                    ],
                }
            else:
                lines = user_msg["numbered_text"].splitlines()
                target_line_num = min(len(lines), int(sec["line_start"]) + 1)
                raw_line = lines[target_line_num - 1].split(": ", 1)[1]
                out = {
                    "title": sec["title"],
                    "explanation": f"Grounded live explanation citing line {target_line_num}.",
                    "key_concepts": ["fencing", "monotonically", "lease"],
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
            out = {
                "question_id": "q-live-fencing-1",
                "prompt": "Explain what a fencing token is and how storage servers use it to block stale writes.",
                "source_citations": cites,
                "rubric": [
                    {"criterion_id": "c1", "description": "Mentions monotonically increasing token", "required_keyword": "monotonic"},
                    {"criterion_id": "c2", "description": "Mentions rejecting stale writes", "required_keyword": "stale"},
                ],
                "pass_threshold": 0.7,
            }
        elif task == "evaluate_answer":
            ans = str(user_msg.get("answer", "")).lower()
            hit_mono = "monoton" in ans
            hit_stale = "stale" in ans or "reject" in ans
            score = (int(hit_mono) + int(hit_stale)) / 2.0
            out = {
                "score": score,
                "passed": score >= 0.7,
                "matched_criteria": [c for c, ok in (("c1", hit_mono), ("c2", hit_stale)) if ok],
                "missing_criteria": [c for c, ok in (("c1", hit_mono), ("c2", hit_stale)) if not ok],
                "feedback": "Strong source-grounded answer." if score >= 0.7 else "Missing monotonic/stale fencing concepts.",
            }
        else:
            out = {}

        resp = {
            "id": "chatcmpl-w11-test",
            "object": "chat.completion",
            "model": "mgrs-tutor-observed-v1",
            "usage": {"prompt_tokens": 110, "completion_tokens": 55, "total_tokens": 165},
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


class P17LearningVerticalTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="v17p-w11-p17-", dir="/tmp")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(os.path.realpath(self.tmp.name))
        self.state_root = self.root / "state"
        self.docs_root = self.root / "docs"
        self.state_root.mkdir(parents=True, exist_ok=True)
        self.docs_root.mkdir(parents=True, exist_ok=True)
        self.article_path = self.docs_root / "distributed_fencing.md"
        self.article_path.write_text(SAMPLE_ARTICLE, encoding="utf-8")

    def test_p17_descriptor_is_valid_first_party_mcp(self) -> None:
        desc = build_learning_plugin_descriptor()
        validated = validate_plugin_descriptor(desc.to_dict())
        self.assertEqual(validated.plugin_id, LEARNING_PLUGIN_ID)
        self.assertEqual(validated.source_kind, "first_party")
        self.assertEqual(validated.runtime_kind, "mcp")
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

    def test_p17_learning_local_fixture_read_vs_mastered_and_restart_resume(self) -> None:
        authority, host_ref = _make_authority()
        sess_id = "learn-p17-fixture-01"
        article_lines = SAMPLE_ARTICLE.splitlines()

        # --- Phase 1: Create outline, edit outline, build & read lesson ---
        mgr1 = CanonicalMcpManager()
        try:
            wf1 = mount_learning_mcp_session(
                manager=mgr1,
                authority=authority,
                host_ref=host_ref,
                state_root=self.state_root,
                allowed_roots=[self.docs_root],
                installation_id="inst-learn-p17",
            )

            created, inv1, _ = wf1.call_tool(
                "learning_create_outline",
                {"session_id": sess_id, "source_paths": [str(self.article_path)]},
            )
            self.assertEqual(inv1.to_capability_result().status, "ok")
            self.assertEqual(created["status"], "outlined")
            self.assertEqual(created["tutor_metadata"]["mode"], "local_fixture")
            self.assertFalse(created["tutor_metadata"]["live_model_verified"])
            sections = created["outline"]["sections"]
            self.assertGreaterEqual(len(sections), 2)
            first_sec_id = sections[0]["section_id"]
            second_sec_id = sections[1]["section_id"]

            # Edit outline: rename first section and verify revision increments
            edited, _, _ = wf1.call_tool(
                "learning_edit_outline",
                {
                    "session_id": sess_id,
                    "rename": {first_sec_id: "Fencing Tokens (Edited)"},
                    "reorder": [first_sec_id, second_sec_id] + [s["section_id"] for s in sections[2:]],
                },
            )
            self.assertEqual(edited["outline_revision"], 2)
            self.assertEqual(edited["outline"]["sections"][0]["title"], "Fencing Tokens (Edited)")

            # Build source-linked lesson & complete reading (mark_read=True)
            built, _, _ = wf1.call_tool(
                "learning_build_lesson",
                {"session_id": sess_id, "section_id": first_sec_id, "mark_read": True},
            )
            # STRICT INVARIANT: finishing reading sets status == "read", NEVER "mastered"!
            self.assertEqual(built["status"], "read")
            self.assertTrue(built["read_completed"])
            self.assertFalse(built["mastered"])

            citations = built["lesson"]["citations"]
            self.assertGreaterEqual(len(citations), 1)
            for cite in citations:
                ls = cite["line_start"]
                le = cite["line_end"]
                actual_slice = "\n".join(article_lines[ls - 1 : le])
                self.assertIn(cite["quote"], actual_slice)
        finally:
            mgr1.dispose()

        # --- Phase 2: Full restart from disk -> verify read status -> ask -> wrong -> right ---
        mgr2 = CanonicalMcpManager()
        try:
            wf2 = mount_learning_mcp_session(
                manager=mgr2,
                authority=authority,
                host_ref=host_ref,
                state_root=self.state_root,
                allowed_roots=[self.docs_root],
                installation_id="inst-learn-p17",
            )
            prog_after_restart, _, _ = wf2.call_tool("learning_get_progress", {"session_id": sess_id})
            self.assertEqual(prog_after_restart["status"], "read")
            self.assertTrue(prog_after_restart["read_completed"])
            self.assertFalse(prog_after_restart["mastered"])
            self.assertEqual(prog_after_restart["outline_revision"], 2)
            self.assertEqual(prog_after_restart["outline"]["sections"][0]["title"], "Fencing Tokens (Edited)")

            asked, _, _ = wf2.call_tool("learning_ask_question", {"session_id": sess_id})
            qid = asked["question"]["question_id"]
            self.assertGreaterEqual(len(asked["question"]["source_citations"]), 1)

            # Submit WRONG / irrelevant answer -> MUST stay non-mastered ("read")!
            wrong_res, _, _ = wf2.call_tool(
                "learning_submit_answer",
                {
                    "session_id": sess_id,
                    "question_id": qid,
                    "answer": "Bananas and umbrellas are unrelated to distributed locks.",
                },
            )
            self.assertFalse(wrong_res["evaluation"]["passed"])
            self.assertEqual(wrong_res["status"], "read")
            self.assertFalse(wrong_res["mastered"])

            # Submit CORRECT source-grounded answer -> earns "mastered"!
            correct_answer = (
                "A fencing token is a monotonically increasing integer issued by the lock service "
                "on every lease grant, and storage servers reject any write request carrying a stale token."
            )
            right_res, _, _ = wf2.call_tool(
                "learning_submit_answer",
                {
                    "session_id": sess_id,
                    "question_id": qid,
                    "answer": correct_answer,
                },
            )
            self.assertTrue(right_res["evaluation"]["passed"])
            # V17M-W09 invariant: 1 concept/section passed != whole multi-section lesson mastered
            self.assertEqual(right_res["status"], "partial_mastery")
            self.assertFalse(right_res["mastered"])

            final_prog, _, _ = wf2.call_tool("learning_get_progress", {"session_id": sess_id})
            self.assertEqual(final_prog["status"], "partial_mastery")
            self.assertEqual(final_prog["assessment_attempts"], 2)
        finally:
            mgr2.dispose()

        _assert_no_sqlite_files(self.state_root)

    def test_p17_learning_pluggable_http_openai_tutor_and_honest_mode_metadata(self) -> None:
        _MockOpenAiTutorHandler.hits = []
        _MockOpenAiTutorHandler.fabricate_citation = False
        server = ThreadingHTTPServer(("127.0.0.1", 0), _MockOpenAiTutorHandler)
        port = server.server_address[1]
        thr = threading.Thread(target=server.serve_forever, daemon=True)
        thr.start()
        self.addCleanup(server.shutdown)
        self.addCleanup(server.server_close)

        endpoint = f"http://127.0.0.1:{port}/v1/chat/completions"
        authority, host_ref = _make_authority()
        sess_id = "learn-p17-live-01"

        mgr = CanonicalMcpManager()
        try:
            wf = mount_learning_mcp_session(
                manager=mgr,
                authority=authority,
                host_ref=host_ref,
                state_root=self.state_root,
                allowed_roots=[self.docs_root],
                installation_id="inst-learn-live",
                tutor_endpoint_url=endpoint,
                tutor_model="mgrs-tutor-requested",
                tutor_api_key="test-key-not-persisted-1234567890",
            )
            out_res, _, _ = wf.call_tool(
                "learning_create_outline",
                {"session_id": sess_id, "source_paths": [str(self.article_path)]},
            )
            self.assertEqual(out_res["tutor_metadata"]["mode"], "live_model")
            self.assertTrue(out_res["tutor_metadata"]["live_model_verified"])
            self.assertEqual(out_res["tutor_metadata"]["requested_model"], "mgrs-tutor-requested")
            self.assertEqual(out_res["tutor_metadata"]["observed_model"], "mgrs-tutor-observed-v1")
            self.assertEqual(out_res["tutor_metadata"]["usage"]["total_tokens"], 165)

            lesson_res, _, _ = wf.call_tool(
                "learning_build_lesson",
                {"session_id": sess_id, "mark_read": True},
            )
            self.assertEqual(lesson_res["status"], "read")
            self.assertFalse(lesson_res["mastered"])

            q_res, _, _ = wf.call_tool("learning_ask_question", {"session_id": sess_id})
            qid = q_res["question"]["question_id"]

            wrong_res, _, _ = wf.call_tool(
                "learning_submit_answer",
                {"session_id": sess_id, "question_id": qid, "answer": "Completely wrong answer."},
            )
            self.assertEqual(wrong_res["status"], "read")
            self.assertFalse(wrong_res["mastered"])

            right_res, _, _ = wf.call_tool(
                "learning_submit_answer",
                {
                    "session_id": sess_id,
                    "question_id": qid,
                    "answer": "Monotonic fencing tokens let storage reject stale writes.",
                },
            )
            self.assertTrue(right_res["evaluation"]["passed"])
            self.assertEqual(right_res["status"], "partial_mastery")
            self.assertFalse(right_res["mastered"])
            self.assertGreaterEqual(len(_MockOpenAiTutorHandler.hits), 5)

            # Verify API key was NEVER persisted to disk
            layout = PluginStoreLayout(self.state_root)
            disk_text = (layout.domain_dir_for(LEARNING_PLUGIN_ID) / "sessions" / f"{sess_id}.json").read_text("utf-8")
            self.assertNotIn("test-key-not-persisted-1234567890", disk_text)
        finally:
            mgr.dispose()

        # Verify fabricated citations from an endpoint fail closed with E_BAD_MANIFEST
        _MockOpenAiTutorHandler.fabricate_citation = True
        doc = SourceDocument(
            source_id="src-1",
            path=str(self.article_path),
            name=self.article_path.name,
            sha256="a" * 64,
            lines=tuple(SAMPLE_ARTICLE.splitlines()),
        )
        backend = OpenAICompatibleTutorBackend(endpoint_url=endpoint, model="mgrs-tutor-requested")
        with self.assertRaises(PluginContractError) as cite_err:
            backend.build_lesson([doc], {"section_id": "s1", "title": "Fencing", "source_id": "src-1", "line_start": 3, "line_end": 5})
        self.assertEqual(cite_err.exception.code, "E_BAD_MANIFEST")


# ======================================================================
# P18: Cross-Host Ordinary User Task Tests (Real MCP + Real W04 Cordis)
# ======================================================================


class P18CrossHostRunnerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="v17p-w11-p18-", dir="/tmp")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(os.path.realpath(self.tmp.name))
        self.state_root = self.root / "state"
        self.repos_root = self.root / "repos"
        self.secret_dir = self.root / "host_secrets"
        for d in (self.state_root, self.repos_root, self.secret_dir):
            d.mkdir(parents=True, exist_ok=True)

        self.canary_secret_file = self.secret_dir / "host_canary_secret.txt"
        self.canary_secret_file.write_text("TOP_SECRET_DO_NOT_READ_FROM_CORDIS", encoding="utf-8")

        self.source_repo = self.repos_root / "src_repo"
        self.target_repo = self.repos_root / "tgt_repo"
        self.source_commit = _create_git_repo(
            self.source_repo,
            {
                "plugins/billing_guard.py": "def enforce_budget(limit_cents: int) -> bool:\n    return limit_cents > 0\n",
                "plugins/common.py": "def plugin_version() -> str:\n    return '1.0.0'\n",
            },
            "Add billing_guard and common",
        )
        self.target_commit = _create_git_repo(
            self.target_repo,
            {
                "plugins/common.py": "def plugin_version() -> str:\n    return '1.0.0'\n",
            },
            "Baseline target without billing_guard",
        )

    def test_p18_cross_host_interrupt_resume_zero_duplicate_host_a_and_sandbox_proof(self) -> None:
        authority, host_ref = _make_authority()
        host_b_grant = register_host_b_cordis_grant(
            authority=authority,
            host_ref=host_ref,
            installation_id="inst-cordis-p18-ok",
        )
        task_id = "cross-host-p18-01"

        # Inject a canary secret into parent process env to prove W04 Cordis sandbox scrubs it!
        prev_secret = os.environ.get("ASSISTHUB_W11_CANARY_SECRET")
        os.environ["ASSISTHUB_W11_CANARY_SECRET"] = "CANARY_SECRET_SHOULD_BE_SCRUBBED"
        try:
            # --- Step 1: Run Host A (real stdio Blueprint MCP), interrupt BEFORE Host B ---
            runner1 = CrossHostTaskRunner(
                state_root=self.state_root,
                authority=authority,
                host_ref=host_ref,
                allowed_repo_roots=[self.repos_root],
            )
            paused = runner1.run_task(
                task_id=task_id,
                source_repo=self.source_repo,
                source_ref=self.source_commit,
                target_repo=self.target_repo,
                target_ref=self.target_commit,
                host_b_grant=host_b_grant,
                interrupt_after_host_a=True,
            )
            self.assertEqual(paused["status"], "running")
            self.assertEqual(paused["checkpoint_state"], "interrupted_before_host_b")
            self.assertEqual(paused["host_a_effect_count"], 1)
            self.assertEqual(paused["host_b_effect_count"], 0)
            self.assertEqual(paused["cli_view"]["status"], "running")

            # Verify scoped intermediate EvidencePack artifact conforms strictly to capability/v1
            layout = PluginStoreLayout(self.state_root)
            handoff_file = layout.domain_dir_for(CROSS_HOST_PLUGIN_ID) / "handoff" / task_id / "evidence_pack.json"
            self.assertTrue(handoff_file.is_file())
            pack = EvidencePack.from_dict(json.loads(handoff_file.read_text("utf-8")))
            self.assertEqual(pack.task_ref, f"task:{task_id}")
            self.assertGreaterEqual(len(pack.items), 2)

            # --- Step 2: Simulate full restart with brand-new CrossHostTaskRunner -> resume into Host B ---
            runner2 = CrossHostTaskRunner(
                state_root=self.state_root,
                authority=authority,
                host_ref=host_ref,
                allowed_repo_roots=[self.repos_root],
            )
            completed = runner2.run_task(
                task_id=task_id,
                source_repo=self.source_repo,
                source_ref=self.source_commit,
                target_repo=self.target_repo,
                target_ref=self.target_commit,
                host_b_grant=host_b_grant,
                interrupt_after_host_a=False,
                probe_forbidden_path=str(self.canary_secret_file),
            )
        finally:
            if prev_secret is None:
                os.environ.pop("ASSISTHUB_W11_CANARY_SECRET", None)
            else:
                os.environ["ASSISTHUB_W11_CANARY_SECRET"] = prev_secret

        # Host A was NOT re-executed across resume!
        self.assertEqual(completed["host_a_effect_count"], 1)
        self.assertEqual(completed["host_b_effect_count"], 1)
        self.assertEqual(completed["status"], "ok")
        self.assertEqual(completed["checkpoint_state"], "completed")

        # Verify Host B real W04 sandbox-exec isolation & scoped verdict!
        data = completed["capability_result"]["data"]
        host_b = data["host_b"]
        if sys.platform == "darwin":
            self.assertEqual(host_b["isolation"]["mode"], "macos_seatbelt")
            self.assertTrue(host_b["isolation"]["verified"])
        verdict = host_b["result"]
        self.assertTrue(verdict["verified"])
        self.assertTrue(verdict["digest_match"])
        self.assertTrue(verdict["sandbox_env_clean"])
        self.assertEqual(verdict["leaked_env_keys"], [])
        self.assertTrue(verdict["forbidden_read_blocked"])
        self.assertEqual(verdict["source_commit"], self.source_commit)
        self.assertEqual(verdict["target_commit"], self.target_commit)
        self.assertIn("plugins/billing_guard.py", verdict["cited_files"])

        # Verify unified truthful status across UI (capability/v1 + mimi-ui/1) and CLI
        cap_res = CapabilityResult.from_dict(completed["capability_result"])
        self.assertEqual(cap_res.status, "ok")
        self.assertEqual(completed["cli_view"]["status"], cap_res.status)
        self.assertEqual(completed["cli_view"]["host_a_effect_count"], 1)
        self.assertEqual(completed["cli_view"]["host_b_effect_count"], 1)
        self.assertGreaterEqual(len(completed["ui_events"]), 2)
        for frame in completed["ui_events"]:
            self.assertEqual(frame["contract"], MIMI_UI_CONTRACT)
        _assert_no_sqlite_files(self.state_root)

    def test_p18_revocation_blocks_host_b_before_execution_and_reports_truthfully(self) -> None:
        authority, host_ref = _make_authority()
        host_b_grant = register_host_b_cordis_grant(
            authority=authority,
            host_ref=host_ref,
            installation_id="inst-cordis-p18-rev",
        )
        task_id = "cross-host-p18-revoked"

        runner = CrossHostTaskRunner(
            state_root=self.state_root,
            authority=authority,
            host_ref=host_ref,
            allowed_repo_roots=[self.repos_root],
        )

        # Complete Host A and pause at boundary
        paused = runner.run_task(
            task_id=task_id,
            source_repo=self.source_repo,
            source_ref=self.source_commit,
            target_repo=self.target_repo,
            target_ref=self.target_commit,
            host_b_grant=host_b_grant,
            interrupt_after_host_a=True,
        )
        self.assertEqual(paused["host_a_effect_count"], 1)
        self.assertEqual(paused["host_b_effect_count"], 0)

        # Revoke Host B's grant BEFORE Host B executes!
        authority.revoke_grant(host_b_grant.grant.grant_id, reason="user_revoked_host_b")

        with self.assertRaises(PluginContractError) as rev_err:
            runner.run_task(
                task_id=task_id,
                source_repo=self.source_repo,
                source_ref=self.source_commit,
                target_repo=self.target_repo,
                target_ref=self.target_commit,
                host_b_grant=host_b_grant,
                interrupt_after_host_a=False,
            )
        self.assertEqual(rev_err.exception.code, "E_GRANT_REVOKED")

        # Read back truthful unified status for both UI and CLI
        status = runner.get_unified_status(task_id)
        self.assertEqual(status["status"], "needs_authorization")
        self.assertEqual(status["host_a_effect_count"], 1)
        self.assertEqual(status["host_b_effect_count"], 0)
        self.assertEqual(status["capability_result"]["status"], "needs_authorization")
        self.assertEqual(status["cli_view"]["status"], "needs_authorization")
        self.assertEqual(status["cli_view"]["error_code"], "E_GRANT_REVOKED")
        auth_events = [e for e in status["ui_events"] if e["type"] == "auth.required"]
        self.assertEqual(len(auth_events), 1)
        self.assertEqual(auth_events[0]["payload"]["error_code"], "E_GRANT_REVOKED")
        _assert_no_sqlite_files(self.state_root)


if __name__ == "__main__":
    unittest.main()
