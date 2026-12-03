"""Shared Response Mode Policy (V17M-W10 / SEAM S6).

Thin, strictly deterministic response-tendency helper consumed by:
- ``deploy/hermes/plugins/mimi_tavern/runtime.py`` (PersonaSession turn assembly)
- ``adapters/plugin_gateway/verticals/learning_workflow.py`` (W09 study escalation)

Hard invariants:
1. ``MODES = ("normal", "brainstorm", "study")`` are strictly user-tunable helper
   tendencies bound at turn receipt; switching mode never resets tasks, never creates
   a new session, and NEVER grants permissions or elevates Core/tool authority.
2. Zero extra per-turn classifier LLM calls (100% deterministic pure Python).
3. Zero ``mimi-air`` spawning or parallel runtime creation.
4. Behavioral discipline grounded in GATE (concise, single-focus, non-redundant
   questions), ExploreSelf (respect user's own words and pushback), CoQuest
   (lightweight direction comparison/revisit without forced tree jargon), and
   OpenTutor (shift help strategy when stuck instead of repeating the same question).
"""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping, Sequence
from typing import Any, Dict, List, Optional, Tuple

from .interaction import is_explicit_task_request

POLICY_SCHEMA_VERSION = "v17m-response-mode-policy/1"
TURN_CONTEXT_SCHEMA_VERSION = "v17m-turn-context/1"

MODES: Tuple[str, str, str] = ("normal", "brainstorm", "study")
DEFAULT_MODE = "normal"

# Safe, read-only cue matchers (strictly advisory for tone/strategy — never forced routing).
_EXPLANATION_OR_STUCK_RE = re.compile(
    r"(?:"
    r"不懂|不明白|没听懂|没懂|听不懂|不太懂|搞不懂|卡住|卡壳|不会做|没思路|"
    r"能直接讲|直接告诉我|直接解释|直接给答案|给个例子|举个例子|举例说明|换种方式|提示一下|给点提示|"
    r"\bdon'?t\s+understand\b|\bdo\s+not\s+understand\b|\bconfused\b|\bstuck\b|"
    r"\bexplain\b|\bworked\s+example\b|\bgive\s+(?:me\s+)?an?\s+example\b|"
    r"\bjust\s+tell\s+me\b|\bdirect\s+answer\b|\bgive\s+(?:me\s+)?a\s+hint\b|"
    r"\bshow\s+(?:me\s+)?how\b|\bwalk\s+me\s+through\b"
    r")",
    re.I,
)

_PUSHBACK_RE = re.compile(
    r"(?:"
    r"不接受|别用这[套个种]|不要.*分类|别给我分类|别贴标签|跳过|换个方向|换方向|"
    r"撤回|不是这个意思|别按这个框架|别问了|不用模板|别强加|"
    r"\bdon'?t\s+accept\b|\bdo\s+not\s+accept\b|\breject\b|\bskip\b|"
    r"\bwrong\s+taxonomy\b|\bnot\s+your\s+taxonomy\b|\bdifferent\s+direction\b|"
    r"\bdrop\s+that\b|\bstop\s+asking\b|\bno\s+checklist\b"
    r")",
    re.I,
)

_AMBIGUITY_RE = re.compile(
    r"(?:"
    r"不太确定|拿不准|还在想|不知道选哪|纠结|几个方向|开放|探索一下|头脑风暴|聊聊想法|"
    r"\bnot\s+sure\b|\bunsure\b|\bopen[- ]ended\b|\bbrainstorm\b|\bexplore\b|"
    r"\bwhich\s+direction\b|\btorn\s+between\b|\bweighing\s+options\b"
    r")",
    re.I,
)

_MULTI_QUESTION_SPLIT_RE = re.compile(r"[?？]+")
_NORM_SPACE_RE = re.compile(r"\s+")

_SAFE_ORIGIN_KEYS = (
    "session_id",
    "branch_path",
    "message_id",
    "block_id",
    "expected_state_revision",
    "content_generation",
    "request_key",
)
_SAFE_OBJECT_KEYS = ("kind", "ref_id", "version", "checksum", "title", "source_url")


