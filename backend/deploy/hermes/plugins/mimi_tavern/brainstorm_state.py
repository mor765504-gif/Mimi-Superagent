"""Non-Coercive Brainstorm Workspace & Ephemeral Branch State (V17M-W10 / SEAM S6).

Design principles (ExploreSelf + CoQuest + GATE behavioral lessons):
- Explicitly separate:
  1. ``user_statements``: exact user words + message anchor refs (never rewritten by AI).
  2. ``ai_hypotheses``: clearly labeled tentative AI suggestions (never treated as facts).
  3. Lightweight exploration branches (``open | active | parked | promoted``) anchored
     to ``(session_id, branch_path, message_id)``.
- Support natural exploration transitions:
  - switching directions freely
  - skipping or rejecting preset labels / taxonomies without friction
  - parking and revisiting earlier branches without losing context
  - comparing directions lightly (no mandatory tree jargon or rigid checklists)
  - promoting a chosen branch cleanly into an S3 ``v17m-turn-context/1`` execution handoff
- Hard memory isolation invariant:
  - Ephemeral exploration branches and AI hypotheses NEVER auto-write into long-term
    Core memory or ``persona_expression`` stores.
"""

from __future__ import annotations

import copy
import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .mode_policy import MODES, TURN_CONTEXT_SCHEMA_VERSION, normalize_mode

BRAINSTORM_SCHEMA_VERSION = 1
BRANCH_STATUSES: Tuple[str, ...] = ("open", "active", "parked", "promoted")
HYPOTHESIS_STATUSES: Tuple[str, ...] = ("tentative", "accepted", "rejected", "superseded")
STATEMENT_KINDS: Tuple[str, ...] = ("statement", "correction", "pushback", "question", "preference")
LONG_TERM_MEMORY_POLICY = "ephemeral_session_only"

_SAFE_OBJECT_KEYS = ("kind", "ref_id", "version", "checksum", "title", "source_url")
_ALLOWED_OBJECT_KINDS = frozenset(
    {"material", "artifact", "source", "control_state", "plugin_tool", "agent_result"}
)


def _require_non_empty(value: str, field_name: str) -> str:
    cleaned = str(value or "").strip()
    if not cleaned:
        raise ValueError(f"{field_name} must be a non-empty string")
    return cleaned


