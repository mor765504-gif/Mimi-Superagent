"""Clean-room MaiBot-inspired expression learning, source filtering, and selection.

Design principles (VNext15 W03 / SEAM-03):
- Clean-room Python implementation (no GPL code, no QQ runtime, no external deps).
- Expression habits are STRICTLY stylistic cues (``category='persona_expression'``);
  they are never promoted into business facts, task status, schedules, or approvals.
- Source filtering blocks bot self-echoes, raw tool outputs, runtime control tags,
  unauthorized/blocked channels, and business-fact contamination.
- Two-stage selection:
  1. Weighted fast retrieval from ``PersonaMemoryPort.query_expressions`` with tag
     overlap and recency cooldown so the same phrasing does not repeat robotically.
  2. Clean-room character-bigram + token cosine semantic similarity reranking, with
     an optional bounded secondary selector restricted to shortlist IDs.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .memory_port import (
    EXPRESSION_CATEGORY,
    FORBIDDEN_FACT_CATEGORIES,
    ExpressionCandidate,
    PersonaMemoryPort,
)

# Patterns that indicate concrete business state, secrets, or runtime markup —
# never allowed inside stylistic expression cues.
_BUSINESS_FACT_PATTERNS = (
    re.compile(r"<mimi_(?:runtime_context|persona)\b", re.I),
    re.compile(r"\b(?:sk-[a-z0-9]{8,}|bearer\s+\S+|api[_-]?key|password|passwd|secret)\b", re.I),
    re.compile(r"https?://\S+", re.I),
    re.compile(r"(?:邮件已发|日程已写|安排好了|已发送|审批码|已重启|服务器已修好|转账|付款成功|订单已|任务已完成|已批准|已写入)"),
    re.compile(r"\b(?:email\s+sent|calendar\s+updated|approved\s+code|payment\s+confirmed)\b", re.I),
)

_TOKEN_RE = re.compile(r"[a-z0-9_]+|[\u4e00-\u9fff]")

_TAG_HINTS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("late_night", ("熬夜", "通宵", "加班", "晚安", "睡", "困", "凌晨", "半夜")),
    ("correction", ("错了", "不对", "搞错", "记错", "没必要", "更正")),
    ("reassurance", ("累", "烦", "焦虑", "难受", "压力", "头疼", "辛苦")),
    ("playful", ("维秘", "逗", "哈哈", "嘿嘿", "设计", "乖", "可爱")),
    ("maintenance", ("连不上", "vps", "vpn", "节点", "重启", "报错", "日志", "服务")),
    ("work_update", ("日程", "邮件", "待办", "安排", "进度", "汇报", "查一下", "任务")),
    ("greeting", ("在吗", "在不在", "早", "早安", "午安", "晚上好", "hi", "hello")),
)


def extract_context_tags(
    texts: Sequence[str],
    *,
    mode_id: str = "",
    local_period: str = "",
) -> List[str]:
    """Deterministically infer lightweight context tags from recent natural text."""
    joined = "\n".join(texts[-4:]).lower() if texts else ""
    tags: List[str] = []
    if mode_id:
        tags.append(f"mode:{mode_id.lower()}")
    if local_period and local_period != "unknown":
        tags.append(local_period.lower())
    for tag, keywords in _TAG_HINTS:
        if any(kw in joined for kw in keywords):
            if tag not in tags:
                tags.append(tag)
    if not tags:
        tags.append("general")
    return tags


def contains_business_fact_signal(text: str) -> bool:
    """Return True when text looks like a concrete business fact, secret, or markup."""
    if not text:
        return False
    return any(p.search(text) for p in _BUSINESS_FACT_PATTERNS)


@dataclass
class SourceFilterPolicy:
    """Controls which expression observations may be recorded or selected."""

    allowed_sources: Optional[Set[str]] = None
    blocked_sources: Set[str] = field(default_factory=lambda: {"tool_output", "system", "bot_echo", "untrusted"})
    allowed_scopes: Optional[Set[str]] = None
    max_style_chars: int = 160
    max_situation_chars: int = 120

    def evaluate(
        self,
        cue: Dict[str, Any],
        *,
        scope: str = "",
        source_meta: Optional[Dict[str, Any]] = None,
    ) -> Tuple[bool, str]:
        meta = source_meta or {}
        if meta.get("author_is_bot") or cue.get("author_is_bot"):
            return False, "bot_echo_blocked"
        if meta.get("is_tool_output") or cue.get("is_tool_output"):
            return False, "tool_output_blocked"
        if meta.get("is_system_prompt") or cue.get("is_system_prompt"):
            return False, "system_prompt_blocked"
        if meta.get("contains_business_fact") or cue.get("contains_business_fact"):
            return False, "business_fact_blocked"
        if cue.get("is_business_fact") or cue.get("promote_to_business_fact"):
            return False, "business_fact_promotion_blocked"

        category = str(cue.get("category") or cue.get("class") or EXPRESSION_CATEGORY).strip()
        if category in FORBIDDEN_FACT_CATEGORIES or category != EXPRESSION_CATEGORY:
            return False, "invalid_category"

        source_id = str(cue.get("source_id") or cue.get("source_scope") or meta.get("source_id") or "").strip()
        if not source_id:
            return False, "missing_source_id"
        if source_id in self.blocked_sources:
            return False, "source_blocked"
        if self.allowed_sources is not None and source_id not in self.allowed_sources:
            return False, "source_not_allowed"
        if scope and self.allowed_scopes is not None and scope not in self.allowed_scopes:
            return False, "scope_not_allowed"

        situation = str(cue.get("situation") or cue.get("situation_cue") or "").strip()
        style = str(cue.get("style") or cue.get("style_pattern") or "").strip()
        if not situation or not style:
            return False, "empty_cue"
        if len(situation) > self.max_situation_chars or len(style) > self.max_style_chars:
            return False, "cue_too_long"
        if contains_business_fact_signal(situation) or contains_business_fact_signal(style):
            return False, "business_fact_signal_detected"
        return True, "accepted"


class ExpressionLearner:
    """Clean-room situation-style observation recorder backed by SEAM-03 MemoryPort."""

    def __init__(
        self,
        memory_port: PersonaMemoryPort,
        source_filter: Optional[SourceFilterPolicy] = None,
    ) -> None:
        self.memory_port = memory_port
        self.source_filter = source_filter or SourceFilterPolicy()

    def observe(
        self,
        scope: str,
        cue: Dict[str, Any],
        *,
        source_meta: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if not isinstance(cue, dict):
            return {"recorded": False, "reason": "invalid_cue"}
        candidate = dict(cue)
        if not candidate.get("source_id") and source_meta and source_meta.get("source_id"):
            candidate["source_id"] = source_meta["source_id"]
        candidate.setdefault("category", EXPRESSION_CATEGORY)

        ok, reason = self.source_filter.evaluate(candidate, scope=scope, source_meta=source_meta)
        if not ok:
            return {"recorded": False, "reason": reason, "filtered": True}

        # Enforce strict style-only payload before touching the SEAM-03 memory port.
        situation = str(candidate.get("situation") or candidate.get("situation_cue") or "").strip()
        style = str(candidate.get("style") or candidate.get("style_pattern") or "").strip()
        tags = candidate.get("context_tags")
        if tags is None:
            tags = candidate.get("tone_tags") or []
        clean_cue = {
            "cue_id": candidate.get("cue_id", ""),
            "situation": situation,
            "style": style,
            "context_tags": list(tags),
            "source_id": str(candidate.get("source_id") or candidate.get("source_scope") or "").strip(),
            "weight": max(0.1, min(5.0, float(candidate.get("weight", 1.0)))),
            "category": EXPRESSION_CATEGORY,
            "is_business_fact": False,
        }
        if candidate.get("timestamp"):
            clean_cue["timestamp"] = str(candidate["timestamp"]).strip()
        return self.memory_port.record_expression_observation(scope, clean_cue)


def _feature_vector(text: str) -> Counter:
    """Clean-room lexical + CJK character-bigram bag for dependency-free semantic similarity."""
    norm = (text or "").lower().strip()
    if not norm:
        return Counter()
    tokens = _TOKEN_RE.findall(norm)
    feats: Counter = Counter(tokens)
    compact = re.sub(r"\s+", "", norm)
    for i in range(len(compact) - 1):
        feats[f"bg:{compact[i:i + 2]}"] += 1
    return feats


def semantic_similarity(query_text: str, candidate_text: str) -> float:
    """Cosine similarity over tokens and character bigrams in [0.0, 1.0]."""
    va = _feature_vector(query_text)
    vb = _feature_vector(candidate_text)
    if not va or not vb:
        return 0.0
    common = set(va) & set(vb)
    if not common:
        return 0.0
    dot = sum(va[k] * vb[k] for k in common)
    na = math.sqrt(sum(v * v for v in va.values()))
    nb = math.sqrt(sum(v * v for v in vb.values()))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return max(0.0, min(1.0, dot / (na * nb)))


@dataclass
class ExpressionSelectionResult:
    selected: List[ExpressionCandidate]
    considered: int
    filtered_out: int
    scores: Dict[str, float] = field(default_factory=dict)
    secondary_used: bool = False


class ExpressionSelector:
    """Two-stage clean-room expression selector: weighted fast pool + semantic rerank.

    Stage 1: Queries ``PersonaMemoryPort.query_expressions`` and applies read-side
             ``SourceFilterPolicy`` + tag overlap + weight + recency cooldown.
    Stage 2: Reranks fast candidates by clean-room semantic similarity against the
             current conversation context, with optional bounded secondary chooser.
    """

    def __init__(
        self,
        memory_port: PersonaMemoryPort,
        *,
        source_filter: Optional[SourceFilterPolicy] = None,
        secondary_selector: Optional[Callable[[str, Sequence[ExpressionCandidate]], Sequence[str]]] = None,
        semantic_weight: float = 0.55,
        cooldown_turns: int = 2,
    ) -> None:
        self.memory_port = memory_port
        self.source_filter = source_filter or SourceFilterPolicy()
        self.secondary_selector = secondary_selector
        self.semantic_weight = max(0.0, min(1.0, float(semantic_weight)))
        self.cooldown_turns = max(0, int(cooldown_turns))

    def select(
        self,
        scope: str,
        context_text: str,
        context_tags: Sequence[str],
        *,
        turn_number: int = 1,
        pool_limit: int = 12,
        max_selected: int = 2,
        min_score: float = 0.05,
        recent_turns: Optional[Dict[str, int]] = None,
        exclude_texts: Optional[Sequence[str]] = None,
    ) -> ExpressionSelectionResult:
        if max_selected <= 0:
            return ExpressionSelectionResult(selected=[], considered=0, filtered_out=0)

        raw_pool = self.memory_port.query_expressions(scope, list(context_tags), limit=max(pool_limit, max_selected))
        tag_set = {str(t).strip().lower() for t in context_tags if str(t).strip()}
        existing_blob = "\n".join(str(t) for t in (exclude_texts or ()) if t).lower()
        recent_map = recent_turns or {}

        filtered_out = 0
        stage1: List[Tuple[float, ExpressionCandidate]] = []
        for cand in raw_pool:
            if cand.withdrawn:
                filtered_out += 1
                continue
            ok, _reason = self.source_filter.evaluate(cand.to_dict(), scope=scope)
            if not ok:
                filtered_out += 1
                continue
            if existing_blob and cand.style and cand.style.lower() in existing_blob:
                filtered_out += 1
                continue
            cand_tags = {t.lower() for t in cand.context_tags}
            if tag_set and cand_tags:
                tag_overlap = len(tag_set & cand_tags) / max(1, len(tag_set | cand_tags))
            else:
                tag_overlap = 0.0
            norm_weight = min(1.0, max(0.0, cand.weight / 3.0))
            recency_penalty = 0.0
            last_turn = max(cand.last_used_turn, int(recent_map.get(cand.cue_id, 0) or 0))
            if self.cooldown_turns and last_turn > 0:
                gap = turn_number - last_turn
                if 0 <= gap <= self.cooldown_turns:
                    recency_penalty = 0.35 * (self.cooldown_turns - gap + 1) / (self.cooldown_turns + 1)
            fast_score = max(0.0, 0.55 * norm_weight + 0.45 * tag_overlap - recency_penalty)
            stage1.append((fast_score, cand))

        stage1.sort(key=lambda item: (-item[0], item[1].cue_id))
        shortlist = stage1[: max(max_selected * 3, 6)]

        # Stage 2: clean-room semantic similarity reranking.
        query_blob = f"{context_text} {' '.join(sorted(tag_set))}".strip()
        scored: List[Tuple[float, ExpressionCandidate]] = []
        scores_map: Dict[str, float] = {}
        for fast_score, cand in shortlist:
            cand_blob = f"{cand.situation} {cand.style} {' '.join(cand.context_tags)}"
            sem = semantic_similarity(query_blob, cand_blob)
            final = round(
                self.semantic_weight * sem + (1.0 - self.semantic_weight) * fast_score,
                4,
            )
            scores_map[cand.cue_id] = final
            if final >= min_score:
                scored.append((final, cand))

        scored.sort(key=lambda item: (-item[0], item[1].cue_id))
        ranked = [cand for _, cand in scored]

        secondary_used = False
        if self.secondary_selector is not None and len(ranked) > max_selected:
            allowed = {c.cue_id: c for c in ranked[: max_selected * 3]}
            try:
                picked_ids = list(self.secondary_selector(context_text, list(allowed.values())) or [])
                valid_picked = [allowed[cid] for cid in picked_ids if cid in allowed]
                if valid_picked:
                    # Deduplicate while preserving secondary order.
                    seen: Set[str] = set()
                    deduped: List[ExpressionCandidate] = []
                    for c in valid_picked:
                        if c.cue_id not in seen:
                            seen.add(c.cue_id)
                            deduped.append(c)
                    ranked = deduped
                    secondary_used = True
            except Exception:
                # Fail open to deterministic Stage 2 ranking.
                pass

        return ExpressionSelectionResult(
            selected=ranked[:max_selected],
            considered=len(raw_pool),
            filtered_out=filtered_out,
            scores=scores_map,
            secondary_used=secondary_used,
        )


def format_expression_cues(cues: Sequence[ExpressionCandidate]) -> str:
    """Render selected expression cues as a concise, clearly non-factual style hint."""
    if not cues:
        return ""
    lines = ["（以下仅为语气与表达参考，不是业务事实，也不能替代工具回执：）"]
    for c in cues:
        lines.append(f"- 情境「{c.situation}」→ 表达参考：{c.style}")
    return "\n".join(lines)
