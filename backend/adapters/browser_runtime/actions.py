"""8-interface WPE native agent contract with generation fencing & UNKNOWN commit semantics."""
from __future__ import annotations

from copy import deepcopy
from typing import Any, Mapping, Sequence

from .engine import EnvironmentTransportError
from .perception import PerceptionSnapshot, diff_perception_snapshots
from .selkies_stream import SelkiesStreamManager
from .takeover import HandoffCoordinator, redact_sensitive_data
from .wpe_driver import WPE_ENGINE_FAMILY, WPENativeDriver

AGENT_INTERFACES = (
    'observe',
    'act',
    'batch',
    'verify',
    'workspace',
    'credential',
    'handoff',
    'resume',
)


class WPEAgentContract:
    """Implements the 8-interface browser contract over WPENativeDriver + Selkies + Handoff."""

    def __init__(
        self,
        driver: WPENativeDriver,
        *,
        handoffs: HandoffCoordinator | None = None,
        streams: SelkiesStreamManager | None = None,
        credential_refs: Mapping[str, str] | None = None,
    ) -> None:
        self.driver = driver
        self.handoffs = handoffs or HandoffCoordinator()
        self.streams = streams or SelkiesStreamManager()
        self._credential_refs = dict(credential_refs or {})

    def _check_generation_fence(
        self,
        *,
        expected_scene_generation: int | None = None,
        expected_window_generation: int | None = None,
    ) -> dict[str, Any] | None:
        if self.driver.commit_status == 'UNKNOWN':
            return {
                'ok': False,
                'status': 'UNKNOWN',
                'code': 'COMMIT_UNKNOWN',
                'error': 'Session commit state is UNKNOWN; observe/reconcile required before mutation.',
                'scene_generation': self.driver.scene_generation,
                'window_generation': self.driver.window_generation,
            }
        if expected_scene_generation is not None and int(expected_scene_generation) != self.driver.scene_generation:
            return {
                'ok': False,
                'status': 'stale',
                'code': 'STALE_SCENE_GENERATION',
                'error': (
                    f'expected scene_generation={expected_scene_generation}, '
                    f'current={self.driver.scene_generation}'
                ),
                'scene_generation': self.driver.scene_generation,
                'window_generation': self.driver.window_generation,
            }
        if expected_window_generation is not None and int(expected_window_generation) != self.driver.window_generation:
            return {
                'ok': False,
                'status': 'stale',
                'code': 'STALE_WINDOW_GENERATION',
                'error': (
                    f'expected window_generation={expected_window_generation}, '
                    f'current={self.driver.window_generation}'
                ),
                'scene_generation': self.driver.scene_generation,
                'window_generation': self.driver.window_generation,
            }
        return None

    def _sync_stream(self) -> None:
        if self.streams.get_stream(self.driver.session_id) is not None:
            self.streams.sync_generation(
                self.driver.session_id,
                scene_generation=self.driver.scene_generation,
                window_generation=self.driver.window_generation,
                input_owner='human' if self.handoffs.is_session_paused(self.driver.session_id) else 'agent',
            )

    async def observe(
        self,
        *,
        include_frame: bool = True,
        expected_scene_generation: int | None = None,
        reconcile: bool = False,
    ) -> dict[str, Any]:
        """1/8: Observe current WPE AT-SPI perception tree + frame metadata."""
        if reconcile and self.driver.commit_status == 'UNKNOWN':
            snap = await self.driver.reconcile_unknown()
            self._sync_stream()
            return {
                'ok': True,
                'interface': 'observe',
                'status': 'CONFIRMED',
                'reconciled': True,
                'engine_family': WPE_ENGINE_FAMILY,
                'snapshot': snap.to_dict(),
            }
        if expected_scene_generation is not None and int(expected_scene_generation) != self.driver.scene_generation:
            return {
                'ok': False,
                'interface': 'observe',
                'status': 'stale',
                'code': 'STALE_SCENE_GENERATION',
                'scene_generation': self.driver.scene_generation,
                'window_generation': self.driver.window_generation,
            }
        if self.handoffs.is_screenshot_blocked(self.driver.session_id):
            include_frame = False
        snap = await self.driver.observe_perception(include_frame=include_frame)
        return {
            'ok': True,
            'interface': 'observe',
            'status': self.driver.commit_status,
            'engine_family': WPE_ENGINE_FAMILY,
            'snapshot': snap.to_dict(),
        }

    async def act(
        self,
        action: str,
        params: Mapping[str, Any] | None = None,
        *,
        expected_scene_generation: int | None = None,
        expected_window_generation: int | None = None,
        verify_readback: bool = True,
    ) -> dict[str, Any]:
        """2/8: Execute one fenced browser action with readback verification and UNKNOWN semantics."""
        if self.handoffs.is_session_paused(self.driver.session_id):
            return {
                'ok': False,
                'interface': 'act',
                'action': action,
                'status': 'waiting_user',
                'code': 'HANDOFF_REQUIRED',
                'scene_generation': self.driver.scene_generation,
                'window_generation': self.driver.window_generation,
            }
        fence_err = self._check_generation_fence(
            expected_scene_generation=expected_scene_generation,
            expected_window_generation=expected_window_generation,
        )
        if fence_err is not None:
            fence_err['interface'] = 'act'
            fence_err['action'] = action
            return fence_err

        args = dict(params or {})
        before: PerceptionSnapshot | None = await self.driver.observe_perception(include_frame=True) if verify_readback else None
        act_name = str(action or '').strip().lower()
        try:
            if act_name == 'navigate':
                await self.driver.navigate(str(args['url']))
            elif act_name == 'click':
                await self.driver.click(args['x'], args['y'])
            elif act_name == 'key':
                await self.driver.key(str(args['key']))
            elif act_name == 'type':
                await self.driver.type_text(str(args['text']))
            elif act_name == 'scroll':
                await self.driver.scroll(int(args.get('dx', 0)), int(args.get('dy', 0)))
            else:
                return {
                    'ok': False,
                    'interface': 'act',
                    'action': act_name,
                    'status': 'failed',
                    'code': 'UNSUPPORTED_ACTION',
                }
        except EnvironmentTransportError as exc:
            self._sync_stream()
            return {
                'ok': False,
                'interface': 'act',
                'action': act_name,
                'status': 'UNKNOWN' if exc.code == 'COMMIT_UNKNOWN' else 'failed',
                'code': exc.code,
                'error': str(exc),
                'scene_generation': self.driver.scene_generation,
                'window_generation': self.driver.window_generation,
            }

        self._sync_stream()
        readback = await self.driver.observe_perception(include_frame=True) if verify_readback else None
        delta = diff_perception_snapshots(before, readback) if readback is not None else None
        return {
            'ok': True,
            'interface': 'act',
            'action': act_name,
            'status': 'CONFIRMED',
            'scene_generation': self.driver.scene_generation,
            'window_generation': self.driver.window_generation,
            'readback': readback.to_dict() if readback is not None else None,
            'delta': delta,
        }

    async def batch(
        self,
        steps: Sequence[Mapping[str, Any]],
        *,
        expected_scene_generation: int | None = None,
        stop_on_error: bool = True,
    ) -> dict[str, Any]:
        """3/8: Execute an ordered sequence of fenced actions, advancing generation per confirmed step."""
        results: list[dict[str, Any]] = []
        next_gen = expected_scene_generation
        for idx, step in enumerate(steps):
            action = str(step.get('action') or '')
            params = step.get('params') if isinstance(step.get('params'), Mapping) else {}
            step_res = await self.act(
                action,
                params,
                expected_scene_generation=next_gen,
                verify_readback=bool(step.get('verify_readback', True)),
            )
            results.append({'step': idx, **step_res})
            if not step_res.get('ok'):
                if stop_on_error:
                    return {
                        'ok': False,
                        'interface': 'batch',
                        'status': step_res.get('status', 'failed'),
                        'failed_step': idx,
                        'results': results,
                        'scene_generation': self.driver.scene_generation,
                        'window_generation': self.driver.window_generation,
                    }
                next_gen = None
            else:
                next_gen = self.driver.scene_generation
        return {
            'ok': True,
            'interface': 'batch',
            'status': 'CONFIRMED',
            'results': results,
            'scene_generation': self.driver.scene_generation,
            'window_generation': self.driver.window_generation,
        }

    async def verify(
        self,
        *,
        expected_url: str | None = None,
        expected_text: str | None = None,
        expected_scene_generation: int | None = None,
    ) -> dict[str, Any]:
        """4/8: Readback assertion against live WPE perception snapshot."""
        fence_err = self._check_generation_fence(expected_scene_generation=expected_scene_generation)
        if fence_err is not None:
            fence_err['interface'] = 'verify'
            return fence_err
        snap = await self.driver.observe_perception(include_frame=False)
        checks: dict[str, bool] = {}
        if expected_url is not None:
            checks['url_matches'] = snap.url == expected_url
        if expected_text is not None:
            haystack = ' '.join(
                f'{el.label} {el.value or ""}' for el in snap.elements
            ) + f' {snap.title}'
            checks['text_present'] = expected_text in haystack
        passed = all(checks.values()) if checks else True
        return {
            'ok': passed,
            'interface': 'verify',
            'status': 'CONFIRMED' if passed else 'FAILED',
            'checks': checks,
            'scene_generation': snap.scene_generation,
            'window_generation': snap.window_generation,
            'url': snap.url,
        }

    async def workspace(self, op: str = 'status') -> dict[str, Any]:
        """5/8: Inspect scoped workspace, window metadata, profile dir, and verified downloads."""
        meta = self.driver.environment_metadata()
        win = await self.driver.window_info() if self.driver.is_ready() else {}
        return {
            'ok': True,
            'interface': 'workspace',
            'op': op,
            'environment': meta,
            'window': win,
            'downloads': self.driver.list_downloads(),
            'stream': self.streams.get_stream(self.driver.session_id),
        }

    async def credential(
        self,
        op: str = 'status',
        *,
        provider_id: str | None = None,
        credential_ref: str | None = None,
    ) -> dict[str, Any]:
        """6/8: Opaque credential-ref & SEAM-05 auth binding (never exposes secret bytes)."""
        if op == 'bind' and provider_id and credential_ref:
            self._credential_refs[provider_id] = f'opaque_ref:{len(credential_ref)}:{provider_id}'
        status = self.handoffs.auth_status(provider_id, session_id=self.driver.session_id)
        status['bound_providers'] = sorted(self._credential_refs.keys())
        status['interface'] = 'credential'
        return redact_sensitive_data(status)

    async def handoff(
        self,
        *,
        reason: str = 'manual',
        target_url: str | None = None,
        provider_id: str | None = None,
    ) -> dict[str, Any]:
        """7/8: Pause agent control and transfer input owner to human."""
        url = target_url or (await self.driver.current_url() if self.driver.is_ready() else 'about:blank')
        env_id = self.driver.environment.environment_id if self.driver.environment else None
        rec = self.handoffs.request_handoff(
            session_id=self.driver.session_id,
            reason=reason,
            target_url=url,
            provider_id=provider_id,
            environment_id=env_id,
            egolite_ready=True,
        )
        self._sync_stream()
        rec['interface'] = 'handoff'
        return redact_sensitive_data(rec)

    async def resume(
        self,
        handoff_id: str,
        *,
        user_confirmed: bool = False,
    ) -> dict[str, Any]:
        """8/8: Explicitly resume agent control only after user confirmation & live readiness check."""
        rec = self.handoffs.resume_after_user_auth(
            handoff_id,
            user_confirmed=user_confirmed,
            session_ready=lambda _sid, _r: self.driver.is_ready(),
        )
        self._sync_stream()
        rec['interface'] = 'resume'
        return redact_sensitive_data(rec)
