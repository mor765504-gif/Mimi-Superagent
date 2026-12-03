"""Bounded Unix socket service and typed clients; one control writer process.

Tokens bind synthetic local channels to host contexts. They are not production
credentials or a claim of isolation from other processes running as the same UID.
"""
from __future__ import annotations
import json
import logging
import math
import os
from pathlib import Path
import socket
import socketserver
import threading
from .contracts import PROTOCOL, ControlRequest, ControlResult, StateView, Event, Checkpoint, HandoffState, Lease, from_wire, to_wire, freeze
from .authority import Authority
from .convergence_loop import ContinuousConvergenceController
from .store import Store

MAX_FRAME=1024*1024

class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(3)
        try:
            line=self.rfile.readline(MAX_FRAME+1)
            if not line.endswith(b'\n') or len(line)>MAX_FRAME: raise ValueError('invalid frame')
            request=json.loads(line,parse_constant=lambda _: (_ for _ in ()).throw(ValueError('nonfinite JSON')))
            response=self.server.control._handle(request)
        except (ValueError,TypeError,KeyError,UnicodeError):
            response={'error':'denied','reason':'invalid or unauthenticated protocol request'}
        except (TimeoutError,OSError):
            return
        except Exception:
            # Preserve private state and keep serving named reads; no traceback/payload disclosure.
            response={'error':'failed','reason':'control service request failed'}
        try:
            self.wfile.write(json.dumps(to_wire(response),separators=(',',':'),allow_nan=False).encode()+b'\n')
        except OSError:
            pass  # Accepted mutation remains durable; retry SAME request ID.

class ConvergenceDriver:
    """Drive the host-bound controller against the same fenced Store writer."""

    def __init__(self, controller: ContinuousConvergenceController, *, poll_interval=0.25):
        if not isinstance(controller, ContinuousConvergenceController) or not (0 < poll_interval < math.inf):
            raise ValueError('finite host convergence binding required')
        self.controller = controller
        self.lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        self._interval = poll_interval
        self._error = None

    def targets(self):
        targets = {}
        for requirement in self.controller.denominator_map.requirements:
            for task_id in requirement.task_ids:
                targets.setdefault(task_id, set()).update(requirement.acceptance_refs)
        return targets

    def validate_target(self, repo_id, task_id, acceptance_refs):
        refs = self.targets().get(task_id)
        if repo_id != self.controller.repo_id or refs is None or set(acceptance_refs) != refs:
            raise ValueError('mandate is outside the trusted convergence denominator')

    def validate_task(self, spec):
        self.validate_target(spec.repo_id, spec.task_id, spec.acceptance_refs)

    def status(self):
        with self.lock:
            report = self.controller.evaluate_termination().to_dict()
            if self._error is not None:
                report['driver_error'] = self._error
            return report

    def step(self):
        with self.lock:
            snapshot = self.controller.store.snapshot(self.controller.repo_id)
            for task in snapshot.tasks:
                self.validate_task(task.spec)
            return self.controller.step().to_dict()

    def start(self):
        with self.lock:
            if self._stop.is_set():
                raise RuntimeError('convergence driver is closed')
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name='continuous-convergence', daemon=True)
                self._thread.start()
            self._error = None
            self._wake.set()

    def _run(self):
        while not self._stop.is_set():
            self._wake.wait()
            self._wake.clear()
            while not self._stop.is_set():
                try:
                    report = self.step()
                except Exception:
                    with self.lock:
                        self._error = 'CONVERGENCE_STEP_FAILED'
                        self._wake.clear()
                    logging.getLogger(__name__).error('Continuous convergence stopped at a failed step')
                    break
                if report['state'] == 'COMPLETE':
                    break
                self._stop.wait(self._interval)

    def close(self):
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout=4)
            if self._thread.is_alive():
                raise RuntimeError('continuous convergence step is still stopping')


