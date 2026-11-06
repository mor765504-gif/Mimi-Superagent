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
from .execution_port import parse_result


class ProcessBridge:
    def __init__(self, loop, profiles, authorize, *, interval=.1):
        if not callable(authorize) or not 0 < interval <= 5:
            raise ValueError('current_authorizer_and_interval_required')
        self.loop, self.profiles, self.authorize = loop, dict(profiles), authorize
        self.interval = interval
        self.instance_id = uuid.uuid4().hex
        self.executor = None
        self.tickets = {}
        self.closed = False

    def attach(self, executor):
        self.executor = executor

    def new_reference(self):
        return dict(version=1, backend_kind='process', execution_id='exec-' + uuid.uuid4().hex,
                    instance_id=self.instance_id)

    def _allowed(self, binding, profile):
        try:
            return self.authorize(copy.deepcopy(binding), profile.name) is True
        except Exception:
            return False

    def preflight(self, binding):
        prohibited = {'argv', 'command', 'cwd', 'env', 'credential', 'credentials', 'api_key', 'token'}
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
        try:
            profile.input_bytes(binding)
        except (ValueError, TypeError):
            return {'status': 'WAIT_CAPABILITY', 'error': 'executor_input_invalid'}
        return None

    def start(self, attempt_id, basis, binding, native_ref):
        if attempt_id in self.tickets:
            return
        ticket = dict(basis=copy.deepcopy(basis), binding=copy.deepcopy(binding), ref=native_ref,
                      process=None, reason=None, finished=False, quiet=False,
                      started=asyncio.Event(), receipt=None)
        self.tickets[attempt_id] = ticket
        ticket['future'] = self.loop.create_task(self._run(attempt_id, ticket))
        # Consume background failures; durable events remain retryable by observe.
        ticket['future'].add_done_callback(lambda f: None if f.cancelled() else f.exception())

    def stop(self, attempt_id):
        ticket = self.tickets.get(attempt_id)
        if ticket is None:
            return False
        if not ticket['finished']:
            ticket['reason'] = ticket['reason'] or 'CANCELLED'
        return True

    async def deliver(self, delivery_id, native_ref, input, basis):
        return {'status': 'CONFLICT', 'error': 'CAPABILITY_UNAVAILABLE:live_input'}

    def snapshot(self, attempt_id):
        t = self.tickets.get(attempt_id)
        if t is None:
            return {'known': False, 'reason': 'no live instance binding'}
        return {'known': True, 'finished': t['finished'], 'quiet': t['quiet'],
                'capabilities': self.profiles[t['binding']['executor_ref']].capabilities()}

    async def wait_started(self, attempt_id):
        await asyncio.wait_for(self.tickets[attempt_id]['started'].wait(), 5)

    async def wait(self, attempt_id):
        await asyncio.shield(self.tickets[attempt_id]['future'])

    def _emit(self, attempt_id, kind, evidence):
        return self.executor.event(attempt_id, kind, evidence)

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
        if proc is None or proc.returncode is not None:
            return True
        for sig in (signal.SIGTERM, signal.SIGKILL):
            if proc.returncode is not None:
                break
            try:
                os.killpg(proc.pid, sig)
            except (ProcessLookupError, PermissionError):
                pass
            if sig == signal.SIGTERM:
                await asyncio.sleep(.1)
        try:
            await asyncio.wait_for(proc.wait(), 1)
        except TimeoutError:
            return False
        return proc.returncode is not None

    async def _run(self, attempt_id, t):
        profile = self.profiles[t['binding']['executor_ref']]
        proc, readers, stdout = None, [], bytearray()
        consumed = 0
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
        async def feed():
            try:
                proc.stdin.write(profile.input_bytes(t['binding']))
                await proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                proc.stdin.close()
        try:
            if t['reason'] or self.preflight(t['binding']) is not None:
                t['reason'] = t['reason'] or 'AUTHORITY_REVOKED'
            else:
                proc = await asyncio.create_subprocess_exec(*profile.argv, cwd=profile.cwd,
                    env=dict(profile.env), stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                    start_new_session=True, limit=min(profile.output_limit + 1, 65536))
                t['process'] = proc
                t['started'].set()
                self._emit(attempt_id, 'execution_started', {'basis': t['basis']})
                readers = [self.loop.create_task(read(proc.stdout, True)),
                           self.loop.create_task(read(proc.stderr, False)), self.loop.create_task(feed())]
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
            if not t['reason'] and not self._allowed(t['binding'], profile):
                t['reason'] = 'AUTHORITY_REVOKED'
            if not t['reason'] and exit_code != 0:
                t['reason'] = 'PROCESS_EXIT'
            if not t['reason']:
                try:
                    summary = parse_result(profile.codec, bytes(stdout))
                except (ValueError, TypeError, KeyError, UnicodeError):
                    t['reason'] = 'INVALID_RESULT'
            t['finished'] = True
            t['quiet'] = self._quiet(proc)
            # No terminal receipt while signalling failed and the owned process is live.
            t['receipt'] = None if proc is not None and proc.returncode is None else dict(
                results=[dict(status='error' if t['reason'] else 'completed',
                    summary=summary, exit_code=exit_code, error_class=t['reason'])],
                executor=profile.descriptor())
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
            self._emit(attempt_id, 'execution_finished', dict(receipt_id=ref,
                result_ref=ref, receipt=t['receipt'], basis=t['basis']))
        if t['quiet']:
            self._emit(attempt_id, 'execution_quiet', {'reason': 'owned_process_group_absent'})

    async def reconcile(self, attempt_id, row):
        t = self.tickets.get(attempt_id)
        if t is None:
            return  # Cold unknown is not proof of no process or no external effect.
        if t['finished']:
            t['quiet'] = t['quiet'] or self._quiet(t['process'])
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
