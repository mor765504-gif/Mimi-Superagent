"""Clean-room MaiBot-inspired message batching and reply timing policy.

Hard safety invariants (VNext15 W03 / SEAM-03):
1. Explicit 1:1 user task requests MUST NEVER be dropped by any probabilistic gate.
2. Scheduled reminders / alerts MUST be distinguished from proactive group chitchat
   (reminders are never dropped by group-chat silence gates; quiet hours may defer
   non-urgent notifications explicitly without silent discard).
3. Message batching merges rapid consecutive user turns without losing any message
   IDs, text, or attachments, and flushes immediately on explicit commands, reminders,
   or approval codes.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Tuple


class InteractionKind(str, Enum):
    DIRECT_1ON1 = "direct_1on1"
    REMINDER = "reminder"
    GROUP_MENTION = "group_mention"
    GROUP_PROACTIVE = "group_proactive"


_APPROVAL_CODE_RE = re.compile(r"^\s*\d{6}\s*$")
_COMMAND_RE = re.compile(r"^\s*/[a-zA-Z0-9_-]+")
_URL_RE = re.compile(r"https?://\S+", re.I)

_TASK_VERBS = (
    # Chinese task/action cues
    "帮我", "麻烦", "请", "查一下", "查下", "看看", "安排", "提醒", "重启", "发送",
    "发邮件", "写一下", "生成", "分析", "整理", "打包", "总结", "搜一下", "搜索",
    "记住", "忘记", "取消", "确认", "批准", "执行", "修复", "排查", "对比", "比价",
    "转链接", "记一下", "日程", "待办", "邮件", "怎么还没", "几点", "有没有",
    # English task/action cues
    "help me", "please", "check", "schedule", "remind", "restart", "send",
    "analyze", "summarize", "search", "remember", "forget", "cancel", "confirm",
    "approve", "fix", "debug", "compare", "create", "update", "delete", "run ",
)


def is_explicit_task_request(text: str) -> bool:
    """Detect whether a user message contains an explicit request, question, command, or code."""
    s = (text or "").strip()
    if not s:
        return False
    if _APPROVAL_CODE_RE.match(s) or _COMMAND_RE.match(s) or _URL_RE.search(s):
        return True
    if "?" in s or "？" in s:
        return True
    low = s.lower()
    return any(verb in low for verb in _TASK_VERBS)


@dataclass
class IncomingEvent:
    """One inbound chat event before batching / reply timing."""

    message_id: str
    conversation_id: str
    sender_id: str
    text: str
    timestamp: float
    kind: InteractionKind = InteractionKind.DIRECT_1ON1
    channel_id: str = "default"
    explicit_request: bool = False
    urgent: bool = False
    topic_relevance: float = 0.5
    attachments: List[Dict[str, Any]] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)
    response_mode: Optional[str] = None


def classify_turn_interaction(
    text: str,
    *,
    mode: str = "normal",
    stuck_count: int = 0,
    turn_context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Deterministic, zero-LLM advisory summary for a user turn under the shared response policy.

    Never drops 1:1 messages, never grants permissions, and never forces keyword routing.
    """
    from .mode_policy import build_mode_guidance

    guidance = build_mode_guidance(
        mode,
        stuck_count=stuck_count,
        explicit_question=text,
        turn_context=turn_context,
    )
    esc = guidance["escalation"]
    return {
        "mode": guidance["mode"],
        "is_explicit_task": is_explicit_task_request(text),
        "approach": guidance["approach"],
        "max_questions_per_turn": esc["max_questions_per_turn"],
        "pushback_detected": esc["pushback_detected"],
        "explanation_requested": esc["explanation_requested"],
        "extra_llm_calls": 0,
        "permissions_granted": [],
    }