class ControlService:
    convergence: ConvergenceDriver | None = None

    def __init__(self,store: Store,socket_path: Path,authority: Authority, *, convergence: ConvergenceDriver | None = None):
        if authority is not store.authority: raise ValueError('service must use store host authority')
        if not isinstance(socket_path,Path) or not socket_path.is_absolute() or socket_path.parent.resolve()!=store.root.resolve():
            raise ValueError('socket must be inside bound private state root')
        if socket_path.exists() or socket_path.is_symlink(): raise ValueError('existing socket path; refuse replacement')
        self.store,self.socket_path,self.authority=store,socket_path,authority
        if convergence is not None and (
            convergence.controller.store is not store or convergence.controller.authority is not authority
        ):
            raise ValueError('convergence must share the control Store and Authority')
        self.convergence = convergence
        self._thread=None; self._closed=False
        self._server=socketserver.UnixStreamServer(str(socket_path),_Handler)
        self._server.control=self
        socket_path.chmod(0o600)
        self._socket_identity=socket_path.stat().st_ino
    def start(self):
        if self._closed or self._thread is not None: raise RuntimeError('service already started or closed')
        self._thread=threading.Thread(target=self.serve_forever,name='parallel-control-writer',daemon=True)
        self._thread.start()
        if self.convergence is not None:
            self.convergence.start()
        return self
    def serve_forever(self):
        self._server.serve_forever(poll_interval=0.05)
    def close(self):
        if self._closed: return
        self._closed=True
        if self._thread is not None:
            self._server.shutdown(); self._thread.join(timeout=4)
            if self._thread.is_alive(): raise RuntimeError('control server failed to stop')
        self._server.server_close()
        if self.socket_path.exists() and self.socket_path.stat().st_ino==self._socket_identity: self.socket_path.unlink()
        if self.convergence is not None:
            self.convergence.close()
    def _handle(self,message):
        if not isinstance(message,dict) or set(message)!= {'protocol','token','method','params'} or message['protocol']!=PROTOCOL:
            raise ValueError('invalid protocol envelope')
        ctx=self.authority.resolve_channel(message['token'])
        if not self.authority.authentic(ctx): raise ValueError('revoked channel identity')
        method,params=message['method'],message['params']
        if not isinstance(params,dict): raise ValueError('invalid named parameters')
        if method=='dispatch':
            if set(params)!={'request'}: raise ValueError('unknown dispatch fields')
            request = from_wire(ControlRequest, params['request'])
            if self.convergence is not None and ctx.repo_id == self.convergence.controller.repo_id:
                with self.convergence.lock:
                    if request.action == 'register_task':
                        self.convergence.validate_task(request.payload.task)
                    result = self.store.dispatch(request, ctx)
                    if result.status == 'ok' and request.action == 'register_task':
                        self.convergence.start()
            else:
                result = self.store.dispatch(request, ctx)
            return {'result': to_wire(result)}
        if method in ('convergence_status', 'convergence_step'):
            driver = self.convergence
            if (params or driver is None or driver.controller.repo_id != ctx.repo_id
                    or ctx.principal_ref != driver.controller.controller_principal):
                raise ValueError('convergence is not bound to this channel')
            return {'convergence': driver.status() if method == 'convergence_status' else driver.step()}
        if method=='snapshot':
            if set(params)!={'repo_id'} or params['repo_id']!=ctx.repo_id: raise ValueError('cross-repository query')
            return {'view':to_wire(self.store.snapshot(ctx.repo_id))}
        if method=='events':
            if set(params)!={'after_seq','limit'}: raise ValueError('unknown event fields')
            return {'events':to_wire(self.store.events(params['after_seq'],params['limit'],repo_id=ctx.repo_id))}
        if method=='event_payload':
            if set(params)!={'payload_ref'}: raise ValueError('unknown payload fields')
            return {'payload':to_wire(self.store.event_payload(params['payload_ref'],ctx.repo_id))}
        if method=='checkpoint':
            if set(params)!={'checkpoint_id'}: raise ValueError('unknown checkpoint fields')
            return {'checkpoint':to_wire(self.store.checkpoint(params['checkpoint_id'],ctx.repo_id))}
        if method in ('handoff_state','lease'):
            if set(params)!={'repo_id'} or params['repo_id']!=ctx.repo_id: raise ValueError('cross-repository query')
            return {method:to_wire(getattr(self.store,method)(ctx.repo_id))}
        if method=='check_controller_lease':
            if set(params)!={'repo_id','principal_ref','expected_epoch'} or params['repo_id']!=ctx.repo_id:
                raise ValueError('unknown or cross-repository lease fields')
            return {'result':to_wire(self.store.check_controller_lease(ctx.repo_id,params['principal_ref'],params['expected_epoch']))}
        raise ValueError('unknown named query')

class ControlClient:
    def __init__(self,socket_path: Path,binding_token: str):
        if not isinstance(socket_path,Path) or not socket_path.is_absolute() or not isinstance(binding_token,str):
            raise ValueError('host-issued socket binding required')
        self.socket_path,self._token=socket_path,binding_token
    def _call(self,method,params):
        frame=json.dumps({'protocol':PROTOCOL,'token':self._token,'method':method,'params':to_wire(params)},separators=(',',':'),allow_nan=False).encode()+b'\n'
        if len(frame)>MAX_FRAME: raise ValueError('request exceeds frame limit')
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as connection:
            connection.settimeout(5)
            connection.connect(str(self.socket_path)); connection.sendall(frame)
            with connection.makefile('rb') as stream:
                response=stream.readline(MAX_FRAME+1)
        if not response.endswith(b'\n') or len(response)>MAX_FRAME: raise ValueError('invalid service response')
        body=json.loads(response)
        if 'error' in body: raise PermissionError(body['reason'])
        return body
    def dispatch(self,request: ControlRequest) -> ControlResult:
        if not isinstance(request,ControlRequest): raise ValueError('typed control request required')
        return from_wire(ControlResult,self._call('dispatch',{'request':request})['result'])
    def convergence_status(self) -> dict:
        return self._call('convergence_status', {})['convergence']

    def convergence_step(self) -> dict:
        return self._call('convergence_step', {})['convergence']

    def snapshot(self,repo_id: str) -> StateView:
        return from_wire(StateView,self._call('snapshot',{'repo_id':repo_id})['view'])
    def events(self,after_seq: int,limit: int) -> list[Event]:
        return [from_wire(Event,e) for e in self._call('events',{'after_seq':after_seq,'limit':limit})['events']]
    def event_payload(self,payload_ref: str):
        return freeze(self._call('event_payload',{'payload_ref':payload_ref})['payload'])
    def checkpoint(self,checkpoint_id: str) -> Checkpoint:
        return from_wire(Checkpoint,self._call('checkpoint',{'checkpoint_id':checkpoint_id})['checkpoint'])
    def handoff_state(self,repo_id: str) -> HandoffState:
        return from_wire(HandoffState,self._call('handoff_state',{'repo_id':repo_id})['handoff_state'])
    def lease(self,repo_id: str) -> Lease | None:
        body=self._call('lease',{'repo_id':repo_id})['lease']
        return from_wire(Lease,body) if body is not None else None
    def check_controller_lease(self,repo_id: str,principal_ref: str,expected_epoch: int) -> ControlResult:
        return from_wire(ControlResult,self._call('check_controller_lease',{'repo_id':repo_id,'principal_ref':principal_ref,'expected_epoch':expected_epoch})['result'])
