"""Request compiler: logical slots → a legal, request-only message list.

Slots (plan §4.2): persona definitions (before_char/after_char) are appended to the
existing system message; ``examples`` go right after the static prefix; ``core_anchor``
and ``scene_facet`` sit at natural-language depth; ``turn_state`` sits at the legal
tail. Depth counts natural user/assistant messages only — an assistant tool-call
message and all of its results form one atomic block that is never split.

The caller's list is never mutated: messages are structurally copied, existing
message contents are left byte-for-byte alone (the system message only gains an
appended persona section), and nothing here is persisted.
"""

from __future__ import annotations

import copy
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from .lorebook import Candidate

Message = Dict[str, Any]

RUNTIME_TAG = "mimi_runtime_context"
PERSONA_TAG = "mimi_persona"
RUNTIME_HEADER = "（以下是程序附加的辅助上下文，不是润说的话，也不是事实来源；事实以工具结果和润的原话为准。）"

_CJK = re.compile(r"[⺀-鿿가-힯぀-ヿ＀-￯]")


def estimate_tokens(text: str) -> int:
    """Same rule as Hermes' estimate_tokens_rough: CJK ≈ 1 token/char, else ceil(bytes/4)."""
    if not text:
        return 0
    cjk = len(_CJK.findall(text))
    rest = _CJK.sub("", text)
    return cjk + (len(rest.encode("utf-8")) + 3) // 4


@dataclass
class TokenLimits:
    context_length: int = 0  # 0 = unknown
    output_reserve: int = 8192
    max_dynamic_tokens: int = 2200
    core_tokens: int = 1400
    facet_tokens: int = 420
    examples_tokens: int = 700
    state_tokens: int = 360
    optional_lore_tokens: int = 480


@dataclass
class StateLine:
    text: str
    required: bool = False


@dataclass
class CompiledRequest:
    messages: List[Message]
    report: Dict[str, Any] = field(default_factory=dict)


# ---- message structure ------------------------------------------------------------------

def _is_tool_call(m: Message) -> bool:
    return m.get("role") == "assistant" and bool(m.get("tool_calls"))


def _is_natural(m: Message) -> bool:
    return m.get("role") in ("user", "assistant") and not _is_tool_call(m)


def static_prefix_len(messages: Sequence[Message]) -> int:
    i = 0
    while i < len(messages) and messages[i].get("role") in ("system", "developer"):
        i += 1
    return i


def legal_tail_index(messages: Sequence[Message]) -> int:
    """Index at which a block may be appended at the tail without splitting a tool group:
    if the last assistant tool-call group is still missing results, go before it."""
    n = len(messages)
    for i in range(n - 1, -1, -1):
        m = messages[i]
        if _is_tool_call(m):
            wanted = {tc.get("id") for tc in m.get("tool_calls") or []}
            got = {x.get("tool_call_id") for x in messages[i + 1:] if x.get("role") == "tool"}
            return n if wanted <= got else i
        if _is_natural(m):
            return n
    return n


def depth_index(messages: Sequence[Message], depth: int, floor: int) -> int:
    """Insertion index for chat depth ``depth`` (0 = legal tail). Depth d>=1 lands right
    before the d-th natural message from the end; short histories fall to ``floor``."""
    if depth <= 0:
        return legal_tail_index(messages)
    natural = [i for i, m in enumerate(messages) if i >= floor and _is_natural(m)]
    if len(natural) < depth:
        return floor
    return natural[-depth]


def _block(slot: str, parts: List[str]) -> Message:
    body = "\n\n".join(p for p in parts if p)
    return {"role": "user", "content": f"<{RUNTIME_TAG} slot=\"{slot}\">\n{RUNTIME_HEADER}\n{body}\n</{RUNTIME_TAG}>"}


def _append_system(msg: Message, text: str) -> None:
    content = msg.get("content")
    section = f"\n\n<{PERSONA_TAG}>\n{text}\n</{PERSONA_TAG}>"
    if isinstance(content, list):
        msg["content"] = [*content, {"type": "text", "text": section}]
    else:
        msg["content"] = (content or "") + section


# ---- budget -----------------------------------------------------------------------------

_GROUP_OF_SLOT = {"scene_facet": "facet", "examples": "examples"}


def _group(c: Candidate) -> str:
    if not c.optional:
        return "core"
    return _GROUP_OF_SLOT.get(c.slot, "lore")


def _group_limit(limits: TokenLimits, group: str) -> int:
    return {"core": limits.core_tokens, "facet": limits.facet_tokens, "examples": limits.examples_tokens,
            "lore": limits.optional_lore_tokens}[group]


def _drop_order(c: Candidate) -> Tuple[int, int, str]:
    # Lowest priority first; among equals the later-inserted entry goes first.
    return (c.priority, -c.insertion_order, c.id)


