"""Hermes adapter: a ContextCompressor subclass that adds request-only persona assembly.

Compaction is inherited unchanged. Hermes does not hand plugin engines the
``compression`` config (external engines "own" compaction), so the constructor
parses the profile's own config.yaml with Hermes' parser and passes every value the
built-in compressor would receive. Everything persona-related is fail-open: any
error returns None and the host sends its original request.

An instance can opt into private personalization with the boolean
``context.private_persona_overlay: true`` in its local config.yaml. The
owner-only ``<hermes_home>/persona.private.json`` contains ``schema_version: 1``,
the matching ``profile_id`` and optional string fields ``style_preferences`` and
``personal_context``. Keep the file outside sources and build outputs. Public
builds use separate base artifacts. Existing conversation and Core
memory are governed by the host's own profile and memory permissions.
"""

from __future__ import annotations

import copy
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from agent.context_compressor import ContextCompressor

from .runtime import Bundle, PersonaSession, PrivateOverlay

logger = logging.getLogger("mimi_tavern")
ENGINE_NAME = "mimi_tavern"


def _hermes_home() -> Optional[Path]:
    try:
        from hermes_constants import get_hermes_home
        return Path(get_hermes_home())
    except Exception:
        return None


def _read_config(home: Optional[Path]) -> Dict[str, Any]:
    if home is None:
        return {}
    try:
        import yaml
        cfg = yaml.safe_load((home / "config.yaml").read_text(encoding="utf-8")) or {}
        return cfg if isinstance(cfg, dict) else {}
    except Exception:
        return {}


class _ConfigShim:
    """The attributes ``_parse_compression_config`` reads from an agent."""

    def __init__(self, model: str, provider: str):
        self.model, self.provider, self.api_mode = model, provider, None
        self._compression_threshold_autoraised = None


