"""Optional selective planner (PersonaForge-style workspace), OFF by default.

When enabled it may run at most one logical call per user turn, and only for a
critical case: the user says the persona drifted, or two allowed facets conflict.
Its output is a bounded decision summary that can only choose among allowed facet
IDs. Anything else — invalid JSON, unknown facets, tool commands, approval codes,
business writes, new persona rules — is rejected and the deterministic path runs.
No second model call is ever made to repair output.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Sequence

SPEECH_ACTS = {"task_request", "question", "correction", "chitchat", "tease", "closing", "unknown"}
_ALLOWED_KEYS = {"selected_facet_ids", "speech_act", "interaction_goal", "unknown_fields", "state_patch"}
_ALLOWED_PATCH = {"speech_act"}
DRIFT_CUES = ("不像你", "人设", "怎么变了", "像机器", "机械", "不像秘秘", "你变了")

INSTRUCTIONS = (
    "你是角色运行时的场景选择器，只输出一个 JSON 对象，不输出其他文字。"
    "字段：selected_facet_ids（只能从给定的 allowed_facet_ids 里选）、speech_act（"
    + "/".join(sorted(SPEECH_ACTS)) + "）、interaction_goal（简短英文短语）、unknown_fields（字符串数组）、"
    "state_patch（只允许 speech_act）。不要写工具命令、审批码、任务状态或新的人物设定。"
)


@dataclass
class PlannerDecision:
    selected_facet_ids: List[str]
    speech_act: str
    interaction_goal: str
    unknown_fields: List[str]
    state_patch: Dict[str, Any]


def should_plan(latest_user_text: str, candidate_facets: Sequence[str], conflicting: bool) -> bool:
    if conflicting and len(candidate_facets) > 1:
        return True
    return any(cue in (latest_user_text or "") for cue in DRIFT_CUES)


def parse_decision(raw: str, allowed_facets: Sequence[str]) -> PlannerDecision:
    text = (raw or "").strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    obj = json.loads(text)
    if not isinstance(obj, dict):
        raise ValueError("planner output is not an object")
    extra = set(obj) - _ALLOWED_KEYS
    if extra:
        raise ValueError(f"planner output has forbidden keys: {sorted(extra)}")
    facets = obj.get("selected_facet_ids") or []
    if not isinstance(facets, list) or any(f not in allowed_facets for f in facets):
        raise ValueError("planner selected a facet outside the allowed set")
    act = obj.get("speech_act", "unknown")
    if act not in SPEECH_ACTS:
        raise ValueError(f"unknown speech_act {act!r}")
    patch = obj.get("state_patch") or {}
    if not isinstance(patch, dict) or set(patch) - _ALLOWED_PATCH:
        raise ValueError("state_patch may only set speech_act")
    if "speech_act" in patch and patch["speech_act"] not in SPEECH_ACTS:
        raise ValueError("state_patch speech_act invalid")
    unknown = obj.get("unknown_fields") or []
    if not isinstance(unknown, list):
        raise ValueError("unknown_fields must be a list")
    return PlannerDecision(list(facets), act, str(obj.get("interaction_goal") or "")[:80],
                           [str(u) for u in unknown], dict(patch))


class Planner:
    """``call`` is ``(instructions, user_input) -> str``; injected so tests never hit a model."""

    def __init__(self, call: Callable[[str, str], str], log: Callable[[str], None] = lambda _m: None):
        self._call = call
        self._log = log
        self.calls = 0

    def plan(self, latest_user_text: str, recent: Sequence[str], allowed_facets: Sequence[str],
             context: Dict[str, Any]) -> Optional[PlannerDecision]:
        payload = json.dumps({"latest_user_message": latest_user_text, "recent": list(recent)[-4:],
                              "allowed_facet_ids": list(allowed_facets), "context": context},
                             ensure_ascii=False)
        self.calls += 1
        try:
            return parse_decision(self._call(INSTRUCTIONS, payload), allowed_facets)
        except Exception as exc:  # timeout, bad JSON, forbidden content: deterministic path
            self._log(f"mimi_tavern planner fallback: {type(exc).__name__}: {str(exc)[:120]}")
            return None