def _sanitize_object_ref(raw: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    """Keep only frozen S3 object-locator fields; never copy host paths or permissions."""
    if not isinstance(raw, Mapping):
        return None
    kind = str(raw.get("kind") or "").strip()
    ref_id = str(raw.get("ref_id") or "").strip()
    if not kind or not ref_id or kind not in _ALLOWED_OBJECT_KINDS:
        return None
    out: Dict[str, Any] = {"kind": kind, "ref_id": ref_id}
    for key in _SAFE_OBJECT_KEYS:
        if key in ("kind", "ref_id"):
            continue
        val = raw.get(key)
        if val is not None and val != "":
            out[key] = str(val)
    return out


@dataclass
class MessageAnchor:
    """Canonical S3-aligned anchor tying brainstorm state to a real conversation message."""

    session_id: str
    branch_path: str
    message_id: str
    block_id: Optional[str] = None
    expected_state_revision: int = 0
    content_generation: int = 0
    request_key: Optional[str] = None

    def __post_init__(self) -> None:
        self.session_id = _require_non_empty(self.session_id, "session_id")
        self.branch_path = _require_non_empty(self.branch_path, "branch_path")
        self.message_id = _require_non_empty(self.message_id, "message_id")
        if self.block_id is not None:
            self.block_id = str(self.block_id).strip() or None
        self.expected_state_revision = max(0, int(self.expected_state_revision or 0))
        self.content_generation = max(0, int(self.content_generation or 0))
        if self.request_key is not None:
            self.request_key = str(self.request_key).strip() or None

    @property
    def triple(self) -> Tuple[str, str, str]:
        return (self.session_id, self.branch_path, self.message_id)

    def to_origin_dict(self, *, request_key_override: Optional[str] = None) -> Dict[str, Any]:
        origin: Dict[str, Any] = {
            "session_id": self.session_id,
            "branch_path": self.branch_path,
            "message_id": self.message_id,
            "expected_state_revision": self.expected_state_revision,
            "content_generation": self.content_generation,
        }
        if self.block_id:
            origin["block_id"] = self.block_id
        rk = (request_key_override or self.request_key or "").strip()
        if rk:
            origin["request_key"] = rk
        return origin

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "MessageAnchor":
        return cls(
            session_id=str(raw["session_id"]),
            branch_path=str(raw["branch_path"]),
            message_id=str(raw["message_id"]),
            block_id=raw.get("block_id"),
            expected_state_revision=int(raw.get("expected_state_revision", 0) or 0),
            content_generation=int(raw.get("content_generation", 0) or 0),
            request_key=raw.get("request_key"),
        )


@dataclass
class UserStatement:
    """Exact user wording with immutable provenance anchor."""

    statement_id: str
    verbatim_text: str
    anchor: MessageAnchor
    branch_id: Optional[str] = None
    kind: str = "statement"
    withdrawn: bool = False
    superseded_by: Optional[str] = None
    recorded_at_turn: int = 0

    def __post_init__(self) -> None:
        self.statement_id = _require_non_empty(self.statement_id, "statement_id")
        if not isinstance(self.verbatim_text, str) or not self.verbatim_text.strip():
            raise ValueError("verbatim_text must be a non-empty string")
        if self.kind not in STATEMENT_KINDS:
            raise ValueError(f"Unsupported statement kind {self.kind!r}")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "statement_id": self.statement_id,
            "verbatim_text": self.verbatim_text,
            "anchor": self.anchor.to_dict(),
            "branch_id": self.branch_id,
            "kind": self.kind,
            "withdrawn": self.withdrawn,
            "superseded_by": self.superseded_by,
            "recorded_at_turn": self.recorded_at_turn,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "UserStatement":
        return cls(
            statement_id=str(raw["statement_id"]),
            verbatim_text=str(raw["verbatim_text"]),
            anchor=MessageAnchor.from_dict(raw["anchor"]),
            branch_id=raw.get("branch_id"),
            kind=str(raw.get("kind") or "statement"),
            withdrawn=bool(raw.get("withdrawn", False)),
            superseded_by=raw.get("superseded_by"),
            recorded_at_turn=int(raw.get("recorded_at_turn", 0) or 0),
        )


@dataclass
class AiHypothesis:
    """Clearly labeled tentative AI suggestion — strictly separate from user facts."""

    hypothesis_id: str
    summary: str
    branch_id: str
    anchor: MessageAnchor
    label: str = "tentative_ai_hypothesis"
    status: str = "tentative"
    rationale: str = ""
    rejection_reason: Optional[str] = None
    rejected_by_statement_id: Optional[str] = None
    ephemeral: bool = True
    recorded_at_turn: int = 0

    def __post_init__(self) -> None:
        self.hypothesis_id = _require_non_empty(self.hypothesis_id, "hypothesis_id")
        self.summary = _require_non_empty(self.summary, "summary")
        self.branch_id = _require_non_empty(self.branch_id, "branch_id")
        if self.status not in HYPOTHESIS_STATUSES:
            raise ValueError(f"Unsupported hypothesis status {self.status!r}")
        # Invariant: AI exploration hypotheses are always ephemeral; never auto-promoted to Core memory.
        self.ephemeral = True

    def to_dict(self) -> Dict[str, Any]:
        return {
            "hypothesis_id": self.hypothesis_id,
            "summary": self.summary,
            "branch_id": self.branch_id,
            "anchor": self.anchor.to_dict(),
            "label": self.label,
            "status": self.status,
            "rationale": self.rationale,
            "rejection_reason": self.rejection_reason,
            "rejected_by_statement_id": self.rejected_by_statement_id,
            "ephemeral": True,
            "recorded_at_turn": self.recorded_at_turn,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "AiHypothesis":
        return cls(
            hypothesis_id=str(raw["hypothesis_id"]),
            summary=str(raw["summary"]),
            branch_id=str(raw["branch_id"]),
            anchor=MessageAnchor.from_dict(raw["anchor"]),
            label=str(raw.get("label") or "tentative_ai_hypothesis"),
            status=str(raw.get("status") or "tentative"),
            rationale=str(raw.get("rationale") or ""),
            rejection_reason=raw.get("rejection_reason"),
            rejected_by_statement_id=raw.get("rejected_by_statement_id"),
            ephemeral=True,
            recorded_at_turn=int(raw.get("recorded_at_turn", 0) or 0),
        )


@dataclass
class ExplorationBranch:
    """Lightweight exploration direction anchored to ``(session_id, branch_path, message_id)``."""

    branch_id: str
    title: str
    status: str
    anchor: MessageAnchor
    parent_branch_id: Optional[str] = None
    summary: str = ""
    user_statement_ids: List[str] = field(default_factory=list)
    hypothesis_ids: List[str] = field(default_factory=list)
    rejected_labels: List[str] = field(default_factory=list)
    objects: List[Dict[str, Any]] = field(default_factory=list)
    visit_count: int = 1
    promoted_handoff_id: Optional[str] = None
    created_turn: int = 0
    updated_turn: int = 0

    def __post_init__(self) -> None:
        self.branch_id = _require_non_empty(self.branch_id, "branch_id")
        self.title = _require_non_empty(self.title, "title")
        if self.status not in BRANCH_STATUSES:
            raise ValueError(f"Unsupported branch status {self.status!r}; expected one of {BRANCH_STATUSES}")
        self.objects = [obj for raw in (self.objects or []) if (obj := _sanitize_object_ref(raw)) is not None]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "branch_id": self.branch_id,
            "title": self.title,
            "status": self.status,
            "anchor": self.anchor.to_dict(),
            "parent_branch_id": self.parent_branch_id,
            "summary": self.summary,
            "user_statement_ids": list(self.user_statement_ids),
            "hypothesis_ids": list(self.hypothesis_ids),
            "rejected_labels": list(self.rejected_labels),
            "objects": copy.deepcopy(self.objects),
            "visit_count": self.visit_count,
            "promoted_handoff_id": self.promoted_handoff_id,
            "created_turn": self.created_turn,
            "updated_turn": self.updated_turn,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "ExplorationBranch":
        return cls(
            branch_id=str(raw["branch_id"]),
            title=str(raw["title"]),
            status=str(raw["status"]),
            anchor=MessageAnchor.from_dict(raw["anchor"]),
            parent_branch_id=raw.get("parent_branch_id"),
            summary=str(raw.get("summary") or ""),
            user_statement_ids=list(raw.get("user_statement_ids") or []),
            hypothesis_ids=list(raw.get("hypothesis_ids") or []),
            rejected_labels=list(raw.get("rejected_labels") or []),
            objects=list(raw.get("objects") or []),
            visit_count=max(1, int(raw.get("visit_count", 1) or 1)),
            promoted_handoff_id=raw.get("promoted_handoff_id"),
            created_turn=int(raw.get("created_turn", 0) or 0),
            updated_turn=int(raw.get("updated_turn", 0) or 0),
        )


@dataclass
class DiscussionShift:
    """Audit trail of pivots, revisits, rejections, withdrawals, and promotions."""

    shift_id: str
    kind: str
    from_branch_id: Optional[str] = None
    to_branch_id: Optional[str] = None
    anchor: Optional[MessageAnchor] = None
    note: str = ""
    turn_number: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "shift_id": self.shift_id,
            "kind": self.kind,
            "from_branch_id": self.from_branch_id,
            "to_branch_id": self.to_branch_id,
            "anchor": self.anchor.to_dict() if self.anchor else None,
            "note": self.note,
            "turn_number": self.turn_number,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "DiscussionShift":
        raw_anchor = raw.get("anchor")
        return cls(
            shift_id=str(raw["shift_id"]),
            kind=str(raw["kind"]),
            from_branch_id=raw.get("from_branch_id"),
            to_branch_id=raw.get("to_branch_id"),
            anchor=MessageAnchor.from_dict(raw_anchor) if isinstance(raw_anchor, Mapping) else None,
            note=str(raw.get("note") or ""),
            turn_number=int(raw.get("turn_number", 0) or 0),
        )


class BrainstormWorkspace:
    """Session-local non-coercive exploration state.

    Never auto-writes temporary branches or AI hypotheses to long-term Core memory.
    """

    long_term_memory_policy: str = LONG_TERM_MEMORY_POLICY
    long_term_memory_auto_write: bool = False

    def __init__(self, session_id: str) -> None:
        self.session_id = _require_non_empty(session_id, "session_id")
        self.active_branch_id: Optional[str] = None
        self.user_statements: List[UserStatement] = []
        self.ai_hypotheses: List[AiHypothesis] = []
        self.branches: Dict[str, ExplorationBranch] = {}
        self.rejected_labels: List[str] = []
        self.shifts: List[DiscussionShift] = []
        self.schema_version: int = BRAINSTORM_SCHEMA_VERSION

    # ---- helpers -------------------------------------------------------------------------

    def _next_id(self, prefix: str, count: int) -> str:
        return f"{prefix}-{count + 1}"

    def _make_anchor(
        self,
        *,
        branch_path: str,
        message_id: str,
        block_id: Optional[str] = None,
        expected_state_revision: int = 0,
        content_generation: int = 0,
        request_key: Optional[str] = None,
    ) -> MessageAnchor:
        return MessageAnchor(
            session_id=self.session_id,
            branch_path=branch_path,
            message_id=message_id,
            block_id=block_id,
            expected_state_revision=expected_state_revision,
            content_generation=content_generation,
            request_key=request_key,
        )

    def _log_shift(
        self,
        kind: str,
        *,
        from_branch_id: Optional[str] = None,
        to_branch_id: Optional[str] = None,
        anchor: Optional[MessageAnchor] = None,
        note: str = "",
        turn_number: int = 0,
    ) -> DiscussionShift:
        shift = DiscussionShift(
            shift_id=self._next_id("shift", len(self.shifts)),
            kind=kind,
            from_branch_id=from_branch_id,
            to_branch_id=to_branch_id,
            anchor=anchor,
            note=note,
            turn_number=turn_number,
        )
        self.shifts.append(shift)
        return shift

    def _require_branch(self, branch_id: str) -> ExplorationBranch:
        if branch_id not in self.branches:
            raise KeyError(f"Unknown brainstorm branch {branch_id!r}")
        return self.branches[branch_id]

    @property
    def is_empty(self) -> bool:
        return not (
            self.user_statements
            or self.ai_hypotheses
            or self.branches
            or self.rejected_labels
        )

    # ---- user statements (exact words + anchor refs) -------------------------------------

    def record_user_statement(
        self,
        verbatim_text: str,
        *,
        branch_path: str,
        message_id: str,
        branch_id: Optional[str] = None,
        kind: str = "statement",
        block_id: Optional[str] = None,
        expected_state_revision: int = 0,
        content_generation: int = 0,
        request_key: Optional[str] = None,
        turn_number: int = 0,
    ) -> UserStatement:
        """Record exact user wording verbatim with its message anchor."""
        target_branch_id = branch_id if branch_id is not None else self.active_branch_id
        if target_branch_id is not None and target_branch_id not in self.branches:
            raise KeyError(f"Unknown brainstorm branch {target_branch_id!r}")
        anchor = self._make_anchor(
            branch_path=branch_path,
            message_id=message_id,
            block_id=block_id,
            expected_state_revision=expected_state_revision,
            content_generation=content_generation,
            request_key=request_key,
        )
        stmt = UserStatement(
            statement_id=self._next_id("usr", len(self.user_statements)),
            verbatim_text=verbatim_text,
            anchor=anchor,
            branch_id=target_branch_id,
            kind=kind,
            recorded_at_turn=turn_number,
        )
        self.user_statements.append(stmt)
        if target_branch_id is not None:
            branch = self.branches[target_branch_id]
            branch.user_statement_ids.append(stmt.statement_id)
            branch.updated_turn = max(branch.updated_turn, turn_number)
        return stmt

    def withdraw_user_statement(
        self,
        statement_id: str,
        *,
        superseded_by: Optional[str] = None,
        note: str = "",
        turn_number: int = 0,
    ) -> UserStatement:
        """Mark a prior user statement withdrawn/revised while keeping provenance history."""
        for stmt in self.user_statements:
            if stmt.statement_id == statement_id:
                stmt.withdrawn = True
                stmt.superseded_by = superseded_by
                self._log_shift(
                    "withdraw_statement",
                    from_branch_id=stmt.branch_id,
                    to_branch_id=stmt.branch_id,
                    anchor=stmt.anchor,
                    note=note or f"withdrew {statement_id}",
                    turn_number=turn_number,
                )
                return stmt
        raise KeyError(f"Unknown user statement {statement_id!r}")

    # ---- AI hypotheses (explicitly tentative, never core memory) -------------------------

    def propose_hypothesis(
        self,
        summary: str,
        *,
        branch_id: Optional[str] = None,
        branch_path: Optional[str] = None,
        message_id: str = "assistant-tentative",
        rationale: str = "",
        label: str = "tentative_ai_hypothesis",
        block_id: Optional[str] = None,
        expected_state_revision: int = 0,
        content_generation: int = 0,
        request_key: Optional[str] = None,
        turn_number: int = 0,
    ) -> AiHypothesis:
        """Record a clearly labeled tentative AI hypothesis on a branch."""
        target_branch_id = branch_id or self.active_branch_id
        if not target_branch_id:
            raise ValueError("Cannot propose hypothesis without an active or explicit branch_id")
        branch = self._require_branch(target_branch_id)
        anchor = self._make_anchor(
            branch_path=branch_path or branch.anchor.branch_path,
            message_id=message_id,
            block_id=block_id,
            expected_state_revision=expected_state_revision,
            content_generation=content_generation,
            request_key=request_key,
        )
        hyp = AiHypothesis(
            hypothesis_id=self._next_id("hyp", len(self.ai_hypotheses)),
            summary=summary,
            branch_id=target_branch_id,
            anchor=anchor,
            label=label,
            status="tentative",
            rationale=rationale,
            ephemeral=True,
            recorded_at_turn=turn_number,
        )
        self.ai_hypotheses.append(hyp)
        branch.hypothesis_ids.append(hyp.hypothesis_id)
        branch.updated_turn = max(branch.updated_turn, turn_number)
        return hyp

    def accept_hypothesis(self, hypothesis_id: str, *, turn_number: int = 0) -> AiHypothesis:
        for hyp in self.ai_hypotheses:
            if hyp.hypothesis_id == hypothesis_id:
                hyp.status = "accepted"
                hyp.rejection_reason = None
                self.branches[hyp.branch_id].updated_turn = max(
                    self.branches[hyp.branch_id].updated_turn, turn_number
                )
                return hyp
        raise KeyError(f"Unknown AI hypothesis {hypothesis_id!r}")

    def reject_hypothesis(
        self,
        hypothesis_id: str,
        *,
        reason: str = "",
        user_statement_id: Optional[str] = None,
        turn_number: int = 0,
    ) -> AiHypothesis:
        for hyp in self.ai_hypotheses:
            if hyp.hypothesis_id == hypothesis_id:
                hyp.status = "rejected"
                hyp.rejection_reason = str(reason or "").strip() or "rejected_by_user"
                hyp.rejected_by_statement_id = user_statement_id
                self._log_shift(
                    "reject_hypothesis",
                    from_branch_id=hyp.branch_id,
                    to_branch_id=hyp.branch_id,
                    anchor=hyp.anchor,
                    note=hyp.rejection_reason,
                    turn_number=turn_number,
                )
                return hyp
        raise KeyError(f"Unknown AI hypothesis {hypothesis_id!r}")

    def reject_label(
        self,
        label: str,
        *,
        branch_id: Optional[str] = None,
        reason: str = "",
        turn_number: int = 0,
    ) -> str:
        """Record a skipped or rejected preset label/taxonomy so it is never forced again."""
        cleaned = _require_non_empty(label, "label")
        if cleaned not in self.rejected_labels:
            self.rejected_labels.append(cleaned)
        target_branch_id = branch_id if branch_id is not None else self.active_branch_id
        anchor = None
        if target_branch_id and target_branch_id in self.branches:
            branch = self.branches[target_branch_id]
            if cleaned not in branch.rejected_labels:
                branch.rejected_labels.append(cleaned)
            branch.updated_turn = max(branch.updated_turn, turn_number)
            anchor = branch.anchor
        self._log_shift(
            "reject_label",
            from_branch_id=target_branch_id,
            to_branch_id=target_branch_id,
            anchor=anchor,
            note=reason or f"rejected label: {cleaned}",
            turn_number=turn_number,
        )
        return cleaned

    skip_label = reject_label

    # ---- lightweight exploration branches (open | active | parked | promoted) ------------

    def open_branch(
        self,
        title: str,
        *,
        branch_path: str,
        message_id: str,
        branch_id: Optional[str] = None,
        parent_branch_id: Optional[str] = None,
        activate: bool = True,
        summary: str = "",
        objects: Optional[Sequence[Mapping[str, Any]]] = None,
        block_id: Optional[str] = None,
        expected_state_revision: int = 0,
        content_generation: int = 0,
        request_key: Optional[str] = None,
        turn_number: int = 0,
    ) -> ExplorationBranch:
        """Open a lightweight exploration branch anchored to ``(session_id, branch_path, message_id)``."""
        bid = str(branch_id or "").strip() or self._next_id("br", len(self.branches))
        if bid in self.branches:
            raise ValueError(f"Branch {bid!r} already exists")
        if parent_branch_id is not None and parent_branch_id not in self.branches:
            raise KeyError(f"Unknown parent branch {parent_branch_id!r}")
        anchor = self._make_anchor(
            branch_path=branch_path,
            message_id=message_id,
            block_id=block_id,
            expected_state_revision=expected_state_revision,
            content_generation=content_generation,
            request_key=request_key,
        )
        previous_active = self.active_branch_id
        status = "active" if activate else "open"
        if activate and previous_active and previous_active in self.branches:
            prev = self.branches[previous_active]
            if prev.status == "active":
                prev.status = "parked"
                prev.updated_turn = max(prev.updated_turn, turn_number)

        branch = ExplorationBranch(
            branch_id=bid,
            title=title,
            status=status,
            anchor=anchor,
            parent_branch_id=parent_branch_id if parent_branch_id is not None else previous_active,
            summary=str(summary or "").strip(),
            objects=[dict(o) for o in (objects or []) if isinstance(o, Mapping)],
            visit_count=1,
            created_turn=turn_number,
            updated_turn=turn_number,
        )
        self.branches[bid] = branch
        if activate:
            self.active_branch_id = bid
            if previous_active:
                self._log_shift(
                    "pivot",
                    from_branch_id=previous_active,
                    to_branch_id=bid,
                    anchor=anchor,
                    note=f"switched to new direction: {branch.title}",
                    turn_number=turn_number,
                )
        return branch

    def park_branch(
        self,
        branch_id: Optional[str] = None,
        *,
        note: str = "",
        turn_number: int = 0,
    ) -> ExplorationBranch:
        target = branch_id or self.active_branch_id
        if not target:
            raise ValueError("No active or specified branch to park")
        branch = self._require_branch(target)
        branch.status = "parked"
        branch.updated_turn = max(branch.updated_turn, turn_number)
        if self.active_branch_id == target:
            self.active_branch_id = None
        self._log_shift(
            "pivot",
            from_branch_id=target,
            to_branch_id=None,
            anchor=branch.anchor,
            note=note or f"parked branch {branch.title}",
            turn_number=turn_number,
        )
        return branch

    def revisit_branch(
        self,
        branch_id: str,
        *,
        note: str = "",
        turn_number: int = 0,
    ) -> ExplorationBranch:
        """Revisit (or reopen) an earlier open/parked/promoted branch cleanly."""
        branch = self._require_branch(branch_id)
        previous_active = self.active_branch_id
        was_promoted = branch.status == "promoted"
        if previous_active and previous_active != branch_id and previous_active in self.branches:
            prev = self.branches[previous_active]
            if prev.status == "active":
                prev.status = "parked"
                prev.updated_turn = max(prev.updated_turn, turn_number)
        branch.status = "active"
        branch.visit_count += 1
        branch.updated_turn = max(branch.updated_turn, turn_number)
        self.active_branch_id = branch_id
        self._log_shift(
            "reopen" if was_promoted else "revisit",
            from_branch_id=previous_active,
            to_branch_id=branch_id,
            anchor=branch.anchor,
            note=note or f"revisited branch {branch.title}",
            turn_number=turn_number,
        )
        return branch

    def switch_direction(
        self,
        target: str,
        *,
        branch_path: Optional[str] = None,
        message_id: Optional[str] = None,
        summary: str = "",
        objects: Optional[Sequence[Mapping[str, Any]]] = None,
        turn_number: int = 0,
        **anchor_kwargs: Any,
    ) -> ExplorationBranch:
        """Switch to an existing branch by ID or open & activate a fresh direction."""
        if target in self.branches:
            return self.revisit_branch(target, turn_number=turn_number)
        if not branch_path or not message_id:
            raise ValueError("Opening a new direction requires branch_path and message_id")
        return self.open_branch(
            target,
            branch_path=branch_path,
            message_id=message_id,
            activate=True,
            summary=summary,
            objects=objects,
            turn_number=turn_number,
            **anchor_kwargs,
        )

    def attach_objects(
        self,
        branch_id: str,
        objects: Sequence[Mapping[str, Any]],
        *,
        turn_number: int = 0,
    ) -> List[Dict[str, Any]]:
        """Attach validated S3 object locators to a branch without duplicating existing refs."""
        branch = self._require_branch(branch_id)
        seen = {(o["kind"], o["ref_id"], o.get("version")) for o in branch.objects}
        for raw in objects or ():
            safe = _sanitize_object_ref(raw)
            if safe is None:
                continue
            key = (safe["kind"], safe["ref_id"], safe.get("version"))
            if key not in seen:
                seen.add(key)
                branch.objects.append(safe)
        branch.updated_turn = max(branch.updated_turn, turn_number)
        return copy.deepcopy(branch.objects)

    def compare_branches(self, branch_ids: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
        """Return a lightweight comparison view across chosen (or all) branches."""
        ids = list(branch_ids) if branch_ids is not None else list(self.branches.keys())
        stmt_map = {s.statement_id: s for s in self.user_statements}
        hyp_map = {h.hypothesis_id: h for h in self.ai_hypotheses}
        rows: List[Dict[str, Any]] = []
        for bid in ids:
            branch = self._require_branch(bid)
            user_texts = [
                stmt_map[sid].verbatim_text
                for sid in branch.user_statement_ids
                if sid in stmt_map and not stmt_map[sid].withdrawn
            ]
            tentative = [
                hyp_map[hid].summary
                for hid in branch.hypothesis_ids
                if hid in hyp_map and hyp_map[hid].status == "tentative"
            ]
            accepted = [
                hyp_map[hid].summary
                for hid in branch.hypothesis_ids
                if hid in hyp_map and hyp_map[hid].status == "accepted"
            ]
            rejected = [
                hyp_map[hid].summary
                for hid in branch.hypothesis_ids
                if hid in hyp_map and hyp_map[hid].status == "rejected"
            ]
            rows.append(
                {
                    "branch_id": branch.branch_id,
                    "title": branch.title,
                    "status": branch.status,
                    "anchor": branch.anchor.to_dict(),
                    "summary": branch.summary,
                    "user_statements": user_texts,
                    "tentative_ai_hypotheses": tentative,
                    "accepted_ai_hypotheses": accepted,
                    "rejected_ai_hypotheses": rejected,
                    "visit_count": branch.visit_count,
                }
            )
        return rows

    # ---- promote branch -> S3 v17m-turn-context/1 execution handoff ----------------------

    def promote_branch(
        self,
        branch_id: Optional[str] = None,
        *,
        target_mode: str = "normal",
        execution_goal: Optional[str] = None,
        include_accepted_hypotheses: bool = True,
        objects: Optional[Sequence[Mapping[str, Any]]] = None,
        request_key: Optional[str] = None,
        turn_number: int = 0,
    ) -> Dict[str, Any]:
        """Promote a chosen exploration branch into a clean S3 ``v17m-turn-context/1`` handoff.

        Strictly preserves:
        - exact user words + provenance anchors
        - separation of accepted suggestions vs excluded tentative/rejected AI hypotheses
        - zero auto-writes to long-term Core memory
        - zero client-forged host paths or self-granted permissions
        """
        target = branch_id or self.active_branch_id
        if not target:
            raise ValueError("No active or specified branch to promote")
        branch = self._require_branch(target)
        mode = normalize_mode(target_mode, strict=True)
        if mode not in MODES:
            raise ValueError(f"Invalid target_mode {target_mode!r}")

        stmt_map = {s.statement_id: s for s in self.user_statements}
        hyp_map = {h.hypothesis_id: h for h in self.ai_hypotheses}

        selected_statements = [
            {
                "statement_id": stmt.statement_id,
                "verbatim_text": stmt.verbatim_text,
                "anchor": stmt.anchor.to_dict(),
                "kind": stmt.kind,
            }
            for sid in branch.user_statement_ids
            if (stmt := stmt_map.get(sid)) is not None and not stmt.withdrawn
        ]

        accepted_hyps = [
            {
                "hypothesis_id": hyp.hypothesis_id,
                "summary": hyp.summary,
                "label": hyp.label,
                "anchor": hyp.anchor.to_dict(),
            }
            for hid in branch.hypothesis_ids
            if include_accepted_hypotheses
            and (hyp := hyp_map.get(hid)) is not None
            and hyp.status == "accepted"
        ]
        excluded_tentative_count = sum(
            1
            for hid in branch.hypothesis_ids
            if (hyp := hyp_map.get(hid)) is not None and hyp.status in ("tentative", "rejected", "superseded")
        )

        merged_objects: List[Dict[str, Any]] = []
        seen_obj = set()
        for raw_obj in list(branch.objects) + list(objects or []):
            safe = _sanitize_object_ref(raw_obj)
            if safe is None:
                continue
            key = (safe["kind"], safe["ref_id"], safe.get("version"))
            if key not in seen_obj:
                seen_obj.add(key)
                merged_objects.append(safe)

        handoff_seed = f"{self.session_id}|{branch.branch_id}|{branch.anchor.branch_path}|{branch.anchor.message_id}|{turn_number}"
        handoff_id = "handoff-" + hashlib.sha256(handoff_seed.encode("utf-8")).hexdigest()[:12]
        rk = (request_key or "").strip() or f"brainstorm-promote:{handoff_id}"

        branch.status = "promoted"
        branch.promoted_handoff_id = handoff_id
        branch.updated_turn = max(branch.updated_turn, turn_number)
        if self.active_branch_id == target:
            self.active_branch_id = None

        self._log_shift(
            "promote",
            from_branch_id=target,
            to_branch_id=target,
            anchor=branch.anchor,
            note=execution_goal or f"promoted {branch.title} to {mode}",
            turn_number=turn_number,
        )

        confirmed_state: Dict[str, Any] = {
            "handoff_id": handoff_id,
            "promoted_branch_id": branch.branch_id,
            "direction_title": branch.title,
            "direction_summary": branch.summary,
            "execution_goal": (execution_goal or branch.title).strip(),
            "user_statements": selected_statements,
            "accepted_hypotheses": accepted_hyps,
            "rejected_labels": list(dict.fromkeys(self.rejected_labels + branch.rejected_labels)),
            "excluded_tentative_hypotheses_count": excluded_tentative_count,
            "long_term_memory_written": False,
        }

        turn_context: Dict[str, Any] = {
            "schema_version": TURN_CONTEXT_SCHEMA_VERSION,
            "mode": mode,
            "origin": branch.anchor.to_origin_dict(request_key_override=rk),
            "objects": merged_objects,
            "confirmed_state": confirmed_state,
            "draft_state": None,
        }
        return {
            "handoff_id": handoff_id,
            "branch_id": branch.branch_id,
            "branch_status": branch.status,
            "promoted_direction": branch.title,
            "turn_context": turn_context,
            "long_term_memory_written": False,
        }

    # ---- hard long-term memory boundary --------------------------------------------------

    def export_long_term_memory_candidates(self) -> List[Dict[str, Any]]:
        """Always returns ``[]``: temporary brainstorm branches/hypotheses never auto-write Core memory."""
        return []

    # ---- prompt projection & serialization -----------------------------------------------

    def render_prompt_context(
        self,
        *,
        max_statements: int = 4,
        max_hypotheses: int = 3,
        max_branches: int = 5,
    ) -> str:
        """Render a compact, non-coercive prompt projection separating user words vs AI hypotheses."""
        if self.is_empty:
            return ""
        sections: List[str] = ["【当前探索工作区（仅会话内临时草稿，不自动写入长期记忆）】"]

        if self.branches:
            branch_lines: List[str] = []
            for br in list(self.branches.values())[-max_branches:]:
                marker = "★" if br.branch_id == self.active_branch_id else "-"
                branch_lines.append(
                    f"{marker} {br.branch_id}（{br.status}）：{br.title}"
                    f" [锚点 {br.anchor.branch_path}/{br.anchor.message_id}]"
                )
            sections.append("探索分支（可随时切换/搁置/回访/转执行）：\n" + "\n".join(branch_lines))

        active_statements = [s for s in self.user_statements if not s.withdrawn][-max_statements:]
        if active_statements:
            stmt_lines = [
                f"- 「{s.verbatim_text}」[用户原话 {s.anchor.branch_path}/{s.anchor.message_id}]"
                for s in active_statements
            ]
            sections.append("用户原话（以用户原话为准）：\n" + "\n".join(stmt_lines))

        visible_hyps = [
            h for h in self.ai_hypotheses if h.status in ("tentative", "accepted")
        ][-max_hypotheses:]
        if visible_hyps:
            hyp_lines = [
                f"- [{ 'AI 暂定假设·未确认' if h.status == 'tentative' else '用户已认可建议' }] "
                f"{h.summary}（分支 {h.branch_id}）"
                for h in visible_hyps
            ]
            sections.append("AI 建议与假设（未确认前绝不当作用户事实）：\n" + "\n".join(hyp_lines))

        if self.rejected_labels:
            sections.append(
                "用户已跳过/拒绝的分类或标签（禁止再次强加）：" + "、".join(self.rejected_labels)
            )

        return "\n".join(sections)

    def summary_stats(self) -> Dict[str, Any]:
        counts = {status: 0 for status in BRANCH_STATUSES}
        for br in self.branches.values():
            counts[br.status] = counts.get(br.status, 0) + 1
        return {
            "session_id": self.session_id,
            "active_branch_id": self.active_branch_id,
            "branch_counts": counts,
            "user_statements": len([s for s in self.user_statements if not s.withdrawn]),
            "tentative_hypotheses": len([h for h in self.ai_hypotheses if h.status == "tentative"]),
            "rejected_labels": list(self.rejected_labels),
            "long_term_memory_auto_write": False,
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "session_id": self.session_id,
            "active_branch_id": self.active_branch_id,
            "user_statements": [s.to_dict() for s in self.user_statements],
            "ai_hypotheses": [h.to_dict() for h in self.ai_hypotheses],
            "branches": [br.to_dict() for br in self.branches.values()],
            "rejected_labels": list(self.rejected_labels),
            "shifts": [sh.to_dict() for sh in self.shifts],
            "long_term_memory_policy": LONG_TERM_MEMORY_POLICY,
            "long_term_memory_auto_write": False,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> "BrainstormWorkspace":
        ws = cls(session_id=str(raw["session_id"]))
        ws.schema_version = int(raw.get("schema_version", BRAINSTORM_SCHEMA_VERSION) or BRAINSTORM_SCHEMA_VERSION)
        ws.active_branch_id = raw.get("active_branch_id")
        ws.user_statements = [UserStatement.from_dict(item) for item in (raw.get("user_statements") or [])]
        ws.ai_hypotheses = [AiHypothesis.from_dict(item) for item in (raw.get("ai_hypotheses") or [])]
        ws.branches = {}
        raw_branches = raw.get("branches") or []
        if isinstance(raw_branches, Mapping):
            raw_branches = list(raw_branches.values())
        for item in raw_branches:
            br = ExplorationBranch.from_dict(item)
            ws.branches[br.branch_id] = br
        ws.rejected_labels = [str(x) for x in (raw.get("rejected_labels") or []) if str(x).strip()]
        ws.shifts = [DiscussionShift.from_dict(item) for item in (raw.get("shifts") or [])]
        if ws.active_branch_id not in ws.branches:
            ws.active_branch_id = next(
                (bid for bid, br in ws.branches.items() if br.status == "active"),
                None,
            )
        return ws


__all__ = [
    "BRAINSTORM_SCHEMA_VERSION",
    "BRANCH_STATUSES",
    "HYPOTHESIS_STATUSES",
    "LONG_TERM_MEMORY_POLICY",
    "STATEMENT_KINDS",
    "AiHypothesis",
    "BrainstormWorkspace",
    "DiscussionShift",
    "ExplorationBranch",
    "MessageAnchor",
    "UserStatement",
]
