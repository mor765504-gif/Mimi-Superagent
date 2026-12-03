"""Hermes-free per-turn orchestration: bundle + overlay + side state → compiled request.

One ``PersonaSession`` per (profile, session). ``select`` may run many times in one
user turn (tool loops, retries); the turn workspace is opened on the first call and
reused until ``complete`` — so timing advances once, the planner runs at most once,
and each API request is rebuilt from the host's original list (nothing accumulates).
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import stat
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .brainstorm_state import BrainstormWorkspace
from .card import CharacterCard, parse_card
from .compiler import (PERSONA_POLICY, CompiledRequest, StateLine, TokenLimits, build_mode_policy_candidates,
                       compile_request, estimate_tokens, natural_texts)
from .expression import (ExpressionLearner, ExpressionSelector, extract_context_tags,
                         format_expression_cues)
from .interaction import (IncomingEvent, MessageBatch, MessageBatcher, ReplyDecision,
                          ReplyTimingPolicy)
from .lorebook import Candidate, Selection, TurnFrame, select_entries
from .memory_port import PersonaMemoryPort, adapt_memory_port
from .mode_policy import (MODES, build_mode_guidance, extract_turn_mode, normalize_mode)
from .planner import Planner, should_plan
from .state import (SessionPersonaState, TurnObservation, load_state, reduce_completed_turn,
                    save_state, state_path)

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    ZoneInfo = None  # type: ignore

_PERIODS = ((0, 5, "late_night"), (5, 12, "morning"), (12, 18, "afternoon"), (18, 22, "evening"),
            (22, 24, "night"))
_PERIOD_ZH = {"late_night": "凌晨", "morning": "上午", "afternoon": "下午", "evening": "晚上", "night": "夜里"}


def local_period(now: datetime) -> str:
    for lo, hi, name in _PERIODS:
        if lo <= now.hour < hi:
            return name
    return "unknown"


@dataclass
class Bundle:
    """What build.py installs per profile as ``persona/bundle.json``.

    The bundle's overlay selects a window's lore. Local private personalization
    comes from the host profile and is never merged into this build artifact.
    """

    card: CharacterCard
    overlay: Dict[str, Any]
    runtime: Dict[str, Any]
    revision: str
    examples_header: str
    raw: Dict[str, Any]
    source_sha256: str = ""
    source_kind: str = "in_memory"

    @property
    def profile_id(self) -> str:
        return self.overlay["profile_id"]

    @property
    def mode_id(self) -> str:
        return self.overlay["mode_id"]

    @classmethod
    def from_json(cls, obj: Dict[str, Any]) -> "Bundle":
        source = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return cls(card=parse_card(obj["card"]), overlay=obj["overlay"], runtime=obj["runtime"],
                   revision=obj["persona_revision"], examples_header=obj.get("examples_header", ""), raw=obj,
                   source_sha256=hashlib.sha256(source).hexdigest())

    @classmethod
    def load(cls, path: Path) -> "Bundle":
        # Hash the exact bytes parsed, including same-revision edits. A separate
        # file read for the digest could describe a different deployment.
        source = Path(path).read_bytes()
        bundle = cls.from_json(json.loads(source.decode("utf-8")))
        bundle.source_sha256 = hashlib.sha256(source).hexdigest()
        bundle.source_kind = "bundle_file"
        return bundle


@dataclass(frozen=True)
class PrivateOverlay:
    style_preferences: str = ""
    personal_context: str = ""

    @classmethod
    def load(cls, home: Path, profile_id: str) -> "PrivateOverlay":
        """Read a profile-local, owner-only file with a text-only schema."""
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(home / "persona.private.json", flags), "rb") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
                raise ValueError("private overlay must be an owner-only regular file")
            raw = source.read(65537)
        if len(raw) > 65536:
            raise ValueError("private overlay exceeds 64 KiB")
        obj = json.loads(raw.decode("utf-8"))
        fields = {"style_preferences", "personal_context"}
        if (not isinstance(obj, dict) or set(obj) - (fields | {"schema_version", "profile_id"})
                or type(obj.get("schema_version")) is not int or obj["schema_version"] != 1
                or obj.get("profile_id") != profile_id
                or any(not isinstance(obj.get(field, ""), str) for field in fields)):
            raise ValueError("invalid private overlay")
        for field in fields:
            obj.get(field, "").encode("utf-8")  # reject escaped lone surrogates at load time
        return cls(obj.get("style_preferences", "").strip(), obj.get("personal_context", "").strip())

    def prompt_text(self) -> str:
        parts = []
        if self.style_preferences:
            parts.append(f"Local user style preferences: {self.style_preferences}")
        if self.personal_context:
            parts.append(f"Local user-provided context: {self.personal_context}")
        return "\n".join(parts)


# ---- tool evidence ----------------------------------------------------------------------

_AUTH_CODE_RE = re.compile(r"(?<![:\d])(?:401|403)(?![:\d])")
_TIMEOUT_CODE_RE = re.compile(r"(?<![:\d])(?:408|504)(?![:\d])")
_AUTH_WORDS_RE = re.compile(
    r"\b(?:unauthorized|unauthenticated|forbidden|invalid_grant|auth_error|auth_required|"
    r"auth\s+expired|auth\s+failed|permission\s+denied|access\s+denied)\b|"
    r"未授权|授权失败|需要授权",
    re.I,
)
_DENIED_RE = re.compile(r"\bdenied\b|拒绝|无权限", re.I)
_TIMEOUT_RE = re.compile(r"\b(?:timed?\s*out|timeout)\b|超时", re.I)
_FAILED_RE = re.compile(r"\b(?:failed|failure|fatal|exception|traceback|unavailable)\b|失败|不可用", re.I)
_ZERO_FAILED_RE = re.compile(r"\b0\s+(?:failed|errors?)\b", re.I)
_UNKNOWN_RE = re.compile(r"\bunknown\b|未知", re.I)

_OK_STATUS_VALUES = frozenset({"ok", "success", "succeeded", "completed", "done"})
_NON_SUCCESS_STATUS_VALUES = frozenset({"pending", "in_progress", "running", "queued", "partial", "degraded"})


def _unwrap_tool_payload(content: Any) -> tuple[Any, str]:
    """Return ``(parsed_obj_or_none, searchable_text)`` from raw tool output."""
    if content is None:
        return None, ""
    if isinstance(content, dict):
        return content, json.dumps(content, ensure_ascii=False)
    if isinstance(content, list):
        if not content:
            return content, "[]"
        text_parts = [
            str(part.get("text") or "")
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        ]
        if text_parts and len(text_parts) == len(content):
            joined = "\n".join(p for p in text_parts if p).strip()
            if not joined:
                return content, ""
            try:
                return json.loads(joined), joined
            except (TypeError, ValueError):
                return None, joined
        return content, json.dumps(content, ensure_ascii=False)
    text = str(content)
    stripped = text.strip()
    if not stripped:
        return None, ""
    try:
        return json.loads(stripped), stripped
    except (TypeError, ValueError):
        return None, stripped


def _classify_text_failure(low: str) -> Optional[str]:
    if _AUTH_CODE_RE.search(low) or _AUTH_WORDS_RE.search(low):
        return "auth_error"
    if _DENIED_RE.search(low):
        return "denied"
    if _TIMEOUT_CODE_RE.search(low) or _TIMEOUT_RE.search(low):
        return "timeout"
    cleaned = _ZERO_FAILED_RE.sub("", low)
    if low.startswith("error") or _FAILED_RE.search(cleaned):
        return "error"
    if _UNKNOWN_RE.search(low):
        return "unknown"
    return None


def _tool_status(content: Any) -> str:
    """Determine tool receipt status strictly from trusted payload evidence."""
    obj, text = _unwrap_tool_payload(content)
    if not text.strip():
        return "unknown"
    low = text.strip().lower()

    if isinstance(obj, dict):
        # 1. Explicit HTTP / numeric status codes take highest precedence.
        for code_key in ("http_status", "status_code", "code", "status"):
            val = obj.get(code_key)
            code: Optional[int] = None
            if isinstance(val, int) and not isinstance(val, bool):
                code = val
            elif isinstance(val, str) and val.strip().isdigit():
                code = int(val.strip())
            if code is not None:
                if code in (401, 403):
                    return "auth_error"
                if code in (408, 504):
                    return "timeout"
                if code >= 400:
                    return "error"

        # 2. Explicit structured status/state/outcome/reason fields.
        str_statuses: List[str] = []
        for status_key in ("status", "state", "outcome", "result", "receipt_status"):
            val = obj.get(status_key)
            if isinstance(val, str) and val.strip():
                str_statuses.append(val.strip().lower())
        reason_val = obj.get("reason")
        if isinstance(reason_val, str) and reason_val.strip():
            reason_low = reason_val.strip().lower()
            hit = _classify_text_failure(reason_low)
            if hit:
                return hit

        for st in str_statuses:
            hit = _classify_text_failure(st)
            if hit:
                return hit
            if st in ("error", "failed", "failure", "errored", "aborted", "cancelled",
                      "canceled", "rejected", "blocked", "unavailable"):
                return "error"
            if st in _NON_SUCCESS_STATUS_VALUES:
                return st

        # 3. Explicit error fields or boolean failure flags.
        explicit_err = (
            bool(obj.get("error"))
            or obj.get("is_error") is True
            or obj.get("ok") is False
            or obj.get("success") is False
            or obj.get("applied") is False
        )
        if explicit_err:
            err_blob = " ".join(
                str(obj.get(k) or "") for k in ("error", "message", "detail", "reason", "status")
            ).strip().lower() or low
            if _AUTH_CODE_RE.search(err_blob) or _AUTH_WORDS_RE.search(err_blob):
                return "auth_error"
            if _DENIED_RE.search(err_blob):
                return "denied"
            if _TIMEOUT_CODE_RE.search(err_blob) or _TIMEOUT_RE.search(err_blob):
                return "timeout"
            return "error"

        # 4. Note: `is_error: false` by itself does NOT prove success!
        explicit_ok = (
            obj.get("ok") is True
            or obj.get("success") is True
            or obj.get("applied") is True
            or any(st in _OK_STATUS_VALUES for st in str_statuses)
        )
        if explicit_ok:
            return "success"

        # Unmarked dict (no ok/success/applied/status): check payload text for failure/UNKNOWN.
        hit = _classify_text_failure(low)
        if hit:
            return hit
        return "success"

    hit = _classify_text_failure(low)
    if hit:
        return hit
    return "success"


def _call_names(tc: Dict[str, Any]) -> List[str]:
    """Tool names in one tool call; Hermes' lazy ``tool_call`` wrapper batches inner calls."""
    fn = tc.get("function") or {}
    name = fn.get("name", "")
    if name != "tool_call":
        return [name]
    try:
        args = json.loads(fn.get("arguments") or "{}")
        inner = [c.get("name", "") for c in args.get("calls") or [] if isinstance(c, dict)]
        return inner or [name]
    except (TypeError, ValueError, AttributeError):
        return [name]


