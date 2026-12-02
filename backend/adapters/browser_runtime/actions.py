"""8-interface WPE native agent contract with generation fencing & UNKNOWN commit semantics."""
from __future__ import annotations

from copy import deepcopy
from inspect import isawaitable
from typing import Any, Callable, Mapping, Sequence
import uuid

from adapters.plugin_gateway.contracts import PluginContractError
from adapters.plugin_gateway.security.cookie_import import PasswordInjectionContract, PasswordInjectionHandle
from adapters.plugin_gateway.security.vault import normalize_origin

from .engine import EnvironmentTransportError
from .perception import PerceptionSnapshot, diff_perception_snapshots
from .selkies_stream import SelkiesStreamManager, build_browser_pointer_envelope
from .takeover import HandoffCoordinator, redact_sensitive_data, sanitize_url_origin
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
        password_contract: PasswordInjectionContract | None = None,
        password_grant: Callable[[str], tuple[PasswordInjectionHandle, int] | None] | None = None,
        password_scope: tuple[str, str] | None = None,
        host_fill_password: Callable[[str, str, str], bool] | None = None,
    ) -> None:
        self.driver = driver
        self.handoffs = handoffs or HandoffCoordinator()
        self.streams = streams or SelkiesStreamManager()
        self._credential_refs = dict(credential_refs or {})
        self._password_contract = password_contract
        self._password_grant = password_grant
        self._password_scope = password_scope
        self._host_fill_password = host_fill_password
        self._password_capture_pause: str | None = None
        self._password_fill_unknown = False
        self._unconfirmed_password_fills: set[str] = set()
        self.streams.bind_pointer(driver.session_id, driver.pointer_tracker)

    def _capture_paused(self) -> bool:
        return self.handoffs.is_sensitive_capture_paused(self.driver.session_id)

    def _capture_denied(self, interface: str) -> dict[str, Any]:
        return {
            'ok': False, 'interface': interface, 'status': 'waiting_user',
            'code': 'SENSITIVE_CAPTURE_PAUSED',
            'scene_generation': self.driver.scene_generation,
            'window_generation': self.driver.window_generation,
        }

    def finish_password_fill(self) -> None:
        """Host callback after confirming the sensitive document is cleared or retired."""
        if self._password_capture_pause is not None:
            self.handoffs.release_sensitive_capture(self._password_capture_pause)
            self._password_capture_pause = None
        self._password_fill_unknown = False

    async def _fill_password(self, credential_ref: str | None) -> dict[str, Any]:
        result = {'interface': 'credential', 'ok': False, 'status': 'failed'}
        if not all((self._password_contract, self._password_grant, self._password_scope, self._host_fill_password)):
            return {**result, 'code': 'HOST_PASSWORD_FILL_UNAVAILABLE'}
        if not isinstance(credential_ref, str) or not credential_ref or not self.driver.is_ready():
            return {**result, 'code': 'E_GRANT_DENIED'}
        if credential_ref in self._unconfirmed_password_fills:
            return {**result, 'status': 'UNKNOWN', 'code': 'E_UNKNOWN_SIDE_EFFECT'}
        sid = self.driver.session_id
        if self.handoffs.is_session_paused(sid) or self._capture_paused():
            return self._capture_denied('credential')
        fence = self._check_generation_fence()
        if fence:
            return {**fence, 'interface': 'credential'}
        generation = (self.driver.scene_generation, self.driver.window_generation)
        attempted = False
        pause_started = False

        try:
            origin = normalize_origin(sanitize_url_origin(await self.driver.current_url()))
            if not origin.startswith('https://'):
                return {**result, 'code': 'E_GRANT_DENIED'}
            if self.handoffs.is_session_paused(sid) or self._capture_paused():
                return self._capture_denied('credential')
            if generation != (self.driver.scene_generation, self.driver.window_generation):
                return {**result, 'code': 'STALE_SCENE_GENERATION'}
            grant = self._password_grant(credential_ref)
            if grant is None:
                return {**result, 'code': 'E_GRANT_DENIED'}
            handle, host_generation = grant
            if (not isinstance(handle, PasswordInjectionHandle) or credential_ref != handle.handle_id
                    or (handle.principal, handle.profile) != self._password_scope or handle.origin != origin):
                return {**result, 'code': 'E_GRANT_DENIED'}

            def inject(selector: str, password: str) -> None:
                # This synchronous port must bind the live top-level origin and a
                # password field atomically and return only an acknowledgement.
                nonlocal attempted
                attempted = True
                try:
                    ack = self._host_fill_password(origin, selector, password)
                except Exception:
                    raise PluginContractError('E_UNKNOWN_SIDE_EFFECT', 'Password fill unconfirmed') from None
                if isawaitable(ack) and callable(getattr(ack, 'close', None)):
                    ack.close()
                if ack is not True:
                    raise PluginContractError('E_UNKNOWN_SIDE_EFFECT', 'Password fill unconfirmed')

            self._password_capture_pause = self.handoffs.pause_sensitive_capture('sensitive_input_guard', session_id=sid)
            pause_started = True
            receipt = self._password_contract.inject_password(
                handle, target_origin=origin, principal=handle.principal, profile=handle.profile,
                account=handle.account, grant_id=handle.grant_id, grant_generation=handle.grant_generation,
                host_generation=host_generation, injector_callback=inject,
            )
        except Exception as exc:
            if attempted:
                self._password_fill_unknown = True
                self._unconfirmed_password_fills.add(credential_ref)
                return {**result, 'status': 'UNKNOWN', 'code': 'E_UNKNOWN_SIDE_EFFECT'}
            code = getattr(exc, 'code', None)
            if code not in {'E_GRANT_DENIED', 'E_GRANT_REVOKED', 'E_AUTH_EXPIRED', 'E_STALE_GENERATION'}:
                code = 'E_GRANT_DENIED'
            return {**result, 'code': code}
        finally:
            if pause_started and not attempted:
                self.finish_password_fill()
        return {
            'interface': 'credential', 'ok': True, 'status': 'injected',
            'uses_remaining': receipt.uses_remaining,
        }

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

    def _sync_stream(self, *, action_id: str | None = None) -> None:
        sid = self.driver.session_id
        if self.streams.get_stream(sid) is not None:
            self.streams.sync_generation(
                sid,
                input_owner='human' if self.handoffs.is_session_paused(sid) else 'agent',
                action_id=action_id,
            )

    def pointer_state(
        self,
        *,
        handle: str | None = None,
        generation: int | None = None,
    ) -> dict[str, Any]:
        """Return authoritative browser-pointer/1 telemetry for the active WPE session."""
        stream = self.streams.get_stream(self.driver.session_id)
        paused = self.handoffs.is_session_paused(self.driver.session_id)
        connected = bool(stream['connected']) if stream is not None else self.driver.is_ready()
        if not self.driver.is_ready():
            connected = False
        if not connected:
            owner = 'none'
        elif paused or (stream is not None and stream.get('input_owner') == 'human'):
            owner = 'human'
        else:
            owner = 'agent'
        mode = str(stream.get('mode') or 'normal') if stream is not None else 'normal'
        snap = self.driver.pointer_state()
        ptr = dict(snap['pointer'])
        if paused and connected:
            ptr['state'] = 'paused'
            ptr['button_down'] = False
            ptr['drag_origin'] = None
        if self.driver.commit_status != 'CONFIRMED':
            ptr['confirmed'] = False
            ptr['state'] = 'disconnected' if self.driver.commit_status == 'CLOSED' else 'paused'
        return build_browser_pointer_envelope(
            handle=handle or (stream['stream_id'] if stream is not None else self.driver.session_id),
            generation=generation if generation is not None else self.driver.scene_generation,
            scene_generation=self.driver.scene_generation,
            window_generation=self.driver.window_generation,
            owner=owner,
            connected=connected,
            mode=mode,
            viewport=self.driver.viewport,
            event_seq=snap['event_seq'],
            timestamp_ms=snap['timestamp_ms'],
            pointer=ptr,
        )

    async def observe(
        self,
        *,
        include_frame: bool = True,
        expected_scene_generation: int | None = None,
        reconcile: bool = False,
    ) -> dict[str, Any]:
        """1/8: Observe current WPE AT-SPI perception tree + frame metadata."""
        if self._capture_paused():
            return self._capture_denied('observe')
        if reconcile and self.driver.commit_status == 'UNKNOWN':
            if self.handoffs.is_screenshot_blocked(self.driver.session_id):
                return self._capture_denied('observe')
            snap = await self.driver.reconcile_unknown()
            if self.handoffs.is_screenshot_blocked(self.driver.session_id):
                return self._capture_denied('observe')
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
        if self._capture_paused() or (include_frame and self.handoffs.is_screenshot_blocked(self.driver.session_id)):
            return self._capture_denied('observe')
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
        if self._password_fill_unknown:
            return {
                'ok': False, 'interface': 'act', 'status': 'UNKNOWN',
                'code': 'E_UNKNOWN_SIDE_EFFECT',
            }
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
        action_id = str(args.get('action_id') or f'act_{uuid.uuid4().hex[:12]}')
        include_frame = not self.handoffs.is_screenshot_blocked(self.driver.session_id)
        before: PerceptionSnapshot | None = None
        if verify_readback and not self._capture_paused():
            before = await self.driver.observe_perception(include_frame=include_frame)
            if self._capture_paused() or (include_frame and self.handoffs.is_screenshot_blocked(self.driver.session_id)):
                before = None
        act_name = str(action or '').strip().lower()
        try:
            if act_name == 'navigate':
                await self.driver.navigate(str(args['url']), action_id=action_id)
            elif act_name == 'move':
                await self.driver.move(args['x'], args['y'], action_id=action_id)
            elif act_name == 'mouse_down':
                await self.driver.mouse_down(args['x'], args['y'], button=str(args.get('button', 'left')), action_id=action_id)
            elif act_name == 'mouse_up':
                await self.driver.mouse_up(args['x'], args['y'], button=str(args.get('button', 'left')), action_id=action_id)
            elif act_name == 'drag':
                await self.driver.drag(args['x1'], args['y1'], args['x2'], args['y2'], action_id=action_id)
            elif act_name == 'stationary':
                self.driver.mark_pointer_stationary(action_id=action_id)
            elif act_name == 'click':
                await self.driver.click(args['x'], args['y'], action_id=action_id)
            elif act_name == 'key':
                await self.driver.key(str(args['key']), action_id=action_id)
            elif act_name in ('type', 'type_text'):
                await self.driver.type_text(str(args['text']), action_id=action_id)
            elif act_name == 'scroll':
                await self.driver.scroll(int(args.get('dx', 0)), int(args.get('dy', 0)), action_id=action_id)
            else:
                return {
                    'ok': False,
                    'interface': 'act',
                    'action': act_name,
                    'status': 'failed',
                    'code': 'UNSUPPORTED_ACTION',
                }
        except EnvironmentTransportError as exc:
            return {
                'ok': False,
                'interface': 'act',
                'action': act_name,
                'status': 'UNKNOWN' if exc.code == 'COMMIT_UNKNOWN' else 'failed',
                'code': exc.code,
                'error': 'WPE action failed during private input' if self._capture_paused() else str(exc),
                'scene_generation': self.driver.scene_generation,
                'window_generation': self.driver.window_generation,
                'pointer': self.driver.pointer_state()['pointer'],
            }

        readback = None
        if before is not None and not self._capture_paused():
            include_frame = not self.handoffs.is_screenshot_blocked(self.driver.session_id)
            readback = await self.driver.observe_perception(include_frame=include_frame)
            if self._capture_paused() or (include_frame and self.handoffs.is_screenshot_blocked(self.driver.session_id)):
                readback = None
        delta = diff_perception_snapshots(before, readback) if readback is not None else None
        return {
            'ok': True,
            'interface': 'act',
            'action': act_name,
            'action_id': action_id,
            'status': 'CONFIRMED',
            'scene_generation': self.driver.scene_generation,
            'window_generation': self.driver.window_generation,
            'pointer': self.driver.pointer_state()['pointer'],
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
        if self._capture_paused():
            return self._capture_denied('verify')
        fence_err = self._check_generation_fence(expected_scene_generation=expected_scene_generation)
        if fence_err is not None:
            fence_err['interface'] = 'verify'
            return fence_err
        snap = await self.driver.observe_perception(include_frame=False)
        if self._capture_paused():
            return self._capture_denied('verify')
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
        if self._capture_paused():
            return self._capture_denied('workspace')
        meta = self.driver.environment_metadata()
        win = await self.driver.window_info() if self.driver.is_ready() else {}
        if self._capture_paused():
            return self._capture_denied('workspace')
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
        if op == 'fill_password':
            return await self._fill_password(credential_ref)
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
        )
        self._sync_stream(action_id=f'control_{uuid.uuid4().hex}')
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
        self._sync_stream(action_id=f'control_{uuid.uuid4().hex}')
        rec['interface'] = 'resume'
        return redact_sensitive_data(rec)