def compressor_kwargs(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Constructor arguments the host would give the built-in ContextCompressor."""
    from agent.agent_init import _parse_compression_config
    model_cfg = cfg.get("model") if isinstance(cfg.get("model"), dict) else {}
    model = str(model_cfg.get("default") or model_cfg.get("model") or "")
    provider = str(model_cfg.get("provider") or "")
    cs = _parse_compression_config(_ConfigShim(model, provider), cfg)
    ctx_len = model_cfg.get("context_length")
    max_tokens = cfg.get("max_tokens")
    return dict(
        model=model, threshold_percent=cs.threshold, protect_first_n=cs.protect_first,
        protect_last_n=cs.protect_last, summary_target_ratio=cs.target_ratio, summary_model_override=None,
        quiet_mode=True, base_url="", api_key="",
        config_context_length=int(ctx_len) if isinstance(ctx_len, int) and ctx_len > 0 else None,
        provider=provider, api_mode="", abort_on_summary_failure=cs.abort_on_summary_failure,
        max_tokens=max_tokens if isinstance(max_tokens, int) and max_tokens > 0 else None,
        model_thresholds=cs.model_thresholds, threshold_tokens_cap=cs.threshold_tokens,
        proactive_prune_tokens=cs.proactive_prune_tokens,
        proactive_prune_min_result_chars=cs.proactive_prune_min_chars,
        proactive_prune_min_reclaim_tokens=cs.proactive_prune_min_reclaim,
        min_tail_user_messages=cs.min_tail_users, tail_mode=cs.tail_mode,
        custom_providers=cfg.get("custom_providers") or None,
    )


def _hermes_estimator():
    try:
        from agent.model_metadata import estimate_tokens_rough
        return estimate_tokens_rough
    except Exception:
        from .compiler import estimate_tokens
        return estimate_tokens


def _planner_call(timeout: float, max_tokens: int, temperature: float):
    def call(instructions: str, user_input: str) -> str:
        from agent.oneshot import run_oneshot
        return run_oneshot(instructions=instructions, user_input=user_input, task="persona_planner",
                           max_tokens=max_tokens, temperature=temperature, timeout=timeout)
    return call


class MimiContextEngine(ContextCompressor):
    """``context.engine: mimi_tavern``. Hermes instantiates it with no arguments."""

    def __init__(self, **overrides: Any):
        self._init_home = _hermes_home()
        kwargs = compressor_kwargs(_read_config(self._init_home))
        kwargs.update(overrides)
        super().__init__(**kwargs)
        self._persona_home: Optional[Path] = None
        self._bundle: Optional[Bundle] = None
        self._persona: Optional[PersonaSession] = None
        self._memory_port: Optional[Any] = None
        self.last_report: Optional[Dict[str, Any]] = None
        self._warned: set = set()

    def set_memory_port(self, port: Optional[Any]) -> None:
        self._memory_port = port
        if self._persona is not None:
            from .memory_port import adapt_memory_port
            self._persona.memory_port, self._persona.memory_bound = adapt_memory_port(port)
            self._persona.expression_selector.memory_port = self._persona.memory_port
            self._persona.expression_learner.memory_port = self._persona.memory_port

    @property
    def name(self) -> str:
        return ENGINE_NAME

    @property
    def last_budget_failure(self) -> Optional[Dict[str, Any]]:
        return self._persona.last_budget_failure if self._persona is not None else None

    def _warn_once(self, key: str, msg: str) -> None:
        if key not in self._warned:
            self._warned.add(key)
            logger.warning(msg)

    # ---- lifecycle ----------------------------------------------------------------------
    def on_session_start(self, session_id: str, **kwargs: Any) -> None:
        self.last_report = None
        super().on_session_start(session_id, **kwargs)
        try:
            self._start_persona(session_id, kwargs)
        except Exception as exc:
            self._persona = None
            self._bundle = None
            self._warn_once("start", f"mimi_tavern disabled for session: {type(exc).__name__}: {exc}")

    def _start_persona(self, session_id: str, kwargs: Dict[str, Any]) -> None:
        home = kwargs.get("hermes_home") or self._persona_home or self._init_home
        if not home:
            self._persona = None
            self._warn_once("home", "mimi_tavern: hermes_home unknown; persona assembly off")
            return
        home = Path(home).expanduser().resolve()
        bundle_path = home / "persona" / "bundle.json"
        # Inspect the target profile at session boundaries. An ordinary session
        # sees disk updates; compression during a pending turn keeps its bundle.
        bundle = Bundle.load(bundle_path)
        private_overlay = None
        private_overlay_status = "disabled"
        context = _read_config(home).get("context")
        if isinstance(context, dict) and context.get("private_persona_overlay") is True:
            try:
                private_overlay = PrivateOverlay.load(home, bundle.profile_id)
                private_overlay_status = "loaded"
            except FileNotFoundError:
                private_overlay_status = "missing"
            except (OSError, ValueError):
                private_overlay_status = "invalid"
            if private_overlay is None:
                logger.warning("mimi_tavern: local private persona overlay %s", private_overlay_status)
        previous = self._persona
        port = kwargs.get("memory_port") or kwargs.get("memory_provider") or self._memory_port
        compacted = kwargs.get("boundary_reason") == "compression"
        if (compacted and previous is not None
                and previous.home == home and previous.bundle.source_kind == "bundle_file"
                and previous.bundle.profile_id == bundle.profile_id
                and previous.private_overlay == private_overlay
                and previous.private_overlay_status == private_overlay_status
                and (previous.ws is not None
                     or (previous.bundle.source_sha256 == bundle.source_sha256
                         and previous.bundle.revision == bundle.revision))):
            # Keep a pending turn's original bundle and workspace together. Never
            # transplant its side state into a newly loaded bundle or another profile.
            from .state import state_path, save_state
            previous.session_id = session_id
            previous.compacted = True
            previous.last_budget_failure = None
            previous.path = state_path(home, session_id)
            save_state(previous.path, previous.state)
            return
        self._bundle = bundle
        self._persona_home = home
        rt = self._bundle.runtime.get("planner") or {}
        self._persona = PersonaSession(
            self._bundle, home, session_id, est=_hermes_estimator(),
            planner_call=_planner_call(float(rt.get("timeout_seconds", 12)),
                                       int(rt.get("max_output_tokens", 320)),
                                       float(rt.get("temperature", 0.2))),
            log=logger.warning,
            memory_port=port,
            memory_scope=kwargs.get("memory_scope"),
            private_overlay=private_overlay,
            private_overlay_status=private_overlay_status,
            compacted=compacted)

    def on_session_reset(self) -> None:
        self.last_report = None
        super().on_session_reset()
        if self._persona is not None:
            self._persona.reset()
            self._persona = None  # the next session starts from its own (initial) side state

    def on_turn_complete(self, messages: List[Dict[str, Any]], usage: Dict[str, Any] = None,
                         **kwargs: Any) -> None:
        ok = not kwargs.get("interrupted") and not kwargs.get("failed")
        if not ok or self._persona is None:
            self.last_report = None
        if self._persona is None:
            return None
        try:
            self._persona.complete(succeeded=ok, turn_id=kwargs.get("turn_id"))
        except Exception as exc:
            self.last_report = None
            self._warn_once("complete", f"mimi_tavern on_turn_complete failed: {exc}")
        return None

    def select_context(self, request_messages: List[Dict[str, Any]], *,
                       conversation_messages: List[Dict[str, Any]] = None,
                       incoming_message: Dict[str, Any] = None, budget_tokens: int = 0):
        self.last_report = None
        if self._persona is None:
            return None
        try:
            compiled = self._persona.select(request_messages, incoming_message, budget_tokens)
        except Exception as exc:
            self._warn_once("select", f"mimi_tavern select_context failed, request unchanged: {exc}")
            return None
        if compiled is None:
            return None  # budget rejection was recorded by the session
        self.last_report = compiled.report
        return compiled.messages

    def clone_for_agent(self) -> "MimiContextEngine":
        persona, bundle = self._persona, self._bundle
        self._persona, self._bundle = None, None
        try:
            clone = copy.deepcopy(self)
        finally:
            self._persona, self._bundle = persona, bundle
        clone._bundle = bundle  # immutable, shared; session state is never shared
        clone.last_report = None
        return clone