class ModeGuidance(dict):
    """Deterministic response-policy guidance object.

    Subclasses ``dict`` so both JSON/dict consumers (``guidance["instructions"]``)
    and attribute consumers (``guidance.instructions``) work seamlessly.
    """

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    def to_dict(self) -> Dict[str, Any]:
        return copy.deepcopy(dict(self))


def normalize_mode(mode: Optional[str], *, strict: bool = False) -> str:
    """Normalize a requested response mode into ``MODES``."""
    if mode is None:
        return DEFAULT_MODE
    cleaned = str(mode).strip().lower()
    if not cleaned:
        return DEFAULT_MODE
    if cleaned in MODES:
        return cleaned
    if strict:
        raise ValueError(f"Unsupported response mode {mode!r}; expected one of {MODES}")
    return DEFAULT_MODE


def extract_turn_mode(
    turn_context: Optional[Mapping[str, Any]] = None,
    incoming_message: Optional[Any] = None,
    *,
    fallback: str = DEFAULT_MODE,
) -> str:
    """Bind response mode deterministically at turn receipt from S3 ``turn_context`` or message metadata."""
    candidates: List[Any] = []
    if isinstance(turn_context, Mapping) and "mode" in turn_context:
        candidates.append(turn_context.get("mode"))
    if isinstance(incoming_message, Mapping):
        tc = incoming_message.get("turn_context")
        if isinstance(tc, Mapping) and "mode" in tc:
            candidates.append(tc.get("mode"))
        if "mode" in incoming_message:
            candidates.append(incoming_message.get("mode"))
        meta = incoming_message.get("metadata")
        if isinstance(meta, Mapping) and "mode" in meta:
            candidates.append(meta.get("mode"))
    for raw in candidates:
        if isinstance(raw, str) and raw.strip():
            cleaned = raw.strip().lower()
            if cleaned in MODES:
                return cleaned
    return normalize_mode(fallback)


def detect_explanation_or_stuck_cue(text: Optional[str]) -> bool:
    """Return True when the user explicitly signals confusion, being stuck, or wanting an explanation."""
    s = (text or "").strip()
    return bool(s and _EXPLANATION_OR_STUCK_RE.search(s))


def detect_pushback_cue(text: Optional[str]) -> bool:
    """Return True when the user pushes back on framing, taxonomy, labels, or wants to skip/pivot."""
    s = (text or "").strip()
    return bool(s and _PUSHBACK_RE.search(s))


def detect_ambiguity_cue(text: Optional[str]) -> bool:
    """Return True when the user explicitly frames an open-ended or undecided exploration."""
    s = (text or "").strip()
    return bool(s and _AMBIGUITY_RE.search(s))


def detect_direct_task_cue(text: Optional[str]) -> bool:
    """Return True when the message is a direct task/question that should be answered directly."""
    s = (text or "").strip()
    if not s:
        return False
    if detect_pushback_cue(s) or detect_ambiguity_cue(s):
        return False
    return is_explicit_task_request(s)


def _norm_question(text: str) -> str:
    cleaned = _NORM_SPACE_RE.sub(" ", (text or "").strip().lower())
    return cleaned.strip("?？。.!！,，;； ")


def validate_gate_question(
    question: str,
    prior_questions: Sequence[str] = (),
    *,
    max_chars: int = 160,
) -> Dict[str, Any]:
    """Validate a candidate clarifying question against GATE discipline.

    Rules:
    - Non-empty and concise (<= ``max_chars`` characters).
    - Single-focus (at most one question mark segment; no multi-part interrogation).
    - Non-redundant against ``prior_questions``.
    """
    raw = (question or "").strip()
    if not raw:
        return {"valid": False, "reason": "empty_question"}
    if len(raw) > max_chars:
        return {"valid": False, "reason": "too_long", "length": len(raw), "max_chars": max_chars}
    # Count non-empty question segments (e.g. "A? B?" has 2 questions).
    q_marks = raw.count("?") + raw.count("？")
    if q_marks > 1:
        return {"valid": False, "reason": "multi_question_interrogation", "question_count": q_marks}
    norm = _norm_question(raw)
    prior_norms = {_norm_question(p) for p in prior_questions if str(p or "").strip()}
    if norm in prior_norms:
        return {"valid": False, "reason": "redundant_question"}
    return {"valid": True, "reason": "ok", "normalized": norm}