@dataclass
class MessageBatch:
    """One or more consecutive events coalesced into a single turn input."""

    conversation_id: str
    sender_id: str
    channel_id: str
    kind: InteractionKind
    events: List[IncomingEvent]
    merged_text: str
    message_ids: List[str]
    started_at: float
    flushed_at: float
    flush_reason: str

    @property
    def has_explicit_task(self) -> bool:
        return any(e.explicit_request or is_explicit_task_request(e.text) for e in self.events)

    @property
    def attachments(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for e in self.events:
            if e.attachments:
                out.extend(e.attachments)
        return out


class MessageBatcher:
    """Clean-room debounce batcher for rapid multi-message user bursts.

    Buffers consecutive messages per ``(channel_id, conversation_id, sender_id)``
    and flushes when the debounce window expires, max batch size/wait is reached,
    or an immediate-flush event arrives (reminder, command, approval code, urgent).
    Never silently discards events.
    """

    def __init__(
        self,
        *,
        batch_window_seconds: float = 2.5,
        max_wait_seconds: float = 6.0,
        max_batch_size: int = 8,
    ) -> None:
        self.batch_window_seconds = max(0.0, float(batch_window_seconds))
        self.max_wait_seconds = max(self.batch_window_seconds, float(max_wait_seconds))
        self.max_batch_size = max(1, int(max_batch_size))
        self._buffers: Dict[Tuple[str, str, str], List[IncomingEvent]] = {}

    def _key(self, event: IncomingEvent) -> Tuple[str, str, str]:
        return (event.channel_id, event.conversation_id, event.sender_id)

    def _needs_immediate_flush(self, event: IncomingEvent) -> Optional[str]:
        if event.kind == InteractionKind.REMINDER:
            return "reminder_immediate"
        if event.urgent:
            return "urgent_immediate"
        if _APPROVAL_CODE_RE.match(event.text or ""):
            return "approval_code_immediate"
        if _COMMAND_RE.match(event.text or ""):
            return "command_immediate"
        return None

    def _build_batch(self, events: List[IncomingEvent], flushed_at: float, reason: str) -> MessageBatch:
        first = events[0]
        # Preserve highest-priority interaction kind in the batch (never downgrade 1:1/reminder).
        priority = {
            InteractionKind.REMINDER: 4,
            InteractionKind.DIRECT_1ON1: 3,
            InteractionKind.GROUP_MENTION: 2,
            InteractionKind.GROUP_PROACTIVE: 1,
        }
        kind = max((e.kind for e in events), key=lambda k: priority[k])
        merged = "\n".join(e.text.strip() for e in events if e.text and e.text.strip())
        return MessageBatch(
            conversation_id=first.conversation_id,
            sender_id=first.sender_id,
            channel_id=first.channel_id,
            kind=kind,
            events=list(events),
            merged_text=merged,
            message_ids=[e.message_id for e in events],
            started_at=first.timestamp,
            flushed_at=flushed_at,
            flush_reason=reason,
        )

    def add(self, event: IncomingEvent, *, now: Optional[float] = None) -> Optional[MessageBatch]:
        """Add an event. Returns a flushed ``MessageBatch`` if ready, else ``None``."""
        ts = event.timestamp if now is None else float(now)
        key = self._key(event)
        buf = self._buffers.setdefault(key, [])

        # If existing buffered events already aged past the debounce window, flush them
        # FIRST? No — keep single-return clarity: if gap exceeds batch_window, combine
        # only events within window; callers wanting separate flush call flush_ready(now).
        buf.append(event)

        immediate = self._needs_immediate_flush(event)
        if immediate is not None:
            return self._build_batch(self._buffers.pop(key), ts, immediate)
        if len(buf) >= self.max_batch_size:
            return self._build_batch(self._buffers.pop(key), ts, "max_batch_size")
        if (ts - buf[0].timestamp) >= self.max_wait_seconds:
            return self._build_batch(self._buffers.pop(key), ts, "max_wait_exceeded")
        return None

    def flush_ready(self, now: float) -> List[MessageBatch]:
        """Flush every buffer whose debounce window or max wait has elapsed."""
        ready: List[MessageBatch] = []
        for key in list(self._buffers):
            buf = self._buffers[key]
            if not buf:
                self._buffers.pop(key, None)
                continue
            since_last = now - buf[-1].timestamp
            since_first = now - buf[0].timestamp
            if since_last >= self.batch_window_seconds or since_first >= self.max_wait_seconds:
                reason = "debounce_window" if since_last >= self.batch_window_seconds else "max_wait_exceeded"
                ready.append(self._build_batch(self._buffers.pop(key), now, reason))
        return ready

    def flush_all(self, now: float) -> List[MessageBatch]:
        """Force-flush all buffered messages (e.g. on shutdown or explicit turn boundary)."""
        out: List[MessageBatch] = []
        for key in list(self._buffers):
            buf = self._buffers.pop(key)
            if buf:
                out.append(self._build_batch(buf, now, "force_flush"))
        return out

    def pending_count(self) -> int:
        return sum(len(buf) for buf in self._buffers.values())


@dataclass
class ReplyDecision:
    """Structured output of ReplyTimingPolicy — auditable and never opaque."""

    should_reply: bool
    category: str  # "direct_reply" | "reminder" | "group_mention" | "proactive_group" | "deferred_reminder" | "skip"
    delay_seconds: float
    probability: float
    reason: str
    bypassed_gate: bool = False
    is_proactive_group: bool = False
    deferred: bool = False


class ReplyTimingPolicy:
    """Clean-room reply timing & proactive willingness gate.

    - 1:1 explicit tasks (and default 1:1 messages) ALWAYS bypass any probabilistic gate.
    - Reminders are explicitly classified as ``category='reminder'`` (never proactive group
      chat) and are never silently dropped by probabilistic gates; quiet hours only defer
      non-urgent reminder notifications explicitly.
    - Only ``InteractionKind.GROUP_PROACTIVE`` uses probabilistic willingness + cooldown +
      consecutive-reply caps.
    """

    def __init__(
        self,
        *,
        base_proactive_prob: float = 0.25,
        min_proactive_interval_seconds: float = 45.0,
        max_consecutive_proactive: int = 2,
        max_delay_seconds: float = 3.0,
        rng: Optional[Callable[[], float]] = None,
    ) -> None:
        self.base_proactive_prob = max(0.0, min(1.0, float(base_proactive_prob)))
        self.min_proactive_interval_seconds = max(0.0, float(min_proactive_interval_seconds))
        self.max_consecutive_proactive = max(0, int(max_consecutive_proactive))
        self.max_delay_seconds = max(0.0, float(max_delay_seconds))
        self._rng = rng or (lambda: 0.5)

    def _natural_delay(self, text: str, *, fast: bool = False) -> float:
        if self.max_delay_seconds <= 0.0:
            return 0.0
        length = len((text or "").strip())
        raw = (0.15 if fast else 0.4) + min(length, 200) * (0.004 if fast else 0.01)
        return round(min(self.max_delay_seconds, raw), 3)

    def decide(
        self,
        event_or_batch: IncomingEvent | MessageBatch,
        *,
        now: Optional[float] = None,
        in_quiet_hours: bool = False,
        last_proactive_reply_at: Optional[float] = None,
        consecutive_proactive_replies: int = 0,
    ) -> ReplyDecision:
        if isinstance(event_or_batch, MessageBatch):
            kind = event_or_batch.kind
            text = event_or_batch.merged_text
            explicit = event_or_batch.has_explicit_task
            urgent = any(e.urgent for e in event_or_batch.events)
            relevance = max((e.topic_relevance for e in event_or_batch.events), default=0.5)
            ts = event_or_batch.flushed_at if now is None else float(now)
        else:
            kind = event_or_batch.kind
            text = event_or_batch.text
            explicit = event_or_batch.explicit_request or is_explicit_task_request(text)
            urgent = event_or_batch.urgent
            relevance = event_or_batch.topic_relevance
            ts = event_or_batch.timestamp if now is None else float(now)

        # 1. HARD INVARIANT: 1:1 user messages / explicit tasks are NEVER dropped by any gate.
        if kind == InteractionKind.DIRECT_1ON1:
            reason = (
                "direct_1on1_explicit_task_never_dropped"
                if explicit
                else "direct_1on1_always_reply"
            )
            return ReplyDecision(
                should_reply=True,
                category="direct_reply",
                delay_seconds=self._natural_delay(text, fast=True),
                probability=1.0,
                reason=reason,
                bypassed_gate=True,
                is_proactive_group=False,
            )

        # 2. HARD INVARIANT: Reminders are distinct from proactive group chat.
        # Quiet hours may defer non-urgent reminder notification, never silently discard.
        if kind == InteractionKind.REMINDER:
            if in_quiet_hours and not urgent:
                return ReplyDecision(
                    should_reply=False,
                    category="deferred_reminder",
                    delay_seconds=0.0,
                    probability=1.0,
                    reason="reminder_deferred_quiet_hours",
                    bypassed_gate=True,
                    is_proactive_group=False,
                    deferred=True,
                )
            return ReplyDecision(
                should_reply=True,
                category="reminder",
                delay_seconds=0.0,
                probability=1.0,
                reason="reminder_urgent_delivery" if urgent else "reminder_scheduled_delivery",
                bypassed_gate=True,
                is_proactive_group=False,
            )

        # 3. Group @mention: directly addressed -> reply reliably.
        if kind == InteractionKind.GROUP_MENTION:
            return ReplyDecision(
                should_reply=True,
                category="group_mention",
                delay_seconds=self._natural_delay(text, fast=True),
                probability=1.0,
                reason="group_explicit_mention",
                bypassed_gate=True,
                is_proactive_group=False,
            )

        # 4. Proactive group chat (unmentioned ambient message): probabilistic gate applies ONLY here.
        if in_quiet_hours:
            return ReplyDecision(
                should_reply=False,
                category="skip",
                delay_seconds=0.0,
                probability=0.0,
                reason="proactive_group_quiet_hours",
                bypassed_gate=False,
                is_proactive_group=True,
            )
        if consecutive_proactive_replies >= self.max_consecutive_proactive:
            return ReplyDecision(
                should_reply=False,
                category="skip",
                delay_seconds=0.0,
                probability=0.0,
                reason="proactive_group_consecutive_cap",
                bypassed_gate=False,
                is_proactive_group=True,
            )
        if last_proactive_reply_at is not None and (ts - last_proactive_reply_at) < self.min_proactive_interval_seconds:
            return ReplyDecision(
                should_reply=False,
                category="skip",
                delay_seconds=0.0,
                probability=0.0,
                reason="proactive_group_cooldown",
                bypassed_gate=False,
                is_proactive_group=True,
            )

        rel = max(0.0, min(1.0, float(relevance)))
        effective_prob = round(min(0.95, self.base_proactive_prob * (0.4 + 1.2 * rel)), 4)
        roll = float(self._rng())
        if roll < effective_prob:
            return ReplyDecision(
                should_reply=True,
                category="proactive_group",
                delay_seconds=self._natural_delay(text, fast=False),
                probability=effective_prob,
                reason="proactive_group_gate_passed",
                bypassed_gate=False,
                is_proactive_group=True,
            )
        return ReplyDecision(
            should_reply=False,
            category="skip",
            delay_seconds=0.0,
            probability=effective_prob,
            reason="proactive_group_gate_skipped",
            bypassed_gate=False,
            is_proactive_group=True,
        )
