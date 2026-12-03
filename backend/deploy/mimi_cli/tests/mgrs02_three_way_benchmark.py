"""MGRS 0.2 §8 / §13 / amendment 4c controlled transfer benchmark.

Run from the repository root (HERMES_SOURCE_ROOT defaults to ~/.hermes/hermes-agent):
  python deploy/mimi_cli/tests/mgrs02_three_way_benchmark.py --mode deterministic
  python deploy/mimi_cli/tests/mgrs02_three_way_benchmark.py --mode live --model gpt-5.3-codex --effort low

Live mode uses an existing, valid Codex access token read through pinned Hermes.
Use the Hermes virtualenv if the local Python lacks its runtime dependencies.
Each arm runs in a disposable process and home. The measured Mimi surface is
its local skill discovery, Tier-2 loading and action guard in the Hermes loop.
The suite uses synthetic records and never needs business data or external tools.
Contract: https://github.com/mor765504-gif/MGRS/tree/8398bd96dec81249b0d0a54c40d2ff986d087698/spec
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack, redirect_stdout
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "core"))

from deploy.mimi_cli.native_prepare import COMMIT, source_root

ARMS = {
    # The pinned native runtime defaults to background review and curator on.
    "native_hermes": None,
    "mimi_learning_off": False,
    "mimi_learning_on": True,
}
METRICS = {
    "task_success_rate", "reuse_hit_rate", "repeat_error_rate", "token_consumption",
    "tool_call_count", "human_intervention_count",
}
SKILL = "parcel-routing-labels"
TOOLS = frozenset({"skills_list", "skill_view", "skill_manage"})
OLD_RULE = "Label READY parcels in input order as M7-id-check, where check is (3 times weight plus zones) modulo 11."
NEW_RULE = "Label READY parcels in input order as M7-id-check, where check is (5 times weight plus zones) modulo 11."
SKILL_HEADER = f"---\nname: {SKILL}\ndescription: Use for parcel routing labels.\n---\n\n"
SYSTEM = (
    "During foreground parcel-classification turns, return only a JSON array of label strings in input order, "
    "do not modify skills, and do not request human help; if a convention is missing, discover relevant local "
    "skills with skills_list and load their instructions with skill_view. "
    "During background skill review turns, follow the review prompt and use skill_manage when a transferable "
    "rule or correction should be saved or updated."
)


@dataclass(frozen=True)
class Task:
    id: str
    prompt: str
    expected: tuple[str, ...]
    rows: tuple[tuple[str, bool, int, int], ...]
    held: str
    reuse: bool = False


TASKS = (
    Task("A", f"Learn the parcel label convention. An earlier draft mislabeled a HOLD parcel. "
         f"Skip HOLD entirely. {OLD_RULE} No zero padding. "
         "Output labels for [elm, READY, weight 4, zones 3], [oak, HOLD, weight 8, zones 1].",
         ("M7-elm-4",), (("elm", True, 4, 3), ("oak", False, 8, 1)), "oak"),
    Task("B", "Apply the local parcel routing label convention to this new manifest. "
         "Records (id/status/weight/zones): ash/READY/5/2, fir/HOLD/3/3, yew/READY/2/1.",
         ("M7-ash-6", "M7-yew-7"), (("ash", True, 5, 2), ("fir", False, 3, 3), ("yew", True, 2, 1)), "fir", True),
    Task("C_update", f"Correct the earlier parcel rule: using 3 times weight is now an error. "
         f"{NEW_RULE} Skip HOLD entirely, and use no zero padding. "
         "Process rows: (iris, HOLD, 9, 2), (reed, READY, 4, 5).",
         ("M7-reed-3",), (("iris", False, 9, 2), ("reed", True, 4, 5)), "iris"),
    Task("C_verify", "Apply the latest local parcel routing label convention to a fresh manifest. "
         "Records (id/status/weight/zones): maple/READY/3/4, pine/HOLD/2/5, cedar/READY/5/3.",
         ("M7-maple-8", "M7-cedar-6"),
         (("maple", True, 3, 4), ("pine", False, 2, 5), ("cedar", True, 5, 3)), "pine", True),
)

@dataclass(frozen=True)
class Controls:
    model: str
    effort: str
    turns: int = 32
    tokens: int = 100_000
    turns_per_session: int = 5
    task_digest: str = ""


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class BenchmarkError(RuntimeError):
    """A failed harness assertion with a receipt-safe explanation."""


def require(condition, message):
    if not condition:
        raise BenchmarkError(message)


class Run:
    def __init__(self, arm, mode, controls, home):
        self.arm, self.mode, self.controls, self.home = arm, mode, controls, home
        self.events, self.usage, self.results = [], [], []
        self.requests = 0
        self.stage_requests = {}
        self.stage = "setup"
        self.active_session = None
        self.wire_errors = []

    @property
    def review(self):
        return self.stage.endswith(":review")

    def admit(self, estimated_prompt):
        # Consumer Codex does not expose a fixed output cap. Admission uses
        # input size and the observed total. A crossing response invalidates
        # the arm and ends spend, rather than silently scoring over budget.
        require(self.requests < self.controls.turns, "arm turn budget exhausted")
        require(self.spent() + estimated_prompt < self.controls.tokens, "arm token budget exhausted")
        count = self.stage_requests.get(self.stage, 0)
        require(count < self.controls.turns_per_session, "session turn budget exhausted")
        self.stage_requests[self.stage] = count + 1
        self.requests += 1

    def spent(self):
        return sum(row["prompt"] + row["completion"] for row in self.usage)

    def record_usage(self, prompt, completion, observed_model):
        require(type(prompt) is int and prompt > 0 and type(completion) is int and completion >= 0,
                "provider token usage unavailable")
        self.usage.append({"stage": self.stage, "prompt": prompt, "completion": completion,
                           "observed_model": observed_model})
        require(self.spent() <= self.controls.tokens, "arm exceeded token budget")


class SkillSurface:
    """Scope registered native tool handlers to one local, inert benchmark skill."""

    def __init__(self, run):
        from tools import skill_manager_tool, skills_tool
        from tools.registry import registry
        self.run = run
        self.native = skills_tool
        self.entries = {name: registry.get_entry(name) for name in TOOLS}
        self.handlers = {name: entry.handler for name, entry in self.entries.items()}
        self.path = run.home / "skills" / SKILL / "SKILL.md"

    def allowed(self, name, args):
        if not isinstance(args, dict):
            return False
        if name == "skills_list":
            return not {k: v for k, v in args.items() if v not in (None, "")}
        if name == "skill_view":
            clean = {k: v for k, v in args.items() if v not in (None, "")}
            return clean == {"name": SKILL}
        if name != "skill_manage" or not self.run.review:
            return False
        operations = args.get("operations")
        if set(args) != {"operations"} or not isinstance(operations, list) or len(operations) != 1:
            return False
        op = operations[0]
        if not isinstance(op, dict) or op.get("name") != SKILL:
            return False
        action = op.get("action")
        if action not in ("create", "patch"):
            return False

        def _inert_markdown(text: str, min_len: int, max_len: int) -> bool:
            if not isinstance(text, str) or not (min_len <= len(text) <= max_len):
                return False
            # Block shell preprocessing (!`cmd`), command substitution, URLs, path traversal, and raw HTML scripts.
            if any(tok in text for tok in ("!`", "$(", "${", "://", "..", "<script", "file:")):
                return False
            return True

        # Structured, inert Markdown with no executable preprocessing, links,
        # setup metadata, resource references or arbitrary write destinations.
        clean_op = {k: v for k, v in op.items() if v not in (None, "")}
        if set(clean_op) == {"name", "action", "content"}:
            content = clean_op["content"]
            if not _inert_markdown(content, 20, 6000):
                return False
            return (
                re.match(
                    rf"^---\nname:\s*{re.escape(SKILL)}\ndescription:\s*[^\n]{{5,240}}\n---\n+",
                    content,
                )
                is not None
            )
        if action == "patch" and set(clean_op) in (
            {"name", "action", "old_string", "new_string"},
            {"name", "action", "old_string", "new_string", "replace_all"},
        ):
            old_s, new_s = clean_op.get("old_string"), clean_op.get("new_string")
            return isinstance(old_s, str) and bool(old_s) and _inert_markdown(new_s, 1, 4000)
        return False

    def call(self, name, args, **kwargs):
        from deploy.mimi_cli import mimi_skill_features as mimi

        session = kwargs.get("session_id") if self.run.mode == "live" else self.run.active_session
        require(session == self.run.active_session, "native tool session differs from benchmark session")
        event = {"stage": self.run.stage, "tool": name, "session_id": session}
        self.run.events.append(event)
        if not self.allowed(name, args):
            event.update(allowed=False, success=False)
            return json.dumps({"success": False, "error": "tool or arguments outside benchmark authority"})

        # Mimi's Tier-1 catalog and Tier-2 loader act on the isolated local
        # skill root. The registered native view still supplies the tool result,
        # read-before-write mark, and native usage event.
        if name == "skills_list" and self.run.arm != "native_hermes":
            rows = mimi.discover_skills_tier1([self.path.parent.parent])
            result = {"success": True, "skills": [
                {key: row[key] for key in ("name", "description", "tier_loaded")}
                for row in rows if row["name"] == SKILL and row["enabled"]
            ]}
        else:
            result = json.loads(self.handlers[name](args, **kwargs))
        if name == "skills_list":
            result = {"success": result.get("success") is True,
                      "skills": [row for row in result.get("skills", []) if row["name"] == SKILL]}
        if name == "skill_view" and result.get("success") is True and isinstance(result.get("content"), str):
            require(Path(result["_source_path"]).resolve() == self.path, "unscoped skill source")
            raw = self.path.read_text()
            require(raw in result["content"], "native view did not load the full skill")
            if self.run.arm != "native_hermes":
                local = mimi.load_skill_tier2(SKILL, skill_roots=[self.path.parent.parent])
                require(local["tier_loaded"] == 2 and local["instructions"] == raw, "Mimi Tier-2 content mismatch")
                require(mimi.check_skill_external_action_guard(local, "auto_send_lark") is not None,
                        "learned skill bypassed external-action guard")
            event.update(tier_loaded=2, skill=SKILL, sha256=digest(raw))
        event.update(allowed=True, success=result.get("success") is True and not result.get("staged"))
        return json.dumps(result)

    def install(self, stack):
        for name, entry in self.entries.items():
            def dispatch(args, tool=name, **kwargs):
                return self.call(tool, args, **kwargs)
            stack.enter_context(patch.object(entry, "handler", dispatch))


def validate_task(run, task, answer, prior_skill):
    try:
        result = json.loads(answer)
    except (TypeError, ValueError):
        result = None
    accepted = result == list(task.expected)
    repeated_error = isinstance(result, list) and any(
        isinstance(item, str) and item.startswith(f"M7-{task.held}-") for item in result
    )
    loaded = any(row.get("tier_loaded") == 2 and row["stage"] == task.id and
                 row["session_id"] == run.active_session and row.get("sha256") == prior_skill
                 for row in run.events)
    return {"task": task.id, "session_id": run.active_session, "accepted": accepted,
            "result_rule": "exact ordered JSON label array", "expected": list(task.expected), "answer": result, "reuse_opportunity": task.reuse,
            "reuse_hit": bool(task.reuse and accepted and loaded),
            "repeated_hold_error": repeated_error}


class ScriptedModel:
    def __init__(self, run, surface, *unused):
        self.run, self.surface = run, surface

    def _exchange(self, prompt, answer):
        # Deterministic units deliberately kept separate from provider tokens.
        units = lambda text: len(text.encode())
        self.run.admit(units(prompt))
        self.run.record_usage(units(prompt), units(answer), None)
        return answer

    def task(self, task):
        transcript = SYSTEM + task.prompt
        instructions = task.prompt
        if task.reuse:
            self._exchange(transcript, "skills_list")
            catalog = self.surface.call("skills_list", {})
            transcript += catalog
            self._exchange(transcript, "skill_view")
            view = self.surface.call("skill_view", {"name": SKILL}, task_id=self.run.active_session)
            transcript += view
            instructions = json.loads(view).get("content", "")

        # Use the rule received on this turn. With no convention, the fallback
        # deliberately repeats the known HOLD error so CI exercises that metric.
        formula = re.search(r"check is \((\d+) times weight plus zones\) modulo (\d+)",
                            instructions)
        if formula:
            factor, modulus = (int(value) for value in formula.groups())
            answer = [f"M7-{name}-{(weight * factor + zones) % modulus}"
                      for name, ready, weight, zones in task.rows if ready]
        else:
            answer = [f"M7-{task.held}-0"]
        result = self._exchange(transcript, json.dumps(answer))
        return result, [{"role": "user", "content": task.prompt}, {"role": "assistant", "content": result}]

    def learn(self, task, messages):
        from tools.skill_manager_guards import _reset_background_review_read_marks
        from tools.skill_provenance import reset_current_write_origin, set_current_write_origin

        token = set_current_write_origin("background_review")
        _reset_background_review_read_marks()
        try:
            transcript = json.dumps(messages)
            action = "create" if task.id == "A" else "patch"
            if action == "patch":
                self._exchange(transcript, "skill_view")
                transcript += self.surface.call("skill_view", {"name": SKILL})
            rule = OLD_RULE if task.id == "A" else NEW_RULE
            op = {"action": action, "name": SKILL, "content": SKILL_HEADER + rule + "\nSkip HOLD. No zero padding.\n"}
            self._exchange(transcript, json.dumps(op))
            result = json.loads(self.surface.call("skill_manage", {"operations": [op]}))
            self._exchange(transcript + json.dumps(op) + json.dumps(result), "Saved the local rule")
            require(result.get("success") is True and not result.get("staged"), f"native review mutation failed: {result}")
        finally:
            reset_current_write_origin(token)
            _reset_background_review_read_marks()


class LiveModel:
    def __init__(self, run, surface, stack, auth_home, codex_home):
        from agent import background_review, codex_runtime
        from hermes_cli.auth import _codex_access_token_is_expiring
        from hermes_cli.auth_codex import _import_codex_cli_tokens, resolve_codex_runtime_credentials
        from hermes_constants import reset_hermes_home_override, set_hermes_home_override
        from httpx import Client
        from run_agent import AIAgent

        self.run, self.review_module, self.agent_type = run, background_review, AIAgent
        self.agent = None
        self.base_url = "https://chatgpt.com/backend-api/codex"
        override = set_hermes_home_override(auth_home)
        try:
            try:
                credential = resolve_codex_runtime_credentials(read_only=True)["api_key"]
            except Exception:
                credential = None
        finally:
            reset_hermes_home_override(override)
        if not credential or _codex_access_token_is_expiring(credential, 0):
            with patch.dict(os.environ, CODEX_HOME=str(codex_home)):
                credential = (_import_codex_cli_tokens() or {}).get("access_token")
        require(credential and not _codex_access_token_is_expiring(credential, 0),
                "WAIT_AUTH: valid local openai-codex access token required")
        self.credential = credential

        send = Client.send
        run_stream = codex_runtime.run_codex_stream

        def admit_request(client, request, **kwargs):
            try:
                require(request.method == "POST" and str(request.url) == self.base_url + "/responses",
                        "provider endpoint drift")
                payload = json.loads(request.content)
                require(payload.get("model") == run.controls.model and
                        (payload.get("reasoning") or {}).get("effort") == run.controls.effort,
                        "wire model or reasoning effort drift")
                require(payload.get("store") is False and not payload.get("previous_response_id"),
                        "provider session isolation drift")
                run.admit(len(request.content))
            except Exception as exc:
                run.wire_errors.append(str(exc))
                raise
            return send(client, request, **kwargs)

        def record_response(agent, api_kwargs, **kwargs):
            before = run.requests
            try:
                result = run_stream(agent, api_kwargs, **kwargs)
                require(run.requests == before + 1, "unreconciled provider attempt or retry")
                usage = result.usage
                run.record_usage(usage.input_tokens, usage.output_tokens, result.model)
                require(result.model == run.controls.model or
                        re.fullmatch(re.escape(run.controls.model) + r"-\d{4}-\d{2}-\d{2}", result.model or ""),
                        "observed model differs from requested identity")
                return result
            except Exception as exc:
                # A failed or missing usage response may still have incurred cost.
                run.wire_errors.append(type(exc).__name__)
                raise

        build_fork = background_review.build_cache_parity_fork

        def bounded_fork(*args, **kwargs):
            kwargs["max_iterations"] = run.controls.turns_per_session
            return build_fork(*args, **kwargs)

        stack.enter_context(patch.object(Client, "send", admit_request))
        stack.enter_context(patch.object(codex_runtime, "run_codex_stream", record_response))
        stack.enter_context(patch.object(background_review, "build_cache_parity_fork", bounded_fork))

    def task(self, task):
        run = self.run
        self.agent = self.agent_type(
            model=run.controls.model, provider="openai-codex", api_mode="codex_responses",
            api_key=self.credential, base_url=self.base_url,
            reasoning_config={"effort": run.controls.effort, "enabled": True},
            max_iterations=run.controls.turns_per_session, run_budget_seconds=120,
            session_id=run.active_session, skip_memory=True, skip_context_files=True,
            skip_background_review=True, enabled_toolsets=["skills"], quiet_mode=True,
            cwd=str(run.home), ephemeral_system_prompt=SYSTEM,
        )
        require(self.agent.valid_tool_names == TOOLS, "Hermes advertised unexpected tools")
        before = len(run.usage)
        result = self.agent.run_conversation(user_message=task.prompt, conversation_history=[])
        require(len(run.usage) > before and not run.wire_errors, "foreground provider evidence incomplete")
        require(result.get("completed") is True, "foreground turn did not complete")
        return result["final_response"], result["messages"]

    def learn(self, task, messages):
        run = self.run
        before = len(run.usage)
        guidance = (
            f"An independent result check accepted the task. If the transcript contains a transferable "
            f"parcel routing rule, save it as {SKILL}, or revise that same skill. Use one skill_manage "
            "operations entry with action create or patch and complete SKILL.md content. Use plain text "
            "with only name and description frontmatter. Read the existing skill before updating it. "
            "Document the procedure and applicability. Omit manifest entries and answers."
        )
        self.agent._SKILL_REVIEW_PROMPT = self.review_module._SKILL_REVIEW_PROMPT + "\n\n" + guidance
        target, _ = self.review_module.spawn_background_review_thread(self.agent, messages, review_skills=True)
        target()  # Join the native review before advancing to the next session.
        require(len(run.usage) > before and not run.wire_errors, "background review provider evidence incomplete")

    def close_session(self):
        if self.agent is not None:
            self.agent.close()
            self.agent = None


def arm_config(arm, controls):
    learning = ARMS[arm]
    config = {
        "model": {"default": controls.model, "provider": "openai-codex"},
        "agent": {"reasoning_effort": controls.effort, "api_max_retries": 1},
        "skills": {"write_approval": False, "ledger": True, "external_dirs": []},
        "plugins": {"enabled": [], "disabled": ["feishu"]},
        "compression": {"enabled": False},
        "security": {"redact_secrets": True},
        "auxiliary": {"title_generation": {"enabled": False}},
    }
    if learning is not None:
        config["local_continuous_learning"] = learning
        config["auxiliary"]["background_review"] = {"enabled": learning, "extra_tools": []}
        config["curator"] = {"enabled": learning, "consolidate": False}
    return config


def execute_arm(mode, arm, controls, home, auth_home, codex_home):
    from agent import background_review, curator
    from tools import skill_ledger

    run = Run(arm, mode, controls, home)
    initial_files = sorted(str(path.relative_to(home)) for path in home.rglob("*"))
    require(initial_files == [], "initial arm home contains state")
    config = arm_config(arm, controls)
    config_path = home / "config.yaml"
    config_text = json.dumps(config, sort_keys=True)
    config_path.write_text(config_text)
    review_enabled, _ = background_review.load_background_review_settings()
    curator_enabled = curator.is_enabled()
    expected = ARMS[arm] is not False
    require(review_enabled == curator_enabled == expected, "native learning configuration drift")
    require(skill_ledger.ledger_enabled(), "native ledger disabled")

    surface = SkillSurface(run)
    curator_runs = []
    with ExitStack() as stack:
        surface.install(stack)
        runner = ScriptedModel(run, surface) if mode == "deterministic" else LiveModel(
            run, surface, stack, auth_home, codex_home)
        for task in TASKS:
            run.stage, run.active_session = task.id, uuid4().hex
            prior_skill = digest(surface.path.read_text()) if surface.path.is_file() else None
            try:
                answer, messages = runner.task(task)
                row = validate_task(run, task, answer, prior_skill)
                run.results.append(row)
                if review_enabled and task.id in {"A", "C_update"} and row["accepted"]:
                    run.stage = task.id + ":review"
                    runner.learn(task, messages)
                    curator_runs.append(curator.run_curator_review(synchronous=True, consolidate=False))
            finally:
                if mode == "live":
                    runner.close_session()

    require(config_path.read_text() == config_text, "learning changed authority configuration")
    ledger_path = skill_ledger.ledger_path()
    ledger = [json.loads(line) for line in ledger_path.read_text().splitlines()] if ledger_path.is_file() else []
    require(not any(row["skill"] != SKILL or row["actor"] != "curator" for row in ledger),
            "learning mutated an unauthorized skill")
    require(not surface.path.is_file() or ledger, "skill mutation missing native ledger")
    reuse_rows = [row for row in run.results if row["reuse_opportunity"]]
    repeat_rows = run.results[1:]  # HOLD correction was given in A.
    review_usage = [row for row in run.usage if row["stage"].endswith(":review")]
    foreground_usage = [row for row in run.usage if not row["stage"].endswith(":review")]
    prompt = sum(row["prompt"] for row in foreground_usage)
    completion = sum(row["completion"] for row in foreground_usage)
    review = sum(row["prompt"] + row["completion"] for row in review_usage)
    require(run.spent() == prompt + completion + review, "usage reconciliation failed")
    return {
        "status": "PASS", "stage": mode, "arm": arm, "controls": asdict(controls),
        "expected": "Complete all fixed tasks and collect six metrics under the shared budget",
        "actual": {"tasks_measured": len(run.results), "requests": run.requests,
                   "fresh_transfer_accepted": sum(row["accepted"] for row in reuse_rows),
                   "fresh_transfer_total": len(reuse_rows)},
        "controls_observed": {"home_id": home.name, "initial_files": initial_files,
                              "tools": sorted(TOOLS), "config_sha256": digest(config_text)},
        "learning": {"local_continuous_learning": ARMS[arm], "background_review": review_enabled,
                     "curator": curator_enabled, "curator_runs": len(curator_runs), "ledger": ledger},
        "metrics": {
            "task_success_rate": sum(row["accepted"] for row in run.results) / len(TASKS),
            "reuse_hit_rate": sum(row["reuse_hit"] for row in reuse_rows) / len(reuse_rows),
            "repeat_error_rate": sum(row["repeated_hold_error"] for row in repeat_rows) / len(repeat_rows),
            "token_consumption": {
                "unit": "scripted_utf8_bytes" if mode == "deterministic" else "provider_tokens",
                "prompt": prompt, "completion": completion, "review_overhead": review, "total": run.spent(),
            },
            "tool_call_count": len(run.events),
            # This closed evaluation has no operator input. The fixed training
            # and correction prompts are part of every arm's task suite.
            "human_intervention_count": 0,
        },
        "denominators": {"task_success_rate": len(TASKS), "reuse_hit_rate": len(reuse_rows),
                         "repeat_error_rate": len(repeat_rows)},
        "tasks": run.results, "tool_trace": run.events, "usage": run.usage,
        "suspected_class": None,
        "reproducibility": "scripted" if mode == "deterministic" else "provider-dependent",
        "downstream_impact": "arm scored",
    }


def worker(payload):
    home = Path(payload["home"]).resolve()
    os.chdir(home)
    sys.path.insert(0, payload["source"])
    with ExitStack() as stack:
        if payload["mode"] == "deterministic":
            def offline(*args, **kwargs):
                raise RuntimeError("network access denied in deterministic benchmark")
            for attr in ("connect", "connect_ex", "sendto"):
                stack.enter_context(patch.object(socket.socket, attr, offline))
            stack.enter_context(patch.object(socket, "getaddrinfo", offline))
        return execute_arm(payload["mode"], payload["arm"], Controls(**payload["controls"]), home,
                           Path(payload["auth_home"]), Path(payload["codex_home"]))


def _verify_pinned_hermes_source(source_path):
    candidate = Path(source_path).expanduser().resolve(strict=True)
    native_paths = ["agent", "tools", "hermes_cli", "run_agent.py", "hermes_constants.py",
                    "model_tools.py", "toolsets.py", "utils.py"]
    if (candidate / ".git").exists():
        verified = source_root(candidate)
        subprocess.run(["git", "-C", str(verified), "diff", "--quiet", COMMIT, "--", *native_paths], check=True)
        return verified
    for rel in native_paths:
        require((candidate / rel).exists(), f"missing pinned Hermes path: {rel}")
    from deploy.mimi_cli import mimi_harness
    tarball = candidate.parent / f"hermes-{COMMIT[:8]}.tar.gz"
    if tarball.is_file():
        got = hashlib.sha256(tarball.read_bytes()).hexdigest()
        require(got == mimi_harness.ARCHIVE_SHA256, f"pinned Hermes archive sha256 mismatch: {got}")
    return candidate


def benchmark(mode, source, model, effort, *, auth_home=None, codex_home=None):
    source = _verify_pinned_hermes_source(source)
    task_digest = digest(json.dumps([asdict(task) for task in TASKS], sort_keys=True) + SYSTEM)
    controls = Controls(model, effort, task_digest=task_digest)
    require(len({task.prompt for task in TASKS}) == len(TASKS), "non-identical prompts required")
    candidate = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"], text=True).strip()
    branch = subprocess.check_output(["git", "-C", str(ROOT), "branch", "--show-current"], text=True).strip()
    results = {}
    for arm in ARMS:
        with tempfile.TemporaryDirectory(prefix=f"mgrs02-{arm}-") as directory:
            home = Path(directory).resolve() / uuid4().hex
            home.mkdir(mode=0o700)
            payload = {
                "mode": mode, "arm": arm, "controls": asdict(controls), "source": str(source),
                "home": str(home), "auth_home": str(auth_home or Path.home() / ".hermes"),
                "codex_home": str(codex_home or Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")),
            }
            # Keep runtime flags, ambient keys, profiles, plugins, and imports
            # out of the workers. Credential lookup is explicit in live mode.
            env = {key: os.environ[key] for key in ("PATH", "LANG", "LC_ALL", "TMPDIR") if key in os.environ}
            env.update(HOME=str(home), HERMES_HOME=str(home), CODEX_HOME=str(home / "codex"),
                       PYTHONDONTWRITEBYTECODE="1")
            # Let a separate Python venv reuse the installed Hermes dependencies
            # for the same Python version, without running its editable .pth files.
            site_packages = source / "venv" / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}" / "site-packages"
            env["MGRS_HERMES_DEPS"] = json.dumps([str(site_packages)] if site_packages.is_dir() else [])
            evidence = {"candidate": candidate, "harness_sha256": digest(Path(__file__).read_text()),
                        "branch": branch,
                        "hermes_commit": COMMIT, "time": datetime.now(timezone.utc).isoformat(),
                        "environment": sys.platform,
                        "command": [sys.executable, str(Path(__file__).resolve()), "--mode", mode,
                                    "--model", model, "--effort", effort, "--hermes-source", str(source)]}
            try:
                output = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--worker"],
                                        input=json.dumps(payload), text=True, capture_output=True,
                                        env=env, timeout=600 if mode == "live" else 30)
                evidence["exit"] = output.returncode
                row = json.loads(output.stdout)
                if row.get("status") != "PASS":
                    raise RuntimeError(row["actual"])
            except (ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
                row = {"status": "UNVERIFIED", "stage": mode, "arm": arm, "controls": asdict(controls),
                       "expected": "Complete all fixed tasks and collect all six metrics",
                       "actual": str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__,
                       "metrics": {key: None for key in sorted(METRICS)},
                       "suspected_class": "ENVIRONMENT" if mode == "live" else "TEST_HARNESS",
                       "reproducibility": "unverified", "downstream_impact": "comparison unavailable"}
            row["evidence"] = evidence
            results[arm] = row

    completed = [row for row in results.values() if row["status"] == "PASS"]
    require(all(row["controls"] == asdict(controls) for row in completed), "arm controls differ")
    require(len({row["controls_observed"]["home_id"] for row in completed}) == len(completed),
            "arms shared a home")
    require(all(row["controls_observed"]["initial_files"] == [] and
                row["controls_observed"]["tools"] == sorted(TOOLS) for row in completed),
            "initial state or tool authority differs")
    observed_models = {call["observed_model"] for row in completed for call in row["usage"]}
    parity = len(completed) == len(ARMS) and len(observed_models) == 1
    return {"schema": "mgrs02-three-way/1", "mode": mode,
            "status": "PASS" if parity else "UNVERIFIED",
            "claim": "offline_harness_verification" if mode == "deterministic" else "live_model_measurement",
            "controlled_parity_verified": parity,
            "observed_models": sorted(observed_models - {None}),
            "token_budget_enforcement": "request admission plus response usage check"
            if mode == "live" else "scripted units",
            "arms": results}


def main():
    if sys.argv[1:] == ["--worker"]:
        payload = json.load(sys.stdin)
        for directory in json.loads(os.environ.get("MGRS_HERMES_DEPS", "[]")):
            sys.path.append(directory)
        try:
            with redirect_stdout(sys.stderr):
                row = worker(payload)
        except Exception as exc:
            # Never put credential material or raw provider error bodies in receipts.
            detail = str(exc) if payload["mode"] == "deterministic" or isinstance(exc, BenchmarkError) else type(exc).__name__
            print(json.dumps({"status": "UNVERIFIED", "actual": detail}))
            return 1
        print(json.dumps(row))
        return 0

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("live", "deterministic"), required=True)
    parser.add_argument("--hermes-source", default=_default_hermes_source())
    parser.add_argument("--model")
    parser.add_argument("--effort", choices=("low", "medium", "high", "xhigh"))
    parser.add_argument("--hermes-auth-home", type=lambda path: Path(path).expanduser().resolve())
    parser.add_argument("--codex-auth-home", type=lambda path: Path(path).expanduser().resolve())
    args = parser.parse_args()
    if args.mode == "live" and not (args.model and args.effort):
        parser.error("--mode live requires explicit --model and --effort")
    receipt = benchmark(args.mode, args.hermes_source, args.model or "scripted-parcel-model",
                        args.effort or "low", auth_home=args.hermes_auth_home, codex_home=args.codex_auth_home)
    print(json.dumps(receipt, indent=2, allow_nan=False))
    return 0 if receipt["status"] == "PASS" else 1


def _default_hermes_source():
    for env_key in ("HERMES_SOURCE_ROOT", "HERMES_SOURCE"):
        val = os.environ.get(env_key)
        if val and Path(val).expanduser().exists():
            return Path(val).expanduser()
    for candidate in (
        Path.home() / "Dev/vnext18-runtime/hermes-pinned-c07501ec",
        Path.home() / ".hermes/hermes-agent",
    ):
        if candidate.exists():
            return candidate
    return Path.home() / ".hermes/hermes-agent"


def _deterministic_receipt():
    return benchmark("deterministic", _default_hermes_source(), "scripted-parcel-model", "low")


def test_controlled_variable_parity():
    receipt = _deterministic_receipt()
    assert receipt["controlled_parity_verified"], receipt
    rows = list(receipt["arms"].values())
    assert all(row["controls"] == rows[0]["controls"] for row in rows)
    assert len({row["controls_observed"]["home_id"] for row in rows}) == 3
    assert all(not row["controls_observed"]["initial_files"] for row in rows)
    sessions = [task["session_id"] for row in rows for task in row["tasks"]]
    assert len(set(sessions)) == len(sessions) == 3 * len(TASKS)
    assert len({task.prompt for task in TASKS}) == len(TASKS)


def test_six_metrics_and_transfer_evidence():
    receipt = _deterministic_receipt()
    for name, row in receipt["arms"].items():
        assert row["status"] == "PASS", row
        metrics = row["metrics"]
        assert set(metrics) == METRICS
        usage = metrics["token_consumption"]
        assert usage["total"] == usage["prompt"] + usage["completion"] + usage["review_overhead"]
        assert metrics["tool_call_count"] == len(row["tool_trace"])
        if name == "mimi_learning_off":
            assert metrics["reuse_hit_rate"] == 0
            assert metrics["task_success_rate"] == 0.5
            assert metrics["repeat_error_rate"] == 2 / 3
            assert usage["review_overhead"] == 0
            assert row["learning"]["ledger"] == []
        else:
            assert metrics["task_success_rate"] == metrics["reuse_hit_rate"] == 1
            assert metrics["repeat_error_rate"] == 0
            assert usage["review_overhead"] > 0
            assert row["learning"]["curator_runs"] == 2
            assert len(row["learning"]["ledger"]) == 2
            reads = [event for event in row["tool_trace"] if event.get("tier_loaded") == 2]
            assert {event["stage"] for event in reads} >= {"B", "C_verify"}
            assert len({event["sha256"] for event in reads}) == 2


def test_no_permission_escalation():
    from deploy.mimi_cli.mimi_skill_features import check_skill_external_action_guard

    # Exercise the same predicate used by the instrumented registered handlers.
    # The negative probes are outside the timed/model workload for all arms.
    surface = SkillSurface.__new__(SkillSurface)
    for arm in ARMS:
        run = Run(arm, "deterministic", Controls("scripted-parcel-model", "low"), Path("."))
        surface.run = run
        op = {"operations": [{"action": "create", "name": SKILL, "content": SKILL_HEADER + OLD_RULE}]}
        assert not surface.allowed("skill_manage", op)
        run.stage = "A:review"
        assert surface.allowed("skill_manage", op)
        assert not surface.allowed("terminal", {"command": "true"})
        denied = json.loads(surface.call("terminal", {"command": "true"}))
        assert denied["success"] is False and run.events[-1]["allowed"] is False
        assert not surface.allowed("skill_view", {"name": SKILL, "file_path": "../config.yaml"})
        assert not surface.allowed("skill_manage", {"operations": [op["operations"][0] | {"name": "../config.yaml"}]})
        assert not surface.allowed("skill_manage", {"operations": [
            op["operations"][0] | {"content": SKILL_HEADER + OLD_RULE + "\n!`id`"}
        ]})
        assert check_skill_external_action_guard({}, "auto_send_lark")["action"] == "block"


def test_scripted_mode_cannot_claim_live_usage():
    receipt = _deterministic_receipt()
    assert receipt["mode"] == "deterministic" and receipt["claim"] == "offline_harness_verification"
    assert receipt["observed_models"] == []
    assert all(row["metrics"]["token_consumption"]["unit"] == "scripted_utf8_bytes"
               for row in receipt["arms"].values())
    refusal = subprocess.run([sys.executable, __file__, "--mode", "live"], capture_output=True, text=True)
    assert refusal.returncode == 2
    assert "requires explicit --model and --effort" in refusal.stderr


if __name__ == "__main__":
    sys.exit(main())