def _summarize_turn_context(turn_context: Optional[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    """Extract strictly safe, non-authoritative read-only metadata from S3 ``turn_context``.

    Client-supplied host paths, arbitrary instructions, or self-granted permissions
    are intentionally ignored.
    """
    if not isinstance(turn_context, Mapping):
        return None
    raw_origin = turn_context.get("origin")
    origin: Dict[str, Any] = {}
    if isinstance(raw_origin, Mapping):
        for key in _SAFE_ORIGIN_KEYS:
            val = raw_origin.get(key)
            if val is not None and val != "":
                origin[key] = val
    objects: List[Dict[str, Any]] = []
    raw_objects = turn_context.get("objects")
    if isinstance(raw_objects, Sequence) and not isinstance(raw_objects, (str, bytes)):
        for item in raw_objects[:12]:
            if not isinstance(item, Mapping):
                continue
            safe_obj = {k: item[k] for k in _SAFE_OBJECT_KEYS if k in item and item[k] is not None}
            if safe_obj:
                objects.append(safe_obj)
    confirmed_state = turn_context.get("confirmed_state")
    draft_state = turn_context.get("draft_state")
    return {
        "schema_version": str(turn_context.get("schema_version") or TURN_CONTEXT_SCHEMA_VERSION),
        "origin": origin,
        "object_count": len(objects),
        "objects": objects,
        "has_confirmed_state": isinstance(confirmed_state, Mapping) and bool(confirmed_state),
        "has_unconfirmed_draft": draft_state is not None,
    }


def _compute_escalation(
    mode: str,
    *,
    stuck_count: int,
    explanation_requested: bool,
    pushback_detected: bool,
    direct_task: bool,
    ambiguity_detected: bool,
) -> Dict[str, Any]:
    """Deterministically select the response approach and next help moves."""
    if pushback_detected:
        return {
            "stuck_count": stuck_count,
            "effective_stuck": stuck_count,
            "explanation_requested": explanation_requested,
            "pushback_detected": True,
            "direct_task": False,
            "ambiguity_detected": ambiguity_detected,
            "approach": "acknowledge_and_pivot",
            "next_help_moves": ["acknowledge_user_frame", "drop_rejected_labels", "follow_user_direction"],
            "max_questions_per_turn": 0,
            "forbid_repeating_prior_question": True,
        }

    # OpenTutor escalation: explanation request or repeated stuck shifts immediately away from quizzing.
    if stuck_count >= 3:
        moves = ["direct_answer", "step_by_step_walkthrough"]
        if mode == "study":
            moves.append("independent_application_check")
        return {
            "stuck_count": stuck_count,
            "effective_stuck": stuck_count,
            "explanation_requested": explanation_requested,
            "pushback_detected": False,
            "direct_task": direct_task,
            "ambiguity_detected": ambiguity_detected,
            "approach": "direct_answer_and_walkthrough",
            "next_help_moves": moves,
            "max_questions_per_turn": 0,
            "forbid_repeating_prior_question": True,
        }

    if stuck_count == 2 or (explanation_requested and stuck_count >= 1):
        return {
            "stuck_count": stuck_count,
            "effective_stuck": max(stuck_count, 2),
            "explanation_requested": explanation_requested,
            "pushback_detected": False,
            "direct_task": direct_task,
            "ambiguity_detected": ambiguity_detected,
            "approach": "explanation_and_worked_example",
            "next_help_moves": ["plain_explanation", "worked_example", "direct_answer_if_needed"],
            "max_questions_per_turn": 0,
            "forbid_repeating_prior_question": True,
        }

    if explanation_requested:
        return {
            "stuck_count": stuck_count,
            "effective_stuck": max(stuck_count, 1),
            "explanation_requested": True,
            "pushback_detected": False,
            "direct_task": direct_task,
            "ambiguity_detected": ambiguity_detected,
            "approach": "explanation_and_worked_example",
            "next_help_moves": ["plain_explanation", "worked_example", "optional_hint"],
            "max_questions_per_turn": 0,
            "forbid_repeating_prior_question": True,
        }

    if stuck_count == 1:
        return {
            "stuck_count": stuck_count,
            "effective_stuck": 1,
            "explanation_requested": False,
            "pushback_detected": False,
            "direct_task": direct_task,
            "ambiguity_detected": ambiguity_detected,
            "approach": "hint_and_reframe",
            "next_help_moves": ["concrete_hint", "simpler_reframe", "worked_example"],
            "max_questions_per_turn": 0 if mode == "normal" else 1,
            "forbid_repeating_prior_question": True,
        }

    # stuck_count == 0, no pushback, no explicit explanation request.
    if mode == "normal":
        if direct_task and not ambiguity_detected:
            return {
                "stuck_count": 0,
                "effective_stuck": 0,
                "explanation_requested": False,
                "pushback_detected": False,
                "direct_task": True,
                "ambiguity_detected": False,
                "approach": "direct_answer",
                "next_help_moves": ["direct_answer"],
                "max_questions_per_turn": 0,
                "forbid_repeating_prior_question": True,
            }
        return {
            "stuck_count": 0,
            "effective_stuck": 0,
            "explanation_requested": False,
            "pushback_detected": False,
            "direct_task": direct_task,
            "ambiguity_detected": ambiguity_detected,
            "approach": "direct_or_single_clarification",
            "next_help_moves": ["direct_answer", "single_focus_question_only_if_blocked"],
            "max_questions_per_turn": 1,
            "forbid_repeating_prior_question": True,
        }

    if mode == "brainstorm":
        return {
            "stuck_count": 0,
            "effective_stuck": 0,
            "explanation_requested": False,
            "pushback_detected": False,
            "direct_task": direct_task,
            "ambiguity_detected": ambiguity_detected,
            "approach": "co_explore_non_coercive",
            "next_help_moves": [
                "reflect_user_words",
                "propose_tentative_directions",
                "optional_single_focus_question",
            ],
            "max_questions_per_turn": 1,
            "forbid_repeating_prior_question": True,
        }

    # mode == "study"
    return {
        "stuck_count": 0,
        "effective_stuck": 0,
        "explanation_requested": False,
        "pushback_detected": False,
        "direct_task": direct_task,
        "ambiguity_detected": ambiguity_detected,
        "approach": "source_grounded_study",
        "next_help_moves": [
            "source_grounded_explanation",
            "single_focus_understanding_check",
            "shift_to_hint_if_stuck",
        ],
        "max_questions_per_turn": 1,
        "forbid_repeating_prior_question": True,
    }


def _build_directives(
    mode: str,
    escalation: Mapping[str, Any],
    tc_summary: Optional[Mapping[str, Any]],
) -> List[str]:
    directives: List[str] = [
        f"当前回应倾向为 {mode}（用户可随时调整的辅助倾向，不授予额外权限，不重置现有任务）。",
        "明确任务或直接提问直接作答，禁止强行反问盘问。",
        "仅在真正缺关键信息时提出 1 个简短、单焦点、不重复的新问题（GATE 纪律）。",
    ]

    approach = escalation["approach"]
    if approach == "acknowledge_and_pivot":
        directives.append("用户已反问、拒绝分类或要求换方向：立即尊重用户原话并放下被拒标签，不辩解、不强加模板。")
    elif approach == "hint_and_reframe":
        directives.append("用户已卡住 1 次：禁止重复同一问题，改给具体提示或换更简单角度拆解。")
    elif approach == "explanation_and_worked_example":
        directives.append("用户卡住或要求解释：停止追问，直接用通俗语言讲解并给出具体示例，再提供可选轻度确认。")
    elif approach == "direct_answer_and_walkthrough":
        directives.append("用户多次卡住：直接给出完整答案与分步讲解，禁止继续扣住答案或复读旧问题。")

    if mode == "brainstorm":
        directives.append(
            "脑爆倾向：严格区分【用户原话】与【AI 暂定假设】；提出少量可修正方向，允许随时跳过、改口、搁置或回访分支；"
            "不用固定清单或强加术语，临时假设不写入长期记忆；方向明确后可自然转为执行。"
        )
    elif mode == "study":
        directives.append(
            "学习倾向：紧扣已授权材料原话与出处；生成讲义或看一遍不等于掌握；答错或卡住时切换为提示/解释/例题/直接解答，"
            "独立理解后再确认掌握。"
        )

    if tc_summary:
        if tc_summary.get("has_unconfirmed_draft"):
            directives.append("当前包含未确认草稿（draft_state），仅在用户讨论草稿时提及，不得当作已保存确认状态。")
        if tc_summary.get("object_count"):
            directives.append(f"本轮已绑定 {tc_summary['object_count']} 个上下文对象引用，优先围绕已绑定对象续作。")

    return directives


def build_mode_guidance(
    mode: Optional[str],
    *,
    stuck_count: int = 0,
    explicit_question: Optional[str] = None,
    turn_context: Optional[Mapping[str, Any]] = None,
    prior_questions: Sequence[str] = (),
) -> ModeGuidance:
    """Deterministically build compact persona/context instructions and behavioral constraints.

    Parameters
    ----------
    mode:
        Requested mode tendency (``"normal"``, ``"brainstorm"``, ``"study"``). If None/empty,
        falls back to ``turn_context["mode"]`` when valid, else ``"normal"``.
    stuck_count:
        Non-negative count of consecutive stuck/failed attempts on the current concept/step.
    explicit_question:
        Optional latest user utterance or explicit question for deterministic cue detection.
    turn_context:
        Optional S3 ``v17m-turn-context/1`` payload bound at turn receipt (read-only metadata).
    prior_questions:
        Optional recent clarifying questions already asked, used to forbid repetition.
    """
    requested = mode
    if (requested is None or not str(requested).strip()) and isinstance(turn_context, Mapping):
        requested = turn_context.get("mode")
    normalized = normalize_mode(requested)
    fallback_applied = bool(
        requested is not None and str(requested).strip() and str(requested).strip().lower() not in MODES
    )

    safe_stuck = max(0, int(stuck_count or 0))
    question_text = str(explicit_question or "").strip()

    explanation_requested = detect_explanation_or_stuck_cue(question_text)
    pushback_detected = detect_pushback_cue(question_text)
    ambiguity_detected = detect_ambiguity_cue(question_text)
    direct_task = detect_direct_task_cue(question_text)

    tc_summary = _summarize_turn_context(turn_context)
    escalation = _compute_escalation(
        normalized,
        stuck_count=safe_stuck,
        explanation_requested=explanation_requested,
        pushback_detected=pushback_detected,
        direct_task=direct_task,
        ambiguity_detected=ambiguity_detected,
    )
    directives = _build_directives(normalized, escalation, tc_summary)
    instructions = "\n".join(f"- {line}" for line in directives)

    constraints: Dict[str, Any] = {
        "answer_direct_task_directly": True,
        "forbid_forced_interrogation": True,
        "max_questions_per_turn": escalation["max_questions_per_turn"],
        "gate_single_focus_non_redundant": True,
        "never_repeat_same_question": True,
        "shift_approach_when_stuck": True,
        "respect_user_pushback": True,
        "forbid_preset_taxonomy_coercion": True,
        "separate_user_statements_from_ai_hypotheses": True,
        "no_auto_long_term_memory_write": True,
        "turn_bound_tendency_only": True,
        "permissions_granted": [],
        "extra_llm_calls": 0,
        "spawns_mimi_air": False,
    }

    payload: Dict[str, Any] = {
        "schema_version": POLICY_SCHEMA_VERSION,
        "mode": normalized,
        "requested_mode": requested,
        "normalized_fallback": fallback_applied,
        "stuck_count": safe_stuck,
        "approach": escalation["approach"],
        "escalation": escalation,
        "directives": directives,
        "instructions": instructions,
        "constraints": constraints,
        "prior_questions_count": len([p for p in prior_questions if str(p or "").strip()]),
        "turn_context_summary": tc_summary,
        # Explicit top-level safety guarantees for contract consumers & tests.
        "permissions_granted": [],
        "extra_llm_calls": 0,
        "spawns_mimi_air": False,
        "writes_long_term_memory": False,
    }
    return ModeGuidance(payload)


__all__ = [
    "DEFAULT_MODE",
    "MODES",
    "POLICY_SCHEMA_VERSION",
    "TURN_CONTEXT_SCHEMA_VERSION",
    "ModeGuidance",
    "build_mode_guidance",
    "detect_ambiguity_cue",
    "detect_direct_task_cue",
    "detect_explanation_or_stuck_cue",
    "detect_pushback_cue",
    "extract_turn_mode",
    "normalize_mode",
    "validate_gate_question",
]