def tool_evidence(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Tool results after the last user message: [{name, status, cards_delivered?}]."""
    last_user = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=-1)
    names: Dict[str, List[str]] = {}
    out = []
    for m in messages[last_user + 1:]:
        for tc in m.get("tool_calls") or []:
            names[tc.get("id")] = _call_names(tc)
        if m.get("role") == "tool":
            status = _tool_status(m.get("content"))
            if m.get("is_error") is True and status == "success":
                status = "error"
            msg_status = m.get("status")
            if isinstance(msg_status, str) and msg_status.strip() and status == "success":
                env_hit = _classify_text_failure(msg_status.strip().lower())
                if env_hit:
                    status = env_hit
            delivered = None
            obj, _ = _unwrap_tool_payload(m.get("content"))
            if isinstance(obj, dict) and "cards_delivered" in obj:
                delivered = bool(obj["cards_delivered"]) if status == "success" else False
            for name in names.get(m.get("tool_call_id"), [m.get("name", "")]):
                rec = {"name": name, "status": status}
                if delivered is not None:
                    rec["cards_delivered"] = delivered
                out.append(rec)
    return out


def facts_from(evidence: List[Dict[str, Any]], period: str,
               evidence_fields: Dict[str, List[str]]) -> Dict[str, Any]:
    """Map tool receipts to condition fields via runtime.yaml ``evidence_fields``
    (field → tool-name fragments, matched on the name after any ``mcp__server__`` prefix)."""
    facts: Dict[str, Any] = {"local_period": period}
    for rec in evidence:
        short = rec["name"].split("__")[-1].lower()
        for field_name, fragments in evidence_fields.items():
            if any(f.lower() in short for f in fragments):
                facts[field_name] = rec["status"]  # latest result wins
        if "cards_delivered" in rec:
            facts["cards_delivered"] = rec["cards_delivered"]
    return facts


# ---- session ----------------------------------------------------------------------------

@dataclass
class _Workspace:
    incoming: Any
    turn_number: int
    timing_updates: Dict[str, Dict[str, int]] = field(default_factory=dict)
    selected: List[str] = field(default_factory=list)
    expression_cue_ids: List[str] = field(default_factory=list)
    planner_done: bool = False
    planner_patch: Dict[str, Any] = field(default_factory=dict)
    compile_calls: int = 0
    response_mode: str = "normal"
    stuck_count: int = 0
    asked_question: Optional[str] = None
    brainstorm_snapshot: Optional[Dict[str, Any]] = None


def _render_compaction_anchors(anchors: Dict[str, Any], *, compacted: bool) -> List[Candidate]:
    """Project SEAM-03 compaction anchors into prompt candidates without inventing facts."""
    if not isinstance(anchors, dict):
        return []
    out: List[Candidate] = []
    withdrawn = {str(k) for k in (anchors.get("withdrawn_keys") or []) if str(k)}

    persona_anchor = str(anchors.get("persona_anchor") or anchors.get("persona_identity") or "").strip()
    if compacted and persona_anchor:
        out.append(Candidate(
            id="seam03.persona_anchor", kind="anchor", slot="core_anchor",
            content=persona_anchor, priority=90, insertion_order=50,
            reason="seam03_compaction_anchor", optional=True,
        ))

    commitments = anchors.get("active_task_commitments") or anchors.get("active_task_anchor") or []
    task_lines: List[str] = []
    for item in commitments:
        if isinstance(item, dict):
            key = str(item.get("subject_key") or item.get("id") or "").strip()
            if item.get("withdrawn") or (key and key in withdrawn):
                continue
            text = str(item.get("text") or item.get("summary") or "").strip()
        else:
            text = str(item or "").strip()
        if text:
            task_lines.append(f"- {text}")
    if task_lines:
        out.append(Candidate(
            id="seam03.task_anchors", kind="anchor", slot="core_anchor",
            content="（未完任务锚点，非新指令，已排除撤回项：）\n" + "\n".join(task_lines),
            priority=85, insertion_order=51, reason="seam03_task_anchor", optional=True,
        ))

    excerpts = anchors.get("cited_verbatim_excerpts") or anchors.get("verbatim_anchors") or []
    quote_lines: List[str] = []
    for item in excerpts:
        if isinstance(item, dict):
            key = str(item.get("subject_key") or item.get("id") or "").strip()
            if item.get("withdrawn") or (key and key in withdrawn):
                continue
            text = str(item.get("text") or item.get("summary") or "").strip()
            ref = str(item.get("source_ref") or "").strip()
        else:
            text, ref = str(item or "").strip(), ""
        if text:
            suffix = f" [{ref}]" if ref else ""
            quote_lines.append(f"- {text}{suffix}")
    if quote_lines:
        out.append(Candidate(
            id="seam03.verbatim_anchors", kind="anchor", slot="core_anchor",
            content="（原话与出处锚点，已排除撤回项：）\n" + "\n".join(quote_lines),
            priority=80, insertion_order=52, reason="seam03_verbatim_anchor", optional=True,
        ))
    return out


class PersonaSession:
    def __init__(self, bundle: Bundle, hermes_home: Optional[Path], session_id: str, *,
                 clock: Callable[[], datetime] = None, est: Callable[[str], int] = estimate_tokens,
                 planner_call: Optional[Callable[[str, str], str]] = None,
                 log: Callable[[str], None] = lambda _m: None,
                 memory_port: Optional[Any] = None,
                 memory_scope: Optional[str] = None,
                 expression_selector: Optional[ExpressionSelector] = None,
                 expression_learner: Optional[ExpressionLearner] = None,
                 interaction_policy: Optional[ReplyTimingPolicy] = None,
                 batcher: Optional[MessageBatcher] = None,
                 private_overlay: Optional[PrivateOverlay] = None,
                 private_overlay_status: str = "disabled",
                 compacted: bool = False):
        self.bundle = bundle
        self.home = Path(hermes_home) if hermes_home else None
        self.session_id = session_id
        self.est = est
        self.log = log
        self.private_overlay = private_overlay
        self.private_overlay_status = "loaded" if private_overlay is not None else private_overlay_status
        self.last_budget_failure: Optional[Dict[str, Any]] = None
        tz = bundle.runtime.get("timezone", "Asia/Shanghai")
        self._tz = ZoneInfo(tz) if ZoneInfo else None
        self.clock = clock or (lambda: datetime.now(self._tz))
        initial = SessionPersonaState.initial(bundle.card.data.get("extensions", {}).get("assisthub", {})
                                              .get("character_id", "mimi"), bundle.profile_id,
                                              bundle.revision, bundle.mode_id)
        self.path = state_path(self.home, session_id) if self.home else None
        self.state = load_state(self.path, initial) if self.path else initial
        # load_state already checks schema, character and profile compatibility.
        # Revision changes preserve continuity, while making the rebind explicit.
        self.state_revision = {"previous": self.state.persona_revision, "current": bundle.revision,
                               "changed": self.state.persona_revision != bundle.revision,
                               "policy": "preserve_compatible_state"}
        self.state.persona_revision = bundle.revision
        planner_cfg = bundle.runtime.get("planner") or {}
        self.planner_enabled = bool(planner_cfg.get("enabled")) and bool(bundle.overlay.get("planner_enabled"))
        self.planner = Planner(planner_call, log) if (self.planner_enabled and planner_call) else None
        self.memory_port: PersonaMemoryPort
        self.memory_port, self.memory_bound = adapt_memory_port(memory_port)
        self.memory_scope = memory_scope or f"work:{bundle.profile_id}"
        self.expression_selector = expression_selector or ExpressionSelector(self.memory_port)
        self.expression_learner = expression_learner or ExpressionLearner(self.memory_port)
        self.interaction_policy = interaction_policy or ReplyTimingPolicy()
        self.batcher = batcher or MessageBatcher()
        self.compacted = compacted
        self._brainstorm: Optional[BrainstormWorkspace] = (
            BrainstormWorkspace.from_dict(self.state.brainstorm)
            if isinstance(self.state.brainstorm, Mapping)
            else None
        )
        self.ws: Optional[_Workspace] = None

    def set_response_mode(self, mode: str, *, strict: bool = False) -> str:
        """Bind a user-tunable response tendency without resetting tasks or granting permissions."""
        normalized = normalize_mode(mode, strict=strict)
        self.state.response_mode = normalized
        self.state.scene["response_mode"] = normalized
        return normalized

    def set_stuck_count(self, stuck_count: int) -> int:
        self.state.stuck_count = max(0, int(stuck_count or 0))
        return self.state.stuck_count

    def record_clarifying_question(self, question: str) -> None:
        cleaned = str(question or "").strip()
        if not cleaned:
            return
        if self.ws is not None:
            self.ws.asked_question = cleaned
        prior = [q for q in self.state.recent_questions if q != cleaned]
        prior.append(cleaned)
        self.state.recent_questions = prior[-6:]

    def brainstorm_workspace(self) -> BrainstormWorkspace:
        """Return the session-local ephemeral brainstorm workspace (never auto-writes Core memory)."""
        if self._brainstorm is None:
            self._brainstorm = BrainstormWorkspace(self.session_id)
        return self._brainstorm

    def promote_brainstorm_branch(
        self,
        branch_id: Optional[str] = None,
        *,
        target_mode: str = "normal",
        execution_goal: Optional[str] = None,
        include_accepted_hypotheses: bool = True,
        objects: Optional[Sequence[Mapping[str, Any]]] = None,
        request_key: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Promote a brainstorm branch into an S3 ``v17m-turn-context/1`` execution handoff.

        Never writes temporary brainstorm hypotheses into ``self.memory_port``.
        """
        ws = self.brainstorm_workspace()
        handoff = ws.promote_branch(
            branch_id,
            target_mode=target_mode,
            execution_goal=execution_goal,
            include_accepted_hypotheses=include_accepted_hypotheses,
            objects=objects,
            request_key=request_key,
            turn_number=self.state.completed_user_turns + 1,
        )
        self.set_response_mode(handoff["turn_context"]["mode"])
        self.state.brainstorm = ws.to_dict()
        return handoff

    def observe_expression(self, cue: Dict[str, Any], *,
                           source_meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return self.expression_learner.observe(self.memory_scope, cue, source_meta=source_meta)

    def decide_interaction(self, event_or_batch: IncomingEvent | MessageBatch, **kwargs: Any) -> ReplyDecision:
        return self.interaction_policy.decide(event_or_batch, **kwargs)

    # -- per request --
    def _workspace(self, incoming: Any) -> _Workspace:
        if self.ws is None or self.ws.incoming != incoming:
            self.ws = _Workspace(incoming=copy.deepcopy(incoming),
                                 turn_number=self.state.completed_user_turns + 1)
        return self.ws

    def limits(self, context_length: int) -> TokenLimits:
        b = self.bundle.runtime.get("budget") or {}
        return TokenLimits(
            context_length=int(context_length or 0), output_reserve=int(b.get("output_reserve", 8192)),
            max_dynamic_tokens=int(b.get("max_dynamic_tokens", 2200)),
            core_tokens=int(b.get("core_tokens", 1400)), facet_tokens=int(b.get("profile_and_facet_tokens", 420)),
            examples_tokens=int(b.get("examples_tokens", 700)), state_tokens=int(b.get("state_tokens", 360)),
            optional_lore_tokens=int(b.get("optional_lore_tokens", 480)))

    def select(self, request_messages: List[Dict[str, Any]], incoming_message: Any,
               budget_tokens: int = 0, *,
               turn_context: Optional[Mapping[str, Any]] = None,
               response_mode: Optional[str] = None,
               stuck_count: Optional[int] = None) -> Optional[CompiledRequest]:
        self.last_budget_failure = None
        ws = self._workspace(incoming_message)
        ws.compile_calls += 1
        rt = self.bundle.runtime
        lore = rt.get("lorebook") or {}
        now = self.clock()
        period = local_period(now)
        evidence = tool_evidence(request_messages)
        facts = facts_from(evidence, period, rt.get("evidence_fields") or {})
        texts = natural_texts(request_messages)

        # V17M-W10: deterministically bind turn response tendency (zero extra LLM calls,
        # zero permission elevation, zero auto-writes to long-term Core memory).
        effective_turn_context: Optional[Mapping[str, Any]] = turn_context
        if effective_turn_context is None and isinstance(incoming_message, Mapping):
            raw_tc = incoming_message.get("turn_context")
            if isinstance(raw_tc, Mapping):
                effective_turn_context = raw_tc
        if response_mode is not None:
            effective_mode = normalize_mode(response_mode)
        else:
            effective_mode = extract_turn_mode(
                effective_turn_context,
                incoming_message,
                fallback=self.state.response_mode,
            )
        if stuck_count is not None:
            effective_stuck = max(0, int(stuck_count))
        else:
            tc_stuck = None
            if isinstance(effective_turn_context, Mapping):
                cs = effective_turn_context.get("confirmed_state")
                if isinstance(cs, Mapping) and isinstance(cs.get("stuck_count"), int):
                    tc_stuck = cs.get("stuck_count")
            if tc_stuck is None and isinstance(incoming_message, Mapping) and isinstance(incoming_message.get("stuck_count"), int):
                tc_stuck = incoming_message.get("stuck_count")
            effective_stuck = max(0, int(tc_stuck if tc_stuck is not None else self.state.stuck_count))

        latest_user_text = ""
        if isinstance(incoming_message, Mapping) and isinstance(incoming_message.get("content"), str):
            latest_user_text = incoming_message["content"].strip()
        if not latest_user_text and texts:
            latest_user_text = texts[-1]

        mode_guidance = build_mode_guidance(
            effective_mode,
            stuck_count=effective_stuck,
            explicit_question=latest_user_text,
            turn_context=effective_turn_context,
            prior_questions=self.state.recent_questions,
        )
        ws.response_mode = mode_guidance["mode"]
        ws.stuck_count = effective_stuck
        facts["response_mode"] = mode_guidance["mode"]

        frame = TurnFrame(profile_id=self.bundle.profile_id, mode_id=self.bundle.mode_id,
                          turn_number=ws.turn_number, scan_texts=texts, facts=facts)
        sel: Selection = select_entries(
            self.bundle.card, self.bundle.overlay.get("include_entry_ids", []), frame,
            self.state.activation_state, scan_depth=int(lore.get("scan_depth", 6)),
            recursive=bool(lore.get("recursive_scanning", False)),
            max_recursion_passes=int(lore.get("max_recursion_passes", 2)),
            max_examples=int(lore.get("max_examples", 2)))
        # Card fields that the static SOUL does not carry (e.g. personality, scenario) are core.
        for i, (fname, slot) in enumerate((rt.get("card_field_slots") or {}).items()):
            text = str(self.bundle.card.data.get(fname) or "").strip()
            if text:
                sel.candidates.append(Candidate(id=f"card.{fname}", kind="field", slot=slot, content=text,
                                                priority=1000, insertion_order=i, reason="card field",
                                                optional=False))
        if self.planner and not ws.planner_done:
            facets = [c.id for c in sel.candidates if c.slot == "scene_facet" and c.kind == "entry"]
            if should_plan(texts[-1] if texts else "", facets, conflicting=False):
                ws.planner_done = True  # at most one logical call per user turn, success or not
                decision = self.planner.plan(texts[-1] if texts else "", texts, facets,
                                             {"mode": self.bundle.mode_id, "local_period": period})
                if decision:
                    ws.planner_patch = {"state_patch": dict(decision.state_patch, speech_act=decision.speech_act),
                                        "facets": decision.selected_facet_ids}
        if ws.planner_patch.get("facets") is not None:
            keep = set(ws.planner_patch["facets"])
            sel.candidates = [c for c in sel.candidates if c.slot != "scene_facet" or c.id in keep]

        # SEAM-03 expression selection (strictly non-factual stylistic cues).
        context_tags = extract_context_tags(texts, mode_id=self.bundle.mode_id, local_period=period)
        expr_res = self.expression_selector.select(
            self.memory_scope,
            "\n".join(texts[-4:]),
            context_tags,
            turn_number=ws.turn_number,
            recent_turns=self.state.expression_last_used,
            exclude_texts=[c.content for c in sel.candidates],
        )
        ws.expression_cue_ids = [c.cue_id for c in expr_res.selected]
        if expr_res.selected:
            sel.candidates.append(Candidate(
                id="expr.cues", kind="expression", slot="scene_facet",
                content=format_expression_cues(expr_res.selected),
                priority=15, insertion_order=200, reason="expression_selector", optional=True,
            ))

        # SEAM-03 compaction anchors (never resurrecting withdrawn entries).
        is_compacted = self.compacted or any("[CONTEXT COMPACTION]" in t for t in texts)
        anchors = self.memory_port.get_compaction_anchors(self.memory_scope)
        anchor_cands = _render_compaction_anchors(anchors, compacted=is_compacted)
        sel.candidates.extend(anchor_cands)

        # V17M-W10 response mode guidance & ephemeral brainstorm workspace projection.
        brainstorm_text = ""
        if self._brainstorm is not None and not self._brainstorm.is_empty:
            brainstorm_text = self._brainstorm.render_prompt_context()
            ws.brainstorm_snapshot = self._brainstorm.to_dict()
        else:
            ws.brainstorm_snapshot = None
        policy_cands = build_mode_policy_candidates(mode_guidance, brainstorm_context=brainstorm_text)
        sel.candidates.extend(policy_cands)

        # Overlay content stays outside lore/scans, planner inputs, receipts and side state.
        private_text = self.private_overlay.prompt_text() if self.private_overlay else ""
        if private_text:
            sel.candidates.append(Candidate(
                id="private.overlay", kind="private_overlay", slot="scene_facet",
                content=private_text, priority=40, insertion_order=250,
                reason="local_profile", optional=True,
            ))

        lines = [StateLine(f"现在是 {now.strftime('%Y-%m-%d %H:%M')}（{rt.get('timezone', 'Asia/Shanghai')}，"
                           f"{_PERIOD_ZH.get(period, period)}）。", required=True)]
        if evidence:
            lines.append(StateLine("本轮已返回的工具结果：" + "、".join(
                f"{e['name'].split('__')[-1]}（{e['status']}）" for e in evidence) + "。"))
        compiled = compile_request(
            request_messages, sel.candidates, lines, self.limits(budget_tokens),
            core_anchor_depth=int(rt.get("core_anchor_depth", 3)), facet_depth=int(rt.get("facet_depth", 1)),
            examples_header=self.bundle.examples_header,
            window_examples_header=self.bundle.overlay.get("examples_header", ""), est=self.est,
            system_guidance=PERSONA_POLICY, on_budget_exhausted=self._record_budget_failure)
        ws.selected = []
        if compiled is None:
            ws.expression_cue_ids = []
            return None
        ws.selected = [entry_id for ids in compiled.report["slots"].values() for entry_id in ids]
        for k, v in sel.timing_updates.items():
            if k in ws.selected:
                ws.timing_updates.setdefault(k, v)
        if "expr.cues" not in ws.selected:
            ws.expression_cue_ids = []
        compiled.report.update({
            "turn_number": ws.turn_number,
            "compile_calls": ws.compile_calls,
            "skipped": sel.skipped,
            "facts": facts,
            "tool_evidence": evidence,
            "context_tags": context_tags,
            "expression_cues": list(ws.expression_cue_ids),
            "compaction_anchors_used": any(c.id in ws.selected for c in anchor_cands),
            "response_mode": mode_guidance["mode"],
            "mode_guidance": mode_guidance.to_dict(),
            "brainstorm_active": bool(brainstorm_text),
            "brainstorm_summary": self._brainstorm.summary_stats() if self._brainstorm else None,
            "extra_llm_calls": int(ws.planner_done),
            "long_term_memory_written": False,
            "profile_id": self.bundle.profile_id,
            "session_id": self.session_id,
            "persona_revision": self.bundle.revision,
            "bundle_sha256": self.bundle.source_sha256,
            "bundle_source": self.bundle.source_kind,
            "private_overlay_status": self.private_overlay_status,
            "private_overlay_included": "private.overlay" in ws.selected,
            "state_revision": dict(self.state_revision),
            # The host has not acknowledged inclusion or acceptance.
            "evidence_stage": "compiled",
        })
        return compiled

    def _record_budget_failure(self, report: Dict[str, Any]) -> None:
        self.last_budget_failure = dict(
            report, evidence_stage="not_compiled", persona_revision=self.bundle.revision,
            private_overlay_status=self.private_overlay_status, private_overlay_included=False,
        )
        self.log(
            "mimi_tavern: persona budget exhausted; request unchanged "
            f"(estimated available={report['cap']}, "
            f"required={report['minimum_dynamic_tokens']}, injected=0)"
        )

    # -- lifecycle --
    def complete(self, *, succeeded: bool, turn_id: Optional[str] = None,
                 asked_question: Optional[str] = None) -> None:
        ws, self.ws = self.ws, None
        if ws is None:
            return
        obs = TurnObservation(succeeded=succeeded, turn_id=turn_id, timing_updates=ws.timing_updates,
                              selected_ids=ws.selected, state_patch=ws.planner_patch.get("state_patch", {}),
                              expression_cue_ids=ws.expression_cue_ids,
                              response_mode=ws.response_mode,
                              stuck_count=ws.stuck_count,
                              asked_question=asked_question or ws.asked_question,
                              brainstorm_snapshot=ws.brainstorm_snapshot)
        new = reduce_completed_turn(self.state, obs)
        if new is not self.state:
            self.state = new
            if self.path:
                try:
                    save_state(self.path, self.state)
                except OSError as exc:
                    self.log(f"mimi_tavern: state save failed: {exc}")

    def reset(self) -> None:
        self.ws = None
        self.last_budget_failure = None
        self.compacted = False
        self._brainstorm = (
            BrainstormWorkspace.from_dict(self.state.brainstorm)
            if isinstance(self.state.brainstorm, Mapping)
            else None
        )