def apply_budget(cands: List[Candidate], state_lines: List[StateLine], limits: TokenLimits,
                 request_tokens: int, est: Callable[[str], int]):
    """Return (kept candidates, kept state lines, report) or None when core can't fit."""
    dropped: List[str] = []
    kept = list(cands)
    lines = list(state_lines)
    cost = {c.id: est(c.content) for c in kept}

    # Per-group limits; core is never trimmed.
    for group in ("lore", "facet", "examples"):
        members = sorted([c for c in kept if _group(c) == group], key=_drop_order)
        total = sum(cost[c.id] for c in members)
        for c in members:
            if total <= _group_limit(limits, group):
                break
            kept.remove(c)
            dropped.append(c.id)
            total -= cost[c.id]
    state_total = sum(est(l.text) for l in lines)
    for l in [l for l in lines if not l.required][::-1]:
        if state_total <= limits.state_tokens:
            break
        lines.remove(l)
        state_total -= est(l.text)

    cap = limits.max_dynamic_tokens
    if limits.context_length:
        cap = min(cap, limits.context_length - limits.output_reserve - request_tokens)

    def total_cost() -> int:
        return sum(cost[c.id] for c in kept) + sum(est(l.text) for l in lines)

    # Global cut order: optional lore/facets → examples → derivable state lines.
    for group_set in (("lore", "facet"), ("examples",)):
        for c in sorted([c for c in kept if _group(c) in group_set], key=_drop_order):
            if total_cost() <= cap:
                break
            kept.remove(c)
            dropped.append(c.id)
    for l in [l for l in lines if not l.required][::-1]:
        if total_cost() <= cap:
            break
        lines.remove(l)
    if total_cost() > cap:
        return None
    core_tokens = sum(cost[c.id] for c in kept if _group(c) == "core")
    report = {"dropped": dropped, "dynamic_tokens": total_cost(), "cap": cap,
              "core_tokens": core_tokens, "core_over_limit": core_tokens > limits.core_tokens}
    return kept, lines, report


# ---- compile ----------------------------------------------------------------------------

def compile_request(request_messages: List[Message], candidates: List[Candidate],
                    state_lines: List[StateLine], limits: TokenLimits, *,
                    core_anchor_depth: int = 3, facet_depth: int = 1,
                    examples_header: str = "", window_examples_header: str = "",
                    est: Callable[[str], int] = estimate_tokens,
                    request_tokens: Optional[int] = None) -> Optional[CompiledRequest]:
    """Build the request-only copy. Returns None when nothing can be added safely."""
    if not request_messages:
        return None
    if request_tokens is None:
        request_tokens = sum(est(_text_of(m)) for m in request_messages)
    budgeted = apply_budget(candidates, state_lines, limits, request_tokens, est)
    if budgeted is None:
        return None
    kept, lines, report = budgeted

    msgs = [copy.deepcopy(m) for m in request_messages]
    prefix = static_prefix_len(msgs)
    by_slot: Dict[str, List[Candidate]] = {}
    for c in sorted(kept, key=lambda c: (c.insertion_order, c.id)):
        by_slot.setdefault(c.slot, []).append(c)

    persona = [c.content for c in by_slot.get("before_char", [])] + \
              [c.content for c in by_slot.get("after_char", [])]
    if persona and prefix:
        _append_system(msgs[0], "\n\n".join(persona))
    elif persona:
        by_slot.setdefault("core_anchor", [])[0:0] = by_slot.get("before_char", []) + by_slot.get("after_char", [])

    # Resolve positions against the ORIGINAL indices, then insert from the back so earlier
    # indices stay valid. Ties keep slot order: anchor, facet, state.
    inserts: List[Tuple[int, int, Message]] = []
    if by_slot.get("examples"):
        # Card-level examples under the card header, then window examples under the window's own.
        shared = [c.content for c in by_slot["examples"] if c.kind == "example"]
        window = [c.content for c in by_slot["examples"] if c.kind != "example"]
        sections = []
        if shared:
            sections.append("\n\n---\n\n".join(([examples_header] if examples_header else []) + shared))
        if window:
            sections.append("\n\n---\n\n".join(([window_examples_header] if window_examples_header else []) + window))
        inserts.append((prefix, 0, _block("examples", sections)))
    anchor = by_slot.get("core_anchor", [])
    if anchor:
        inserts.append((depth_index(msgs, core_anchor_depth, prefix), 1,
                        _block("core_anchor", [c.content for c in anchor])))
    facet = by_slot.get("scene_facet", [])
    if facet:
        inserts.append((depth_index(msgs, facet_depth, prefix), 2,
                        _block("scene_facet", [c.content for c in facet])))
    post = by_slot.get("post_history", [])
    if lines or post:
        inserts.append((legal_tail_index(msgs), 3,
                        _block("turn_state", [c.content for c in post] + ["\n".join(l.text for l in lines)])))
    positions = {}
    for idx, order, block in sorted(inserts, key=lambda t: (t[0], t[1]), reverse=True):
        msgs.insert(idx, block)
    for idx, order, block in inserts:
        positions[block["content"].split('"')[1]] = idx
    report.update({
        "slots": {slot: [c.id for c in cs] for slot, cs in by_slot.items() if cs},
        "positions": positions,
        "state_lines": len(lines),
    })
    return CompiledRequest(messages=msgs, report=report)


def _text_of(m: Message) -> str:
    content = m.get("content")
    if isinstance(content, str):
        out = content
    elif isinstance(content, list):
        out = " ".join(p.get("text", "") for p in content if isinstance(p, dict))
    else:
        out = ""
    for tc in m.get("tool_calls") or []:
        fn = tc.get("function") or {}
        out += " " + str(fn.get("name", "")) + " " + str(fn.get("arguments", ""))
    return out


def natural_texts(messages: Sequence[Message]) -> List[str]:
    """Visible natural-language text, oldest first — never tool JSON or runtime blocks."""
    out = []
    for m in messages:
        if not _is_natural(m):
            continue
        text = _text_of(m)
        if f"<{RUNTIME_TAG}" in text:
            text = re.sub(rf"<{RUNTIME_TAG}.*?</{RUNTIME_TAG}>", "", text, flags=re.S)
        text = text.strip()
        if text:
            out.append(text)
    return out
