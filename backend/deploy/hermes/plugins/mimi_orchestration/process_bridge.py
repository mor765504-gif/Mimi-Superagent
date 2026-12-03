"""Opt-in subprocess lifecycle behind the existing durable NativeExecutor port.

Only trusted registered profiles choose argv/env/cwd. This is not a sandbox and
never grants an external CLI the C0/Core credentials. A cold unknown attempt is
not reattached by PID or rerun. Same-host writer takeover retains this bridge.
"""
import asyncio
import copy
import os
import signal
import uuid
from .contracts import ContractError, sanitize_seat_id, stable_id, validate_mcp_tool_scopes
from .execution_port import (
    ScopedMcpBridge,
    WorkdirLeaseRegistry,
    parse_result_with_metadata,
)


class ProcessBridge:
    def __init__(self, loop, profiles, authorize, *, interval=.1, workdir_leases=None, mcp_bridge=None, preflight_timeout=5.0, reap_pgid_on_normal_exit: bool = False):
        if not callable(authorize) or not 0 < interval <= 5:
            raise ValueError('current_authorizer_and_interval_required')
        self.loop, self.profiles, self.authorize = loop, dict(profiles), authorize
        self.interval = interval
        self.preflight_timeout = max(0.05, float(preflight_timeout))
        self.reap_pgid_on_normal_exit = bool(reap_pgid_on_normal_exit)
        self.workdir_leases = workdir_leases if workdir_leases is not None else WorkdirLeaseRegistry()
        self.mcp_bridge = mcp_bridge
        self.instance_id = uuid.uuid4().hex
        self.executor = None
        self.tickets = {}
        self.closed = False

    def attach(self, executor):
        self.executor = executor

    def new_reference(self):
        return dict(version=1, backend_kind='process', execution_id='exec-' + uuid.uuid4().hex,
                    instance_id=self.instance_id)

    def capabilities(self, binding=None):
        ref = (binding or {}).get('executor_ref') if isinstance(binding, dict) else None
        profile = self.profiles.get(ref) if ref else None
        if profile is not None:
            return profile.capabilities()
        return dict(kind='process', backend_kind='process', structured_output=False,
                    live_input=False, resume=False, native_session_id=False,
                    cancel_receipt=True, mcp_support=False, isolated_seat_workdir=False,
                    boundary='host-configured-process', sandbox_verified=False)

    def scoped_mcp_bridge(self, binding, identity):
        profile = self.profiles.get((binding or {}).get('executor_ref'))
        if profile is None:
            raise ValueError('executor_not_authorized')
        requested = (binding or {}).get('mcp_tool_scopes')
        scopes = validate_mcp_tool_scopes(requested) if requested is not None else profile.mcp_tool_scopes
        if not set(scopes) <= set(profile.mcp_tool_scopes):
            raise PermissionError('mcp_scope_escalation_denied')
        pinned_gens = {}
        pinned_grants = {}
        for item in ((binding or {}).get('mcp_tools') or ()):
            if isinstance(item, dict) and isinstance(item.get('tool_key'), str):
                if item.get('generation') is not None:
                    pinned_gens[item['tool_key']] = item['generation']
                if item.get('grant_id') is not None:
                    pinned_grants[item['tool_key']] = item['grant_id']
        return ScopedMcpBridge(
            self.mcp_bridge,
            identity,
            scopes,
            session_id=(binding or {}).get('native_session_key'),
            run_id=(binding or {}).get('task_id'),
            pinned_generations=pinned_gens or None,
            pinned_grant_ids=pinned_grants or None,
        )

    def _allowed(self, binding, profile):
        try:
            return self.authorize(copy.deepcopy(binding), profile.name) is True
        except Exception:
            return False

    def preflight(self, binding):
        prohibited = {
            'argv', 'command', 'cwd', 'env', 'credential', 'credentials',
            'api_key', 'token', 'seat_workdir', 'workdir',
        }
        profile = self.profiles.get(binding.get('executor_ref'))
        valid = (not self.closed and os.name == 'posix' and profile is not None
                 and not prohibited.intersection(binding)
                 and all(binding.get(k) == v for k, v in profile.descriptor().items())
                 and all(isinstance(binding.get(k), str) and binding[k]
                         for k in ('principal_ref', 'scope_ref', 'execution_profile_ref', 'environment_ref')))
        if not valid or not self._allowed(binding, profile):
            return {'status': 'WAIT_CAPABILITY', 'error': 'executor_not_authorized'}
        if not profile.available():
            return {'status': 'WAIT_CAPABILITY', 'error': 'executor_version_or_environment_changed'}
        if binding.get('seat_id') is not None:
            try:
                sanitize_seat_id(binding['seat_id'])
            except ContractError:
                return {'status': 'WAIT_CAPABILITY', 'error': 'seat_id_invalid'}
        if 'mcp_tool_scopes' in binding and binding['mcp_tool_scopes'] is not None:
            try:
                req_scopes = validate_mcp_tool_scopes(binding['mcp_tool_scopes'])
            except ContractError:
                return {'status': 'WAIT_CAPABILITY', 'error': 'mcp_scope_invalid'}
            if not set(req_scopes) <= set(profile.mcp_tool_scopes):
                return {'status': 'WAIT_CAPABILITY', 'error': 'mcp_scope_escalation_denied'}
        if binding.get('require_mcp_bridge') is True and self.mcp_bridge is None:
            return {'status': 'WAIT_CAPABILITY', 'error': 'mcp_bridge_unavailable'}
        try:
            profile.build_argv(binding)
        except ValueError as exc:
            return {'status': 'WAIT_CAPABILITY', 'error': str(exc)}
        try:
            profile.input_bytes(binding)
        except (ValueError, TypeError):
            return {'status': 'WAIT_CAPABILITY', 'error': 'executor_input_invalid'}
        return None

    async def preflight_async(self, binding, *, timeout=None):
        """Run process preflight off-loop under a finite deadline (AWC-7)."""
        budget = self.preflight_timeout if timeout is None else max(0.05, float(timeout))
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self.preflight, copy.deepcopy(binding)),
                timeout=budget,
            )
        except asyncio.TimeoutError:
            return {
                'status': 'WAIT_CAPABILITY',
                'error': 'executor_preflight_timeout',
                'phase': 'init_probe_timeout',
            }

    def start(self, attempt_id, basis, binding, native_ref):
        if attempt_id in self.tickets:
            return
        ticket = dict(basis=copy.deepcopy(basis), binding=copy.deepcopy(binding), ref=native_ref,
                      process=None, reason=None, finished=False, quiet=False,
                      started=asyncio.Event(), receipt=None, external_session_id=None,
                      run_cwd=None)
        self.tickets[attempt_id] = ticket
        ticket['future'] = self.loop.create_task(self._run(attempt_id, ticket))
        # Consume background failures; durable events remain retryable by observe.
        ticket['future'].add_done_callback(lambda f: None if f.cancelled() else f.exception())

    def stop(self, attempt_id):
        ticket = self.tickets.get(attempt_id)
        if ticket is None:
            return False
        if not ticket['finished'] or not ticket['quiet']:
            ticket['reason'] = ticket['reason'] or 'CANCELLED'
        proc = ticket.get('process')
        if ticket['finished'] and not ticket['quiet'] and proc is not None and not self._quiet(proc):
            reap = ticket.get('reap_future')
            if reap is None or reap.done():
                async def _reap_pgrp():
                    await self._terminate(proc)
                    ticket['quiet'] = ticket['quiet'] or self._quiet(proc)
                    self._persist(attempt_id, ticket)
                fut = self.loop.create_task(_reap_pgrp())
                fut.add_done_callback(lambda f: None if f.cancelled() else f.exception())
                ticket['reap_future'] = fut
        return True

    async def deliver(self, delivery_id, native_ref, input, basis):
        return {'status': 'CONFLICT', 'error': 'CAPABILITY_UNAVAILABLE:live_input', 'live_input': False}

    async def nudge(self, attempt_id, native_ref=None, payload=None):
        return {'status': 'CAPABILITY_UNAVAILABLE', 'error': 'CAPABILITY_UNAVAILABLE:live_input', 'live_input': False}

    async def steer(self, attempt_id, native_ref=None, payload=None):
        return {'status': 'CAPABILITY_UNAVAILABLE', 'error': 'CAPABILITY_UNAVAILABLE:live_input', 'live_input': False}

    def snapshot(self, attempt_id):
        t = self.tickets.get(attempt_id)
        if t is None:
            return {'known': False, 'status': 'UNKNOWN', 'reason': 'no live instance binding'}
        return {'known': True, 'finished': t['finished'], 'quiet': t['quiet'],
                'reason': t['reason'], 'external_session_id': t.get('external_session_id'),
                'capabilities': self.profiles[t['binding']['executor_ref']].capabilities()}

    async def wait_started(self, attempt_id):
        await asyncio.wait_for(self.tickets[attempt_id]['started'].wait(), 5)

    async def wait(self, attempt_id):
        await asyncio.shield(self.tickets[attempt_id]['future'])

    def _emit(self, attempt_id, kind, evidence, fact_id=None):
        return self.executor.event(attempt_id, kind, evidence, fact_id=fact_id)

    @staticmethod
    def _quiet(proc):
        if proc is None:
            return True
        if proc.returncode is None:
            return False
        try:
            os.killpg(proc.pid, 0)
            return False
        except ProcessLookupError:
            return True
        except PermissionError:
            return False

    async def _terminate(self, proc):
        # A signal denial or exit race is not proof that the process stopped.
        # Only signal a live handle owned by this bridge; never a recovered PID.
        # Signal the entire process group (SIGTERM -> SIGKILL) whenever _quiet(proc)
        # is False, even if the parent leader already exited while children survive.
        if proc is None or self._quiet(proc):
            return True
        for sig in (signal.SIGTERM, signal.SIGKILL):
            if self._quiet(proc):
                break
            try:
                os.killpg(proc.pid, sig)
            except (ProcessLookupError, PermissionError):
                pass
            if sig == signal.SIGTERM:
                deadline = self.loop.time() + 0.15
                while not self._quiet(proc) and self.loop.time() < deadline:
                    if proc.returncode is None:
                        try:
                            await asyncio.wait_for(proc.wait(), min(0.02, max(0.005, deadline - self.loop.time())))
                        except TimeoutError:
                            pass
                    else:
                        await asyncio.sleep(0.02)
            else:
                if proc.returncode is None:
                    try:
                        await asyncio.wait_for(proc.wait(), 1.0)
                    except TimeoutError:
                        return False
                deadline = self.loop.time() + 0.25
                while not self._quiet(proc) and self.loop.time() < deadline:
                    await asyncio.sleep(0.01)
        if proc.returncode is None:
            try:
                await asyncio.wait_for(proc.wait(), 1.0)
            except TimeoutError:
                return False
        return self._quiet(proc)

    async def _run(self, attempt_id, t):
        profile = self.profiles[t['binding']['executor_ref']]
        proc, readers, stdout = None, [], bytearray()
        consumed = 0
        lease_acquired = False
        stdin_fed_ok = False
        required_input_items: list[dict] = []
        parsed_meta: dict | None = None

        async def read(stream, keep):
            nonlocal consumed
            while True:
                chunk = await stream.read(4096)
                if not chunk:
                    return
                consumed += len(chunk)
                if consumed > profile.output_limit:
                    t['reason'] = t['reason'] or 'OUTPUT_LIMIT'
                elif keep:
                    stdout.extend(chunk)

        async def feed(payload_bytes: bytes):
            nonlocal stdin_fed_ok
            try:
                proc.stdin.write(payload_bytes)
                await proc.stdin.drain()
                stdin_fed_ok = True
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                proc.stdin.close()

        try:
            if t['reason'] or (await self.preflight_async(t['binding'])) is not None:
                t['reason'] = t['reason'] or 'AUTHORITY_REVOKED'
            else:
                try:
                    run_argv = profile.build_argv(t['binding'])
                    run_cwd = profile.resolve_cwd(attempt_id, t['binding'], create=True)
                    stdin_payload = profile.input_bytes(t['binding'])
                except (ValueError, ContractError, OSError):
                    t['reason'] = 'WORKDIR_OR_ARGV_INVALID'
                    run_argv = None
                    run_cwd = None
                    stdin_payload = b''
                required_ids = list((t.get('basis') or {}).get('required_input_ids') or [])
                if not t['reason'] and required_ids:
                    if not getattr(profile, 'accepts_amended_inputs', False):
                        t['reason'] = 'REQUIRED_INPUT_UNSUPPORTED'
                    else:
                        rec_inputs = ((t['binding'].get('recovery_context') or {}).get('inputs') or [])
                        by_mid = {
                            item['message_id']: item
                            for item in rec_inputs
                            if isinstance(item, dict) and isinstance(item.get('message_id'), str)
                        }
                        if any(mid not in by_mid for mid in required_ids):
                            t['reason'] = 'REQUIRED_INPUT_MISSING'
                        else:
                            required_input_items = [by_mid[mid] for mid in required_ids]
                if not t['reason'] and run_cwd is not None:
                    if not self.workdir_leases.acquire(attempt_id, run_cwd):
                        t['reason'] = 'SHARED_CWD_CONFLICT'
                    else:
                        lease_acquired = True
                        t['run_cwd'] = run_cwd
                if not t['reason']:
                    proc = await asyncio.create_subprocess_exec(*run_argv, cwd=run_cwd,
                        env=dict(profile.env), stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                        start_new_session=True, limit=min(profile.output_limit + 1, 65536))
                    t['process'] = proc
                    t['started'].set()
                    self._emit(attempt_id, 'execution_started', {
                        'basis': t['basis'],
                        'seat_workdir_isolated': bool(profile.seat_workdir_root),
                    })
                    readers = [self.loop.create_task(read(proc.stdout, True)),
                               self.loop.create_task(read(proc.stderr, False)),
                               self.loop.create_task(feed(stdin_payload))]
                    deadline = self.loop.time() + profile.timeout
                    while proc.returncode is None:
                        if not self._allowed(t['binding'], profile):
                            t['reason'] = t['reason'] or 'AUTHORITY_REVOKED'
                        if self.loop.time() >= deadline:
                            t['reason'] = t['reason'] or 'TIMEOUT'
                        if t['reason']:
                            await self._terminate(proc)
                            break
                        await asyncio.sleep(min(self.interval, max(.001, deadline - self.loop.time())))
                    # A detached descendant may retain the pipe; never hang the host.
                    done, pending = await asyncio.wait(readers, timeout=.3)
                    if pending:
                        t['reason'] = t['reason'] or 'PIPE_NOT_CLOSED'
                        for future in pending: future.cancel()
                    await asyncio.gather(*readers, return_exceptions=True)
        except asyncio.CancelledError:
            t['reason'] = t['reason'] or 'HOST_SHUTDOWN'
            await self._terminate(proc)
        except Exception:
            t['reason'] = t['reason'] or 'PROCESS_ERROR'
            await self._terminate(proc)
        finally:
            for future in readers:
                if not future.done(): future.cancel()
            if readers: await asyncio.gather(*readers, return_exceptions=True)
            t['started'].set()
            exit_code = proc.returncode if proc else None
            summary = ''
            external_session_id = None
            if not t['reason'] and not self._allowed(t['binding'], profile):
                t['reason'] = 'AUTHORITY_REVOKED'
            if not t['reason'] and exit_code != 0:
                t['reason'] = 'PROCESS_EXIT'
            if not t['reason']:
                try:
                    parsed = parse_result_with_metadata(profile.codec, bytes(stdout))
                    parsed_meta = parsed
                    summary = parsed['summary']
                    external_session_id = parsed['external_session_id']
                except (ValueError, TypeError, KeyError, UnicodeError):
                    t['reason'] = 'INVALID_RESULT'
            if not t['reason'] and required_input_items and getattr(profile, 'accepts_amended_inputs', False):
                turns_ok = bool(
                    parsed_meta
                    and (
                        parsed_meta.get('external_session_id') is not None
                        or (type(parsed_meta.get('num_turns')) is int and parsed_meta['num_turns'] >= 1)
                    )
                )
                if not stdin_fed_ok or not turns_ok:
                    t['reason'] = 'AMENDED_INPUT_STEP_UNPROVEN'
                else:
                    delivery_ids = []
                    for item in required_input_items:
                        delivery_id = stable_id(item['message_id'], attempt_id, t['ref'])
                        delivery_ids.append(delivery_id)
                        self._emit(
                            attempt_id,
                            'input_queued',
                            {
                                'message_id': item['message_id'],
                                'delivery_id': delivery_id,
                                'input': item,
                            },
                            fact_id=f"input_queued:{delivery_id}",
                        )
                    trace_id = f"{t['ref']['execution_id']}:amended-turn"
                    self._emit(
                        attempt_id,
                        'request_included',
                        {
                            'request_trace_id': trace_id,
                            'basis': t['basis'],
                            'delivery_ids': delivery_ids,
                        },
                        fact_id=f"request_included:{trace_id}",
                    )
                    self._emit(
                        attempt_id,
                        'step_observed',
                        {
                            'request_trace_id': trace_id,
                            'external_session_id': external_session_id,
                            'num_turns': parsed_meta.get('num_turns') if parsed_meta else None,
                        },
                        fact_id=f"step_observed:{trace_id}",
                    )
            t['external_session_id'] = external_session_id
            if external_session_id and self.executor is not None and callable(getattr(self.executor, 'bind_session', None)):
                try:
                    self.executor.bind_session(attempt_id, external_session_id)
                except Exception:
                    pass
            t['finished'] = True
            reap_on_exit = bool(
                self.reap_pgid_on_normal_exit
                or (isinstance(t.get('binding'), dict) and t['binding'].get('reap_pgid_on_normal_exit'))
                or getattr(profile, 'reap_pgid_on_normal_exit', False)
            )
            if proc is not None and reap_on_exit and not self._quiet(proc):
                await self._terminate(proc)
            t['quiet'] = self._quiet(proc)
            if lease_acquired and t['quiet']:
                self.workdir_leases.release(attempt_id)
            row_status = 'cancelled' if t['reason'] == 'CANCELLED' else ('error' if t['reason'] else 'completed')
            result_row = dict(
                status=row_status,
                summary=summary,
                exit_code=exit_code,
                error_class=t['reason'],
                cancelled=(t['reason'] == 'CANCELLED'),
            )
            if external_session_id is not None:
                result_row['external_session_id'] = external_session_id
            # No terminal receipt while signalling failed and the owned process is live.
            t['receipt'] = None if proc is not None and proc.returncode is None else dict(
                results=[result_row],
                executor=dict(profile.descriptor(), capabilities=profile.capabilities()))
            self._persist(attempt_id, t)

    def _persist(self, attempt_id, t):
        if t['finished'] and t['receipt'] is None:
            proc = t['process']
            if proc is not None and proc.returncode is None:
                self._emit(attempt_id, 'execution_error', dict(
                    basis=t['basis'], error_class='STOP_UNCONFIRMED'))
                return
            t['receipt'] = dict(results=[dict(status='error', summary='',
                exit_code=proc.returncode if proc is not None else None,
                error_class=t['reason'] or 'STOP_UNCONFIRMED')])
        if t['receipt'] is not None:
            ref = t['ref']['execution_id'] + ':result'
            ev = dict(receipt_id=ref, result_ref=ref, receipt=t['receipt'], basis=t['basis'])
            if t.get('external_session_id') is not None:
                ev['external_session_id'] = t['external_session_id']
            self._emit(attempt_id, 'execution_finished', ev)
        if t['quiet']:
            self.workdir_leases.release(attempt_id)
            self._emit(attempt_id, 'execution_quiet', {'reason': 'owned_process_group_absent'})

    async def reconcile(self, attempt_id, row):
        t = self.tickets.get(attempt_id)
        if t is None:
            return  # Cold unknown is not proof of no process or no external effect.
        if t['finished']:
            proc = t.get('process')
            if not t['quiet'] and t.get('reason') and proc is not None and not self._quiet(proc):
                await self._terminate(proc)
            t['quiet'] = t['quiet'] or self._quiet(proc)
            self._persist(attempt_id, t)

    async def close(self):
        self.closed = True
        for key in self.tickets:
            self.stop(key)
        pending = [t['future'] for t in self.tickets.values() if not t['future'].done()]
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        uncertain = False
        for key, ticket in self.tickets.items():
            await self._terminate(ticket['process'])
            ticket['quiet'] = self._quiet(ticket['process'])
            self._persist(key, ticket)
            uncertain = uncertain or not ticket['quiet']
        if uncertain:
            raise RuntimeError('PROCESS_STOP_UNCONFIRMED')
