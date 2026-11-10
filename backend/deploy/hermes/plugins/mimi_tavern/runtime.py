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
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from .card import CharacterCard, parse_card
from .compiler import (CompiledRequest, StateLine, TokenLimits, compile_request, estimate_tokens,
                       natural_texts)
from .lorebook import Candidate, Selection, TurnFrame, select_entries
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
    """What build.py installs per profile as ``persona/bundle.json``."""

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


# ---- tool evidence ----------------------------------------------------------------------

def _tool_status(content: Any) -> str:
    text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
    low = text.lower()
    try:
        obj = json.loads(text)
    except (TypeError, ValueError):
        obj = None
    is_error = (isinstance(obj, dict) and (bool(obj.get("error")) or obj.get("ok") is False
                                           or obj.get("success") is False)) or low.startswith("error")
    if not is_error:
        return "success"
    if any(k in low for k in ("auth", "授权", "401", "403", "invalid_grant", "unauthorized")):
        return "auth_error"
    return "error"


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
            delivered = None
            try:
                obj = json.loads(m.get("content") or "")
                if isinstance(obj, dict) and "cards_delivered" in obj:
                    delivered = bool(obj["cards_delivered"])
            except (TypeError, ValueError):
                pass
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
    planner_done: bool = False
    planner_patch: Dict[str, Any] = field(default_factory=dict)
    compile_calls: int = 0


class PersonaSession:
    def __init__(self, bundle: Bundle, hermes_home: Optional[Path], session_id: str, *,
                 clock: Callable[[], datetime] = None, est: Callable[[str], int] = estimate_tokens,
                 planner_call: Optional[Callable[[str, str], str]] = None,
                 log: Callable[[str], None] = lambda _m: None):
        self.bundle = bundle
        self.home = Path(hermes_home) if hermes_home else None
        self.session_id = session_id
        self.est = est
        self.log = log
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
        self.ws: Optional[_Workspace] = None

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
               budget_tokens: int = 0) -> Optional[CompiledRequest]:
        ws = self._workspace(incoming_message)
        ws.compile_calls += 1
        rt = self.bundle.runtime
        lore = rt.get("lorebook") or {}
        now = self.clock()
        period = local_period(now)
        evidence = tool_evidence(request_messages)
        facts = facts_from(evidence, period, rt.get("evidence_fields") or {})
        texts = natural_texts(request_messages)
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
            facets = [c.id for c in sel.candidates if c.slot == "scene_facet"]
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
        for k, v in sel.timing_updates.items():
            ws.timing_updates.setdefault(k, v)  # first proposal in a turn wins; nothing re-advances
        ws.selected = [c.id for c in sel.candidates]
        lines = [StateLine(f"现在是 {now.strftime('%Y-%m-%d %H:%M')}（{rt.get('timezone', 'Asia/Shanghai')}，"
                           f"{_PERIOD_ZH.get(period, period)}）。", required=True)]
        if evidence:
            lines.append(StateLine("本轮已返回的工具结果：" + "、".join(
                f"{e['name'].split('__')[-1]}（{e['status']}）" for e in evidence) + "。"))
        compiled = compile_request(
            request_messages, sel.candidates, lines, self.limits(budget_tokens),
            core_anchor_depth=int(rt.get("core_anchor_depth", 3)), facet_depth=int(rt.get("facet_depth", 1)),
            examples_header=self.bundle.examples_header,
            window_examples_header=self.bundle.overlay.get("examples_header", ""), est=self.est)
        if compiled is not None:
            compiled.report.update({"turn_number": ws.turn_number, "compile_calls": ws.compile_calls,
                                    "skipped": sel.skipped, "facts": facts,
                                    "profile_id": self.bundle.profile_id, "session_id": self.session_id,
                                    "persona_revision": self.bundle.revision,
                                    "bundle_sha256": self.bundle.source_sha256,
                                    "bundle_source": self.bundle.source_kind,
                                    "state_revision": dict(self.state_revision),
                                    # The host has not acknowledged inclusion or acceptance.
                                    "evidence_stage": "compiled"})
        return compiled

    # -- lifecycle --
    def complete(self, *, succeeded: bool, turn_id: Optional[str] = None) -> None:
        ws, self.ws = self.ws, None
        if ws is None:
            return
        obs = TurnObservation(succeeded=succeeded, turn_id=turn_id, timing_updates=ws.timing_updates,
                              selected_ids=ws.selected, state_patch=ws.planner_patch.get("state_patch", {}))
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
