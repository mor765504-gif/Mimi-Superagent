"""Per-session, per-profile side state. Rebuildable and never a business authority:
it records which entries are active and the window mode — not tasks, sends,
approvals or server health, which stay with Core and the existing tools.
"""

from __future__ import annotations

import base64
import copy
import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

SCHEMA_VERSION = 1
_VALID_RESPONSE_MODES = frozenset({"normal", "brainstorm", "study"})
_MAX_RECENT_QUESTIONS = 6


@dataclass
class SessionPersonaState:
    character_id: str
    profile_id: str
    persona_revision: str
    completed_user_turns: int = 0
    activation_state: Dict[str, Dict[str, int]] = field(default_factory=dict)
    scene: Dict[str, Any] = field(default_factory=dict)
    dynamic_state: Dict[str, Any] = field(default_factory=lambda: {
        "current_mood": None, "energy_level": None, "relationship_map": {}})
    expression_last_used: Dict[str, int] = field(default_factory=dict)
    last_committed_turn_id: Optional[str] = None
    response_mode: str = "normal"
    stuck_count: int = 0
    recent_questions: List[str] = field(default_factory=list)
    brainstorm: Optional[Dict[str, Any]] = None
    schema_version: int = SCHEMA_VERSION

    @classmethod
    def initial(cls, character_id: str, profile_id: str, persona_revision: str, mode_id: str) -> "SessionPersonaState":
        return cls(character_id=character_id, profile_id=profile_id, persona_revision=persona_revision,
                   scene={"mode": mode_id, "speech_act": "unknown", "source": "profile", "response_mode": "normal"})

    def to_json(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class TurnObservation:
    succeeded: bool
    turn_id: Optional[str]
    timing_updates: Dict[str, Dict[str, int]]
    selected_ids: list
    state_patch: Dict[str, Any] = field(default_factory=dict)
    expression_cue_ids: list = field(default_factory=list)
    response_mode: Optional[str] = None
    stuck_count: Optional[int] = None
    asked_question: Optional[str] = None
    brainstorm_snapshot: Optional[Dict[str, Any]] = None


def reduce_completed_turn(state: SessionPersonaState, obs: TurnObservation) -> SessionPersonaState:
    """Pure reducer: advance exactly once for a successful turn; failures/interrupts are no-ops."""
    if not obs.succeeded:
        return state
    if obs.turn_id is not None and obs.turn_id == state.last_committed_turn_id:
        return state  # the same turn reported twice
    new = copy.deepcopy(state)
    new.completed_user_turns += 1
    for entry_id, rec in obs.timing_updates.items():
        new.activation_state[entry_id] = dict(rec)
    for cue_id in obs.expression_cue_ids:
        if cue_id:
            new.expression_last_used[str(cue_id)] = new.completed_user_turns
    # Forget records whose windows have fully passed so the file stays small.
    t = new.completed_user_turns + 1
    new.activation_state = {k: v for k, v in new.activation_state.items()
                            if max(v.get("sticky_until", 0), v.get("cooldown_until", 0)) >= t}
    speech_act = obs.state_patch.get("speech_act")
    if speech_act:
        new.scene["speech_act"] = speech_act
    if obs.response_mode in _VALID_RESPONSE_MODES:
        new.response_mode = obs.response_mode
        new.scene["response_mode"] = obs.response_mode
    if obs.stuck_count is not None:
        new.stuck_count = max(0, int(obs.stuck_count))
    if obs.asked_question:
        q = str(obs.asked_question).strip()
        if q:
            prior = [item for item in new.recent_questions if item != q]
            prior.append(q)
            new.recent_questions = prior[-_MAX_RECENT_QUESTIONS:]
    if obs.brainstorm_snapshot is not None:
        new.brainstorm = copy.deepcopy(obs.brainstorm_snapshot)
    new.last_committed_turn_id = obs.turn_id
    return new


def state_path(hermes_home: Path, session_id: str) -> Path:
    safe = base64.urlsafe_b64encode(session_id.encode("utf-8")).decode("ascii").rstrip("=") or "_"
    return Path(hermes_home) / "persona_state" / f"{safe}.json"


def load_state(path: Path, fallback: SessionPersonaState) -> SessionPersonaState:
    try:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return fallback
    if raw.get("schema_version") != SCHEMA_VERSION or raw.get("profile_id") != fallback.profile_id \
            or raw.get("character_id") != fallback.character_id:
        return fallback
    try:
        return SessionPersonaState(**{k: raw[k] for k in fallback.to_json() if k in raw})
    except TypeError:
        return fallback


def save_state(path: Path, state: SessionPersonaState) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=".json")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state.to_json(), fh, ensure_ascii=False, indent=1)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
