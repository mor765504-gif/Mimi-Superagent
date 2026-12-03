"""Host-mediated bridge exposing unified T0=C0=Mimi engineering controls to product sessions.

Never exposes credentials, raw shell, or epoch-forging fields to model inputs.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from engineering.parallel_control.t0_unified_controller import (
    ControllerUnavailableError,
    T0UnifiedController,
    UNIFIED_CONTROLLER_AUTH_MODE,
    UNIFIED_CONTROLLER_EFFORT,
    UNIFIED_CONTROLLER_MODEL,
)


class UnifiedT0SessionBridge:
    """Adapter mounted onto NativeWorkshop / MimiOrchestration gateway."""

    def __init__(self, controller: T0UnifiedController) -> None:
        if controller is None:
            raise ValueError('unified_controller_required')
        self.controller = controller

    @property
    def store(self) -> Any:
        return self.controller.store

    @property
    def repo_id(self) -> str:
        return self.controller.repo_id

    def verify_shared_store(self, shared_store: Any) -> None:
        """Fail closed if a caller attempts to bind a second Store instance."""
        if shared_store is None or self.controller.store is not shared_store:
            raise ValueError('unified_controller_store_mismatch')

    @classmethod
    def from_shared_store(
        cls,
        *,
        store: Any,
        repo_id: str,
        repo_root: Path,
        controller_principal: str | None = None,
        authority: Any = None,
        cli_path: Path | None = None,
        runner_fn: Any = None,
    ) -> 'UnifiedT0SessionBridge':
        """Bind a single-owner T0UnifiedController onto an existing authoritative Store.

        Preserves persisted owner principal and epoch across cold recovery without
        creating a second Store or resetting ownership.
        """
        if store is None or not hasattr(store, 'handoff_state') or not hasattr(store, 'snapshot'):
            raise ValueError('shared_store_required')
        handoff = store.handoff_state(repo_id)
        store.snapshot(repo_id)
        persisted_principal = handoff.principal_ref
        if controller_principal is not None and controller_principal != persisted_principal:
            raise ValueError('unified_controller_principal_mismatch')
        use_authority = authority if authority is not None else store.authority
        if use_authority is not store.authority:
            raise ValueError('unified_controller_authority_mismatch')
        ctrl = T0UnifiedController(
            state_root=store.root,
            repo_id=repo_id,
            repo_root=Path(repo_root).resolve(),
            authority=use_authority,
            store=store,
            controller_principal=persisted_principal,
            cli_path=cli_path,
            runner_fn=runner_fn,
        )
        return cls(ctrl)

    def status(self) -> dict[str, Any]:
        owner = self.controller.active_owner()
        return {
            'ok': True,
            'role': 'T0=C0=Mimi',
            'repo_id': self.controller.repo_id,
            'store_root': str(self.controller.store.root),
            'model': UNIFIED_CONTROLLER_MODEL,
            'effort': UNIFIED_CONTROLLER_EFFORT,
            'auth_mode': UNIFIED_CONTROLLER_AUTH_MODE,
            'controller_principal': owner['controller_principal'],
            'controller_epoch': owner['controller_epoch'],
            'controller_state': owner['controller_state'],
            'revision': owner['revision'],
            'tasks': self.controller.list_tasks(),
        }

    def submit_goal(self, *, request_id: str, goal: str) -> dict[str, Any]:
        try:
            return self.controller.submit_engineering_goal(request_id=request_id, goal=goal)
        except ControllerUnavailableError as exc:
            return {'status': exc.code, 'reason': str(exc)}

    def list_tasks(self) -> dict[str, Any]:
        tasks = self.controller.list_tasks()
        return {'status': 'OK', 'count': len(tasks), 'tasks': tasks}

    def recover(self) -> dict[str, Any]:
        try:
            return self.controller.recover()
        except ControllerUnavailableError as exc:
            return {'status': exc.code, 'reason': str(exc)}
