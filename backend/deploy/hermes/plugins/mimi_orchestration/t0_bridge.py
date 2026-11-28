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
        self.controller = controller

    def status(self) -> dict[str, Any]:
        owner = self.controller.active_owner()
        return {
            'ok': True,
            'role': 'T0=C0=Mimi',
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
