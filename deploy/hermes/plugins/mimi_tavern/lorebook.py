"""Deterministic world-info selection: constant/keyword/secondary logic, explicit
conditions, and per-user-turn timing (sticky/cooldown/delay).

Local timing contract (plan §5.2): time is counted in successfully completed user
turns, never in API calls or tool loops. Selection only *proposes* timing updates;
the engine commits them once, when the turn completes.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence

from .card import CharacterCard, LoreEntry


@dataclass
class TurnFrame:
    profile_id: str
    mode_id: str
    turn_number: int  # completed_user_turns + 1
    scan_texts: List[str]  # recent natural-language messages, oldest first
    facts: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Candidate:
    id: str
    kind: str  # "entry" | "example"
    slot: str
    content: str
    priority: int
    insertion_order: int
    reason: str
    depth: Optional[int] = None
    optional: bool = True


@dataclass
class Selection:
    candidates: List[Candidate]
    timing_updates: Dict[str, Dict[str, int]]
    skipped: Dict[str, str]

    def ids(self) -> List[str]:
        return [c.id for c in self.candidates]


# ---- conditions -------------------------------------------------------------------------

_OPS = {
    "eq": lambda a, b: a == b,
    "ne": lambda a, b: a != b,
    "in": lambda a, b: a in (b or []),
    "not_in": lambda a, b: a not in (b or []),
}


def _check_clause(clause: Dict[str, Any], facts: Dict[str, Any]) -> bool:
    name, op = clause.get("field"), clause.get("op", "eq")
    if op not in _OPS:
        raise ValueError(f"unknown condition op {op!r}")
    # A missing field is "not satisfied" — absence is never read as a negative answer.
    if name not in facts or facts[name] is None:
        return False
    return bool(_OPS[op](facts[name], clause.get("value")))


def conditions_met(conditions: Optional[Dict[str, Any]], facts: Dict[str, Any]) -> bool:
    if not conditions:
        return True
    for key in conditions:
        if key not in ("all", "any"):
            raise ValueError(f"conditions support only 'all'/'any', got {key!r}")
    ok = all(_check_clause(c, facts) for c in conditions.get("all", []))
    if ok and conditions.get("any"):
        ok = any(_check_clause(c, facts) for c in conditions["any"])
    return ok


# ---- keywords ---------------------------------------------------------------------------

def _hit(keys: Sequence[str], text: str, case_sensitive: bool) -> List[bool]:
    hay = text if case_sensitive else text.lower()
    return [(k if case_sensitive else k.lower()) in hay for k in keys]


def keys_match(entry_keys: Sequence[str], secondary: Sequence[str], selective: bool, logic: str,
               text: str, case_sensitive: bool = False) -> bool:
    if not entry_keys or not any(_hit(entry_keys, text, case_sensitive)):
        return False
    if not selective or not secondary:
        return True
    hits = _hit(secondary, text, case_sensitive)
    if logic == "AND_ANY":
        return any(hits)
    if logic == "AND_ALL":
        return all(hits)
    if logic == "NOT_ANY":
        return not any(hits)
    if logic == "NOT_ALL":
        return not all(hits)
    raise ValueError(f"unknown selective logic {logic!r}")


# ---- timing -----------------------------------------------------------------------------

def timing_status(entry_id: str, sticky: int, cooldown: int, delay: int, turn: int,
                  state: Dict[str, Dict[str, int]]) -> str:
    """'sticky' (kept active), 'blocked' (delay/cooldown), or 'free'."""
    completed = turn - 1
    if delay and completed < delay:
        return "blocked"
    rec = state.get(entry_id) or {}
    if rec.get("sticky_until", 0) >= turn and rec.get("triggered_turn", 0) < turn:
        return "sticky"
    if rec.get("cooldown_until", 0) >= turn:
        return "blocked"
    return "free"


def timing_update(sticky: int, cooldown: int, turn: int) -> Dict[str, int]:
    active_end = turn + max(sticky, 1) - 1
    rec = {"triggered_turn": turn}
    if sticky:
        rec["sticky_until"] = active_end
    if cooldown:
        rec["cooldown_until"] = active_end + cooldown
    return rec


# ---- selection --------------------------------------------------------------------------

def _scan_text(frame: TurnFrame, scan_depth: int) -> str:
    texts = frame.scan_texts[-scan_depth:] if scan_depth > 0 else []
    return "\n".join(texts)


def _entry_candidate(e: LoreEntry, reason: str) -> Candidate:
    ah = e.assisthub
    return Candidate(
        id=e.id, kind="entry", slot=e.slot, content=e.content, priority=e.priority,
        insertion_order=e.insertion_order, reason=reason, depth=ah.get("depth"),
        optional=not bool(ah.get("core")),
    )


def select_entries(card: CharacterCard, include_ids: Iterable[str], frame: TurnFrame,
                   activation_state: Dict[str, Dict[str, int]], *, scan_depth: int = 6,
                   recursive: bool = False, max_recursion_passes: int = 2,
                   max_examples: int = 2) -> Selection:
    include = set(include_ids)
    text = _scan_text(frame, scan_depth)
    chosen: Dict[str, Candidate] = {}
    updates: Dict[str, Dict[str, int]] = {}
    skipped: Dict[str, str] = {}
    def consider(e: LoreEntry, scan: str, pass_no: int) -> None:
        if e.id in chosen:
            return
        if e.id not in include:
            return
        if not e.enabled:
            skipped[e.id] = "disabled"
            return
        if e.use_regex:
            skipped[e.id] = "use_regex not supported"
            return
        conds = e.assisthub.get("conditions")
        if e.constant:
            if conditions_met(conds, frame.facts):
                chosen[e.id] = _entry_candidate(e, "constant")
            else:
                skipped[e.id] = "conditions not met"
            return
        status = timing_status(e.id, e.sticky, e.cooldown, e.delay, frame.turn_number, activation_state)
        if status == "blocked":
            skipped[e.id] = "delay/cooldown"
            return
        if not conditions_met(conds, frame.facts):
            skipped[e.id] = "conditions not met"
            return
        if status == "sticky":
            chosen[e.id] = _entry_candidate(e, "sticky")
            return
        condition_only = not e.keys and bool(conds)
        if condition_only or keys_match(e.keys, e.secondary_keys, e.selective, e.selective_logic, scan,
                                        e.case_sensitive):
            reason = "conditions" if condition_only else ("keyword" if pass_no == 0 else "recursion")
            chosen[e.id] = _entry_candidate(e, reason)
            if e.sticky or e.cooldown:
                updates[e.id] = timing_update(e.sticky, e.cooldown, frame.turn_number)
        else:
            skipped.setdefault(e.id, "no keyword match")

    for e in card.entries:
        consider(e, text, 0)
    if recursive:
        for pass_no in range(1, max_recursion_passes + 1):
            before = set(chosen)
            extra = "\n".join(c.content for c in chosen.values())
            for e in card.entries:
                if e.id not in chosen:
                    consider(e, extra, pass_no)
            if set(chosen) == before:
                break

    # Examples indexed inside mes_example: same keyword/condition rules, capped count.
    mes = card.data.get("mes_example") or ""
    example_cands: List[Candidate] = []
    for ex in card.assisthub.get("example_index") or []:
        if ex["id"] not in include:
            continue
        if not conditions_met(ex.get("conditions"), frame.facts):
            skipped[ex["id"]] = "conditions not met"
            continue
        keys = ex.get("keys") or []
        if not keys_match(keys, [], False, "AND_ANY", text):
            skipped[ex["id"]] = "no keyword match"
            continue
        snippet = mes[ex["start_char"]:ex["end_char"]].strip()
        example_cands.append(Candidate(
            id=ex["id"], kind="example", slot="examples", content=snippet,
            priority=int(ex.get("priority", 0)), insertion_order=int(ex.get("insertion_order", 100)),
            reason="keyword" if not ex.get("conditions") else "keyword+conditions",
        ))
    for e in [c for c in chosen.values() if c.slot == "examples"]:
        example_cands.append(chosen.pop(e.id))
    example_cands.sort(key=lambda c: (-c.priority, c.insertion_order, c.id))
    for c in example_cands[max_examples:]:
        skipped[c.id] = "max_examples"
        updates.pop(c.id, None)
    chosen_list = list(chosen.values()) + example_cands[:max_examples]
    chosen_list.sort(key=lambda c: (c.insertion_order, c.id))
    return Selection(candidates=chosen_list, timing_updates=updates, skipped=skipped)
