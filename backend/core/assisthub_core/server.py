"""Core socket server: listens on ASSISTHUB_CORE_SOCKET, speaks the frozen
core_protocol.py wire protocol (ping/ingest/record_usage/report_health/tool),
and serializes every write through a single assisthub_core.store.Store.

`serve(db_path, blob_dir, socket_path)` is the blocking entry point used by
`python -m assisthub_core.server` (reads ASSISTHUB_DB_PATH, ASSISTHUB_BLOB_DIR,
ASSISTHUB_CORE_SOCKET). `CoreServer` is the lower-level start/stop object,
useful for driving the server in-process (e.g. from tests) without touching
the `signal` module, which only works in a process's main thread.

stdlib only, Python >= 3.9.
"""
import json
import array
import fcntl
import os
import select
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
import signal
import socket
import socketserver
import sqlite3
import stat
import sys
import threading
import time

from . import contracts
from . import core_protocol
from . import store
from .tools import registry
from .service_host import CoreServiceHost, SERVICE_OPS, ServiceRejected, ServiceUnavailable

__all__ = ["CoreServer", "SocketInUseError", "load_startup_memory_bindings", "serve", "main"]


_REQUIRED_ARGS = {"ingest": "envelope", "record_usage": "usage"}


class SocketInUseError(Exception):
    """Raised when a live server already answers on the target socket path."""


def _preflight_recovery_target(db_path, authority_path):
    """Recognize only explicit recovery records, never repair missing continuity.

    Called after the normal preflight has checked path safety. A restore marker
    may legitimately have no authority yet; an existing authority must still be
    well formed and any identity carried by the marker must match it.
    """
    from .memory_service import host_memory_paths, _read_control, _text
    default_authority, control_path = host_memory_paths(db_path)
    explicit_authority = authority_path is not None
    authority_path = default_authority if authority_path is None else Path(authority_path)
    control = _read_control(control_path)
    base = {'store_id', 'store_epoch', 'state', 'recovery_id'}
    identity = {'authority_id', 'authority_epoch'}
    if (not Path(db_path).is_file() or not control
            or set(control) not in (base, base | identity)
            or control.get('state') not in ('QUARANTINED', 'RECONCILING', 'READY_TO_ACTIVATE')
            or control.get('store_id') != str(Path(db_path).resolve())
            or any(not _text(control.get(k)) for k in ('store_epoch', 'recovery_id'))):
        raise ValueError('memory_continuity_refused')
    authority = _read_control(authority_path) if authority_path.exists() else None
    if explicit_authority and authority is None:
        raise ValueError('memory_continuity_missing')
    if authority_path.exists() and (not authority or set(authority) not in (
            {'store_id', *identity}, {'store_id', 'handoff_epoch', *identity})
            or authority.get('store_id') != str(Path(db_path).resolve())
            or any(not _text(authority.get(k)) for k in identity)
            or ('handoff_epoch' in authority and not _text(authority['handoff_epoch']))):
        raise ValueError('memory_continuity_refused')
    if (identity & set(control) or control['state'] == 'READY_TO_ACTIVATE') and (
            not authority or any(not _text(control.get(k)) or control[k] != authority[k] for k in identity)):
        raise ValueError('memory_continuity_refused')
    return control


class _RecoveryTargetStore(store.Store):
    """Keep restored DB bytes intact at startup: no journal conversion/migration.

    Other domains retain the Store API and single-writer lock. Memory access is
    blocked by the host guard; startup requires the exact supported schema.
    """
    def __init__(self, db_path, blob_dir):
        self.db_path, self.blob_dir = str(db_path), str(blob_dir)
        self._database_fd = -1  # Recovery opens no pinned database descriptor.
        self._lock = threading.Lock()
        self._lock_path = self.db_path + '.lock'
        self._lock_fd = os.open(self._lock_path, os.O_CREAT | os.O_RDWR, 0o644)
        self.conn = None
        try:
            try:
                fcntl.flock(self._lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                raise store.WriterLockError('another writer already holds %s' % self._lock_path) from exc
            self.conn = sqlite3.connect(Path(db_path).resolve().as_uri() + '?mode=rw',
                                       uri=True, timeout=5, check_same_thread=False)
            self.conn.isolation_level = None
            self.conn.row_factory = sqlite3.Row
            self.conn.execute('PRAGMA foreign_keys=ON')
            store._check_schema_version(self.conn, readonly=True)
            version = self.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0]
            if int(version) != contracts.SCHEMA_VERSION:
                raise store.SchemaError('recovery target requires current schema without migration')
        except BaseException:
            if self.conn is not None:
                self.conn.close()
            os.close(self._lock_fd)
            self._lock_fd = -1
            raise


class _QuarantinedMemoryGuard:
    """Host quarantine latch. Only a separately completed successor can lift it.

    No authority is manufactured and no control or Memory data is written, even
    if external control changes while this Core instance remains alive.
    """
    recovery_quarantined = True

    def __init__(self, st, record, authority_path):
        self.store, self.record = st, dict(record)
        from .memory_service import host_memory_paths
        default_authority, self.control_path = host_memory_paths(st.db_path)
        # Path metadata for backup's containment check, never an authority port.
        self.authority = SimpleNamespace(control_path=(default_authority if authority_path is None
                                                     else Path(authority_path)))

    @contextmanager
    def scope_fence(self, **kwargs):
        raise ServiceUnavailable('memory_recovery_quarantined')
        yield  # pragma: no cover - context manager never grants a decision

    snapshot_fence = scope_fence

    def retire(self):
        pass  # latch is already permanently closed for this instance

    def status(self):
        return dict(self.record, domain='memory', authority_state='unavailable',
                    active_provider_calls=None, active_publications=None,
                    counts_applicable=False, blockers=['memory_recovery_quarantined'])


def _log(message):
    sys.stderr.write("assisthub-core: %s\n" % message)
    sys.stderr.flush()


def _prepare_socket_dir(socket_path):
    parent = os.path.dirname(os.path.abspath(str(socket_path))) or "."
    if not os.path.isdir(parent):
        os.makedirs(parent, mode=0o750, exist_ok=True)
        os.chmod(parent, 0o750)


def _reap_stale_socket(socket_path):
    """If a socket file exists and nothing answers a connect, remove it
    (stale, left behind by a crashed process). If something does answer,
    refuse to start -- a live server is already listening there."""
    if not os.path.exists(socket_path):
        return
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        probe.settimeout(0.5)
        probe.connect(socket_path)
        live = True
    except OSError:
        live = False
    finally:
        probe.close()
    if live:
        raise SocketInUseError("a server is already listening on %s" % socket_path)
    os.unlink(socket_path)


class _RequestHandler(socketserver.StreamRequestHandler):
    """One connection may carry many requests; per-request errors (BAD_REQUEST,
    UNKNOWN_OP, INTERNAL) leave the connection usable. An oversize line is the
    only case that closes the connection (after replying BAD_REQUEST)."""

    def handle(self):
        try:
            self._handle_requests()
        finally:
            host = getattr(self.server, 'owner_server', None)
            if host is not None:
                host.services.material_authority.disconnect(self.connection)

    def _handle_requests(self):
        while True:
            try:
                line = self.rfile.readline(core_protocol.MAX_LINE_BYTES + 1)
            except OSError:
                return
            if not line:
                return  # client closed the connection
            if not line.endswith(b"\n"):
                if len(line) > core_protocol.MAX_LINE_BYTES:
                    self._respond(core_protocol.make_response(
                        None, error_code="BAD_REQUEST", message="line exceeds MAX_LINE_BYTES"))
                    _log("error BAD_REQUEST: oversize line")
                return
            self._dispatch(line)
            if getattr(self, '_terminal_stream', False):
                return

    def _dispatch(self, line):
        try:
            req = json.loads(line.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._respond(core_protocol.make_response(
                None, error_code="BAD_REQUEST", message="invalid JSON"))
            _log("error BAD_REQUEST: invalid JSON")
            return

        req_id = req.get("id") if isinstance(req, dict) else None
        if not isinstance(req, dict) or req.get("v") != core_protocol.PROTOCOL_VERSION \
                or not isinstance(req_id, str) or not req_id or not isinstance(req.get("op"), str):
            self._respond(core_protocol.make_response(
                req_id if isinstance(req_id, str) else None,
                error_code="BAD_REQUEST", message="malformed request"))
            _log("error BAD_REQUEST: malformed request")
            return

        op = req["op"]
        args = req.get("args", {})

        if op not in core_protocol.OPS:
            self._respond(core_protocol.make_response(
                req_id, error_code="UNKNOWN_OP", message="unknown op %r" % (op,)))
            _log("error UNKNOWN_OP: %r" % (op,))
            return

        required = _REQUIRED_ARGS.get(op)
        if not isinstance(args, dict) or (required and not isinstance(args.get(required), dict)):
            self._respond(core_protocol.make_response(
                req_id, error_code="BAD_REQUEST", message="op %s needs object arg %r" % (op, required)))
            _log("error BAD_REQUEST: missing args for op=%s" % (op,))
            return

        # Track accepted owner queue handlers through their response; the
        # condition is never held across Store, authority or socket operations.
        owner = self.server.owner_server
        condition = getattr(owner, '_schedule_condition', None)
        if op == 'ui26_schedule_reminders' and self.server.privileged and condition is not None:
            with condition:
                closing = owner._schedule_stopping
                if not closing:
                    owner._schedule_queue_active += 1
            if closing:
                self._respond(core_protocol.make_response(req_id, error_code='SERVICE_UNAVAILABLE', message='schedule_worker_stopping'))
                return
            try:
                self._dispatch_operation(req_id, op, args)
            except BaseException:
                # No response is possible on an escaping hard exception. Make
                # EOF observable before declaring this handler drained.
                try:
                    self.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                raise
            finally:
                with condition:
                    owner._schedule_queue_active -= 1
                    condition.notify_all()
            return
        self._dispatch_operation(req_id, op, args)

    def _dispatch_operation(self, req_id, op, args):
        try:
            if op == 'enterprise_watch':
                self._terminal_stream = True
                if not self.server.privileged:
                    raise ServiceRejected('host_channel_required')
                if (set(args) != {'selector','operation','args'} or args['operation'] != 'subscribe' or
                        type(args['selector']) is not str or not args['selector'] or args['args'] != {}):
                    raise contracts.ContractError('invalid_enterprise_watch_request')
                handler = self.server.owner_server.services.enterprise_hosts.get('enterprise_access')
                service = getattr(handler, '__self__', None)
                if not callable(getattr(service, 'open_watch', None)):
                    raise ServiceUnavailable('enterprise_watch_unconfigured')
                watch = service.open_watch(args['selector'])
                try:
                    self.connection.settimeout(2)
                    snapshot = {'version':'enterprise-watch/1','type':'snapshot',
                                'stream_epoch':watch.epoch,'sequence':0,'context':watch.snapshot}
                    self.connection.sendall(core_protocol.encode(core_protocol.make_response(req_id,result=snapshot)))
                    while not watch.event.is_set():
                        remaining = watch.deadline-time.monotonic()
                        if watch.expired():
                            watch.invalidate('expired')
                            break
                        readable, _, _ = select.select([self.connection], [], [], min(.2,remaining))
                        if readable:
                            # A watch is a dedicated receive-only connection.
                            return
                    terminal = {'version':'enterprise-watch/1','type':'invalidate',
                                'stream_epoch':watch.epoch,'sequence':1,'reason':watch.reason}
                    self.connection.sendall(core_protocol.encode(core_protocol.make_response(req_id,result=terminal)))
                except (OSError, ValueError):
                    pass
                finally:
                    watch.close()
                return
            if op == 'ui26_notification_delivery':
                if not self.server.privileged: raise ServiceRejected('host_channel_required')
                delivery = self.server.owner_server.notification_delivery
                if delivery is None or not callable(delivery.port): raise ServiceUnavailable('notification_delivery_unconfigured')
                if args == {'operation':'status','args':{}}:
                    self._respond(core_protocol.make_response(req_id,result={'ready':True})); return
                if set(args) != {'operation','args'} or args['operation'] != 'acquire' or not isinstance(args['args'],dict):
                    raise contracts.ContractError('invalid_notification_delivery_operation')
                try:
                    with delivery.lease(args['args']) as (fd,result):
                        packet=core_protocol.encode(core_protocol.make_response(req_id,result=result))
                        sent=self.connection.sendmsg([packet],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array('i',[fd]))])
                        if sent != len(packet): return
                        self.connection.recv(1)
                    return
                except PermissionError as exc: raise ServiceRejected(str(exc)) from exc
                except (ValueError,TypeError) as exc: raise contracts.ContractError(str(exc)) from exc
            result = self._call_op(op, args)
        except (ServiceRejected, ServiceUnavailable) as exc:
            code = "SERVICE_REJECTED" if isinstance(exc, ServiceRejected) else "SERVICE_UNAVAILABLE"
            self._respond(core_protocol.make_response(req_id, error_code=code, message=str(exc)))
            return
        except contracts.ContractError as exc:
            # invalid usage record: the client's data is malformed, nothing was written
            self._respond(core_protocol.make_response(req_id, error_code="BAD_REQUEST", message=str(exc)))
            _log("error BAD_REQUEST: op=%s contract" % (op,))
            return
        except Exception as exc:  # noqa: BLE001 - op failure is a client-visible error, not a dead server
            self._respond(core_protocol.make_response(
                req_id, error_code="INTERNAL", message=str(exc)))
            _log("error INTERNAL: op=%s %s" % (op, exc.__class__.__name__))
            return

        self._respond(core_protocol.make_response(req_id, result=result))

    def _call_op(self, op, args):
        st = self.server.store
        if op == "p34":
            service=self.server.owner_server.services.p34
            if service is None:raise ServiceUnavailable("p34_dependencies_unconfigured")
            return service.call(args)
        if op == 'invocation_authority':
            from dataclasses import asdict
            from .tools.authority import AuthorityDenied
            authority = self.server.owner_server.tool_authority
            ref = args.get('binding_ref')
            try:
                if 'capability' in args:
                    identity = authority.require(ref, tuple(args['capability']))
                else:
                    identity = authority.identity(ref)
                result = {'identity': asdict(identity)}
                if 'nonce' in args: result['proof'] = authority.proof(ref, args['nonce'])
                return result
            except AuthorityDenied as exc:
                raise ServiceRejected(str(exc)) from exc
        if op == "tool_discovery":
            host = self.server.owner_server
            names = host.tool_authority.tool_names(args.get("binding_ref"), registry.IMPLEMENTED_TOOLS)
            from .tools.moodle_gateway import TOOL_NAMES
            return [n for n in names if n not in TOOL_NAMES or host.moodle_gateway is not None]
        if op == "ping":
            return {
                "schema_version": contracts.SCHEMA_VERSION,
                "sqlite_version": sqlite3.sqlite_version,
                "contract_version": contracts.CONTRACT_VERSION,
                "memory": self.server.owner_server.memory_guard.status(),
            }
        if op == "ingest":
            return st.ingest(args["envelope"])
        if op == "record_usage":
            return {"inserted": st.record_usage(args["usage"])}
        if op == "report_health":
            observations = args.get("observations")
            if not isinstance(observations, list) or not all(
                isinstance(o, dict) for o in observations
            ):
                raise contracts.ContractError(
                    "report_health needs args.observations as a list of objects")
            return {"updated": st.report_health(observations)}
        if op == 'ui26_schedule_worker':
            if not self.server.privileged: raise ServiceRejected('host_channel_required')
            owner=self.server.owner_server
            worker = getattr(owner, 'schedule_worker', None)
            if worker is None: raise ServiceUnavailable('schedule_worker_unconfigured')
            if args != {'operation':'step','args':{}}: raise contracts.ContractError('invalid_schedule_worker_operation')
            with owner._schedule_condition:
                if owner._schedule_stopping: raise ServiceUnavailable('schedule_worker_stopping')
                owner._schedule_active += 1
            try:
                return worker.step()
            finally:
                with owner._schedule_condition:
                    owner._schedule_active -= 1
                    owner._schedule_condition.notify_all()
        if op in SERVICE_OPS:
            return self.server.owner_server.services.call(op, args, privileged=self.server.privileged,
                connection=getattr(self, "connection", None))
        if op == "subscription_provider_balance":
            if not self.server.privileged:
                raise ServiceRejected("host_only")
            from .subscriptions.host import ObservationService
            from .tasks import TaskInputError
            try:
                return ObservationService(st).record_provider_balance(args, privileged=self.server.privileged)
            except TaskInputError as exc:
                raise contracts.ContractError(str(exc)) from exc
        if op == "subscriptions":
            return self.server.owner_server.subscription_service.call(args.get("operation"), args.get("args", {}))
        if op == "travel":
            service = self.server.owner_server.travel_service
            if service is None:
                raise contracts.ContractError("frugal_identity_unconfigured")
            return service.call(args.get("operation"), args.get("args", {}))
        if op == "tool":
            return self._call_tool(st, args)
        raise AssertionError("unreachable: op %r not in OPS" % (op,))  # pragma: no cover

    def _call_tool(self, st, args):
        name = args.get("name")
        if not isinstance(name, str) or name not in contracts.NAMED_TOOLS:
            raise contracts.ContractError("tool needs args.name in contracts.NAMED_TOOLS")
        tool_args = args.get("args", {})
        if not isinstance(tool_args, dict):
            raise contracts.ContractError("tool needs args.args as an object")

        # Read tools only open readers. State commands write through the Store, the one
        # writer, inside its lock (registry.COMMAND_TOOLS); nothing else gets `command`.
        host = getattr(self.server, 'owner_server', None)
        from .tools.authority import AuthorityDenied
        try:
            identity = host.tool_authority.require_tool(args.get('binding_ref'), name)
        except AuthorityDenied as exc:
            raise ServiceRejected(str(exc)) from exc
        from .tools.moodle_gateway import TOOL_NAMES as MOODLE_TOOLS
        # The gateway's host binding must not change legacy task/context owners.
        gateway_owner = getattr(host, 'moodle_gateway_owner_ref', None) if name in MOODLE_TOOLS else None
        if gateway_owner is not None and gateway_owner != identity.principal:
            raise ServiceRejected('current_moodle_owner_mismatch')
        if name in MOODLE_TOOLS:
            configured = getattr(getattr(host, 'moodle_gateway', None), 'host', None)
            if (not isinstance(configured, dict) or identity.account != configured.get('account_ref') or
                    identity.task_scope != configured.get('scope', identity.task_scope)):
                raise ServiceRejected('current_moodle_account_scope_mismatch')
        from .tools.authority import GuardedWriter
        guarded_command = GuardedWriter(st, host.tool_authority, args.get('binding_ref'))
        ctx = registry.ToolContext(
            authority=host.tool_authority, binding_ref=args.get("binding_ref"),
            reader=lambda: store.open_reader(st.db_path),
            env={k: os.environ[k] for k in contracts.CONFIG_KEYS if k in os.environ},
            command=guarded_command,
            owner_ref=gateway_owner or identity.principal,
            scope=identity.task_scope,
            moodle_gateway=getattr(host, 'moodle_gateway', None),
            memory=(host.services.memory.bound_port(owner_ref=identity.principal, scope=identity.task_scope)
                    if host is not None and hasattr(host, 'services') else None),
        )
        try:
            result = registry.call_tool(name, tool_args, ctx)
            if name in ('get_system_overview', 'get_source_health'):
                memory_status = host.memory_guard.status()
                if memory_status['blockers']:
                    result['coverage_gaps'].extend(memory_status['blockers'])
                    if isinstance(result.get('data'), dict):
                        result['data']['memory'] = memory_status
                    if result['status'] in ('ok', 'empty'):
                        result['status'] = 'unknown'
            contracts.validate_tool_response(result)
        except Exception as exc:  # noqa: BLE001 - a broken tool must read as unavailable
            result = contracts.make_tool_response(
                name, "unavailable", ctx.now().isoformat(),
                error="tool_error: %s" % exc.__class__.__name__,
            )
        return result

    def _respond(self, resp):
        try:
            self.wfile.write(core_protocol.encode(resp))
            self.wfile.flush()
        except OSError:
            pass  # client already gone; nothing more to do


class _UnixStreamServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    allow_reuse_address = False
    request_queue_size = 128

    def __init__(self, socket_path, st, *, privileged=False):
        self.privileged = privileged
        self.store = st
        super().__init__(socket_path, _RequestHandler)

    def server_bind(self):
        super().server_bind()
        os.chmod(self.server_address, 0o600 if self.privileged else 0o660)  # owner + service group (e.g. hermes, drain)


class CoreServer:
    """Owns exactly one Store and the Unix socket server built on top of it.

    A second CoreServer against the same db_path fails fast with
    store.WriterLockError (nothing about the socket is touched in that case).
    """

    def __init__(self, db_path, blob_dir, socket_path, *, service_scopes=None, release_factory=None, host_socket_path=None, p34_key=None,
                 tool_owner_ref="legacy", tool_scope="shared", moodle_gateway_factory=None, moodle_gateway_owner_ref=None,
                 memory_bindings=None, mail_bindings=None, student_pack=None, student_turn_verifier=None, material_turn_verifier=None, memory_authority_path=None, extraction_registry_socket=None, notification_delivery_port=None):
        from .memory_service import validate_memory_bindings
        from .interpretation import validate_mail_bindings
        from .admin_cases import validate_student_config
        student_pack = validate_student_config(student_pack)
        if material_turn_verifier is not None and not host_socket_path:
            raise ValueError('material_authority_need_host_socket')
        if student_pack is not None and (not host_socket_path or not os.fspath(host_socket_path).strip()):
            raise ValueError('student_pack_need_host_socket')
        memory_bindings = validate_memory_bindings(memory_bindings)
        mail_bindings = validate_mail_bindings(mail_bindings)
        if memory_bindings and (not host_socket_path or not os.fspath(host_socket_path).strip()):
            raise ValueError('memory_host_socket_required')
        if mail_bindings and (not host_socket_path or not os.fspath(host_socket_path).strip()):
            raise ValueError('mail_bindings_need_host_socket')
        self.socket_path = str(socket_path)
        if any(not isinstance(v, str) or not v.strip() for v in (tool_owner_ref, tool_scope)):
            raise ValueError('tool_context_binding_required')
        self.tool_owner_ref, self.tool_scope = tool_owner_ref, tool_scope
        if moodle_gateway_owner_ref is not None and (not isinstance(moodle_gateway_owner_ref,str) or not moodle_gateway_owner_ref.strip()):
            raise ValueError('moodle_gateway_owner_binding_required')
        self.moodle_gateway_owner_ref = moodle_gateway_owner_ref
        self.moodle_gateway = None
        if host_socket_path is not None and os.path.realpath(host_socket_path) == os.path.realpath(socket_path):
            raise ValueError("host_socket_must_be_separate")
        from .memory_service import preflight_host_memory, bind_host_memory
        recovery_record = None
        try:
            provision_memory = preflight_host_memory(db_path, blob_dir,
                adopt=os.environ.get('ASSISTHUB_MEMORY_ADOPT_CURRENT') == '1', authority_path=memory_authority_path)
        except ValueError as exc:
            if str(exc) not in ('memory_continuity_missing', 'memory_continuity_refused'):
                raise
            recovery_record = _preflight_recovery_target(db_path, memory_authority_path)
            provision_memory = False
        from .tools.authority import HostAuthority
        self.tool_authority = HostAuthority()
        self.store = (_RecoveryTargetStore(db_path, blob_dir) if recovery_record is not None
                      else store.Store(db_path, blob_dir))
        self._host_sock_server = None
        self._host_thread = None
        self._sock_server = None
        try:
            from .notification_delivery import NotificationFence, NotificationDelivery
            self.notification_fence = getattr(self.store, 'notification_fence', None)
            if self.notification_fence is None:
                # RecoveryStore deliberately bypasses ordinary Store startup.
                self.notification_fence = NotificationFence(os.path.realpath(db_path)+'.notification-fence')
                with self.notification_fence.hold():
                    pass
                self.store.notification_fence = self.notification_fence
            self.notification_delivery=NotificationDelivery(self.store,self.notification_fence,notification_delivery_port)
            if recovery_record is not None:
                from .memory_service import _LIVE_GUARDS
                self.memory_guard = _QuarantinedMemoryGuard(self.store, recovery_record, memory_authority_path)
                self.store._memory_recovery_guard = self.memory_guard
                _LIVE_GUARDS[str(Path(db_path).resolve())] = self.memory_guard
            else:
                self.memory_guard = bind_host_memory(self.store, provision=provision_memory, authority_path=memory_authority_path)
            if moodle_gateway_factory is not None:
                self.moodle_gateway = moodle_gateway_factory(self.store, owner_ref=moodle_gateway_owner_ref or tool_owner_ref, scope=tool_scope)
            gateway_host = getattr(self.moodle_gateway, 'host', None)
            moodle_identity = ({key:gateway_host[key] for key in ('site_ref','account_ref')}
                if isinstance(gateway_host, dict) and all(isinstance(gateway_host.get(key),str) and gateway_host[key].strip()
                    for key in ('site_ref','account_ref')) else None)
            self.services = CoreServiceHost(self.store, service_scopes, release_factory, p34_key=p34_key,
                memory_bindings=memory_bindings, mail_bindings=mail_bindings, student_pack=student_pack,
                student_turn_verifier=student_turn_verifier, moodle_identity=moodle_identity,
                material_turn_verifier=material_turn_verifier, memory_guard=self.memory_guard)
            if host_socket_path is not None:
                def notification_store_identity(request):
                    if request != {}:
                        raise ServiceRejected('invalid_notification_store_identity')
                    identity = getattr(self.store, 'database_identity', None)
                    path = getattr(self.store, 'database_path', None)
                    fence = self.notification_fence._identity
                    if identity is None or path is None or fence is None:
                        raise ServiceRejected('notification_store_identity_unavailable')
                    return {'path':path, 'db_dev':identity[0], 'db_ino':identity[1],
                            'fence_dev':fence[0], 'fence_ino':fence[1]}
                self.services.bind_ui26('ui26_notification_store_identity', notification_store_identity)
                def notification_lookup(request):
                    if (not isinstance(request,dict) or set(request)!={'outbox_id'} or
                            not isinstance(request['outbox_id'],str) or not request['outbox_id']):
                        raise ServiceRejected('invalid_notification_lookup')
                    with self.store._lock:
                        row=self.store.conn.execute('SELECT 1 FROM ui26_notifications WHERE outbox_id=?',
                            (request['outbox_id'],)).fetchone()
                    return {'protected':row is not None}
                self.services.bind_ui26('ui26_notification_lookup',notification_lookup)
            if extraction_registry_socket is not None:
                if material_turn_verifier is None:
                    raise ValueError('extraction_registry_material_authority_required')
                from .material_authority import BrokerRegistryProxy
                self.services.material_authority.register_extraction_capability(BrokerRegistryProxy(extraction_registry_socket))
            _prepare_socket_dir(self.socket_path)
            _reap_stale_socket(self.socket_path)
            self._sock_server = _UnixStreamServer(self.socket_path, self.store)
            if host_socket_path is not None:
                host_socket_path = str(host_socket_path)
                _prepare_socket_dir(host_socket_path)
                _reap_stale_socket(host_socket_path)
                self._host_sock_server = _UnixStreamServer(host_socket_path, self.store, privileged=True)
                self._host_sock_server.owner_server = self
        except BaseException:
            if self._sock_server is not None:
                self._sock_server.server_close()
                os.unlink(self.socket_path)
            self.store.close()
            raise
        from .subscriptions.worker import ReminderService
        self.subscription_service = ReminderService(self.store)
        from .travel.service import TravelService
        self.travel_service = TravelService(self.store, os.environ.get("FRUGAL_OWNER_ID"), os.environ.get("FRUGAL_CHAT_ID"))
        self._sock_server.owner_server = self
        self._thread = None
        _log("start: listening on %s" % self.socket_path)

    def install_native_enterprise_bindings(self):
        """Construct the live material-source port on this Core's effect fence."""
        from deploy.mimi_cli.enterprise_native_context import NativeEnterpriseIdentityBindings
        if self._thread is not None or self.services.native_enterprise_bindings is not None:
            raise ValueError('native_enterprise_host_unavailable')
        bindings=NativeEnterpriseIdentityBindings(self.services.material_authority,
            fence=self.notification_fence,store=self.store)
        self.services.install_native_enterprise_bindings(bindings)
        return bindings

    def configure_native_notification(self, bindings, service, identity_for):
        from .notification_delivery import NativeNotificationPort
        if (self._thread is not None or self.notification_delivery.port is not None or
                self.services.native_enterprise_bindings is not bindings):
            raise ValueError('native_notification_host_unavailable')
        self.notification_delivery.port=NativeNotificationPort(self.store,self.notification_fence,bindings,service,identity_for)

    def configure_asr_completion(self, *, broker_socket, mm_root, mm_control_root):
        """Trusted pre-start composition; wire callers cannot supply store roots."""
        from .asr_completion import ASRCompletion
        if self._thread is not None or self.services.asr_completion is not None or self.services.native_enterprise_bindings is None:
            raise ValueError('asr_completion_host_unavailable')
        self.services.asr_completion=ASRCompletion(self.store,self.services.native_enterprise_bindings,
            broker_socket=broker_socket,mm_root=mm_root,mm_control_root=mm_control_root)
        return self.services.asr_completion

    def configure_schedule_notifications(self, service, *, identity_for, notification_identity_for, can_read, channel_for):
        """Bind a protected schedule producer to this host before serving requests."""
        from .schedule_notification import ScheduleSources, ScheduleProducer, ScheduleHost
        if (self._thread is not None or self.services.native_enterprise_bindings is None or
                self.notification_delivery.port is not None or getattr(self,'schedule_notifications',None) is not None or
                service.store is not self.store or not all(callable(x) for x in
                (identity_for,notification_identity_for,can_read,channel_for))):
            raise ValueError('trusted_schedule_host_required')
        old_sources=service.sources
        try:
            service.sources=ScheduleSources(self.store,old_sources,can_read)
            host=ScheduleHost(ScheduleProducer(self.store,service),self.services.native_enterprise_bindings,
                              identity_for,channel_for,self.notification_delivery)
            self.configure_native_notification(self.services.native_enterprise_bindings,service,notification_identity_for)
            self.schedule_notifications=host
            return host
        except BaseException:
            service.sources=old_sources
            raise

    def configure_schedule_worker(self, quiet_for, *, clock=None):
        from .schedule_worker import ScheduleWorker
        from .schedule_admission import ScheduleAdmission
        if self._thread is not None or getattr(self, 'schedule_worker', None) is not None or getattr(self, 'schedule_notifications', None) is None:
            raise ValueError('trusted_schedule_worker_unavailable')
        self.schedule_admission = ScheduleAdmission(self.store, self.schedule_notifications, clock=clock)
        self.schedule_worker = ScheduleWorker(self.store, self.schedule_notifications, self.schedule_admission, quiet_for, clock=clock)
        self._schedule_condition = threading.Condition()
        self._schedule_active = 0
        self._schedule_queue_active = 0
        self._schedule_stopping = False
        self.schedule_notifications.producer.service.schedule_admission = self.schedule_admission
        return self.schedule_worker

    def configure_native_schedule_runtime(self, service, *, identity_for, notification_identity_for,
                                          can_read, channel_for, quiet_for, clock=None):
        """Pre-start composition from trusted host ports; never socket identity."""
        old_sources = service.sources
        host = self.configure_schedule_notifications(service, identity_for=identity_for,
            notification_identity_for=notification_identity_for, can_read=can_read, channel_for=channel_for)
        try:
            worker = self.configure_schedule_worker(quiet_for, clock=clock)
            return host, self.schedule_admission, worker
        except BaseException:
            self.notification_delivery.port = None
            self.schedule_notifications = None
            self.schedule_admission = None
            self.schedule_worker = None
            service.sources = old_sources
            raise

    def enable_schedule_tick(self, interval=1.0):
        """Enable the ordinary startup tick only after trusted host composition."""
        if (self._thread is not None or self._host_sock_server is None or
                getattr(self,'schedule_worker',None) is None or
                getattr(self,'_schedule_stop',None) is not None or
                isinstance(interval,bool) or not isinstance(interval,(int,float)) or not 0.05 <= interval <= 60):
            raise ValueError('trusted_schedule_tick_unavailable')
        self._schedule_stop=threading.Event()
        self._schedule_wakeup=threading.Event()
        self._schedule_interval=float(interval)

    def _schedule_loop(self):
        from .core_protocol import CoreClient
        client=CoreClient(self._host_sock_server.server_address,timeout=2)
        while not self._schedule_stop.is_set():
            try:
                client.call('ui26_schedule_worker',{'operation':'step','args':{}})
            except Exception as exc:
                _log('schedule tick failed: %s' % type(exc).__name__)
            self._schedule_wakeup.wait(self._schedule_interval)
            self._schedule_wakeup.clear()

    def start(self):
        if self._thread is not None: raise ValueError('core_already_started')
        if self._host_sock_server is not None:
            self._host_thread = threading.Thread(target=self._host_sock_server.serve_forever, daemon=True)
            self._host_thread.start()
        self._thread = threading.Thread(target=self._sock_server.serve_forever, daemon=True)
        self._thread.start()
        if getattr(self,'_schedule_stop',None) is not None:
            self._schedule_thread=threading.Thread(target=self._schedule_loop,daemon=True,name='core-schedule-tick')
            self._schedule_thread.start()

    def stop(self):
        if getattr(self,'_schedule_condition',None) is not None:
            with self._schedule_condition:
                self._schedule_stopping=True
        if getattr(self,'_schedule_stop',None) is not None:
            self._schedule_stop.set(); self._schedule_wakeup.set()
            thread=getattr(self,'_schedule_thread',None)
            if thread is not None and thread.ident is not None:
                thread.join(timeout=5)
                if thread.is_alive(): raise RuntimeError('schedule_tick_did_not_stop')
        if getattr(self,'_schedule_condition',None) is not None:
            with self._schedule_condition:
                if not self._schedule_condition.wait_for(lambda:self._schedule_active==0 and self._schedule_queue_active==0,timeout=5):
                    raise RuntimeError('schedule_requests_did_not_stop')
        # Retire before draining sockets: queued/old references cannot publish.
        self.memory_guard.retire()
        self.services.material_authority.close()
        host_started = (self._host_sock_server is not None and self._host_thread is not None
                        and self._host_thread.ident is not None)
        public_started = self._thread is not None and self._thread.ident is not None
        parallel = host_started and public_started
        start_error = None
        host_stopped = False
        if parallel:
            host_errors = []
            def stop_host():
                try:
                    self._host_sock_server.shutdown()
                except BaseException as exc:
                    host_errors.append(exc)
            helper = None
            try:
                helper = threading.Thread(target=stop_host)
                helper.start()
            except Exception as exc:
                start_error = exc
                parallel = False
                if helper is not None and helper.ident is not None:
                    try:
                        helper.join()
                    except BaseException as cleanup_error:
                        raise start_error from cleanup_error
                    host_stopped = not host_errors
            else:
                public_error = None
                try:
                    self._sock_server.shutdown()
                except BaseException as exc:
                    public_error = exc
                finally:
                    helper.join()
                if public_error is not None:
                    if host_errors:
                        raise public_error from host_errors[0]
                    raise public_error
                if host_errors:
                    raise host_errors[0]
        try:
            if self._host_sock_server is not None:
                if host_started and not parallel and not host_stopped:
                    self._host_sock_server.shutdown()
                self._host_sock_server.server_close()
                try:
                    os.unlink(self._host_sock_server.server_address)
                except FileNotFoundError:
                    pass
                if self._host_thread is not None and self._host_thread.ident is not None:
                    self._host_thread.join(timeout=5)
            if public_started and not parallel:
                self._sock_server.shutdown()
            self._sock_server.server_close()
            self.store.close()
            try:
                os.unlink(self.socket_path)
            except FileNotFoundError:
                pass
            if self._thread is not None and self._thread.ident is not None:
                self._thread.join(timeout=5)
        except BaseException as cleanup_error:
            if start_error is not None:
                raise start_error from cleanup_error
            raise
        _log("stop: closed %s" % self.socket_path)

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.stop()


def serve(db_path, blob_dir, socket_path, *, host_socket_path=None, memory_bindings=None, mail_bindings=None, memory_authority_path=None, material_turn_verifier=None, trusted_host_setup=None):
    """Blocking: run a CoreServer until SIGTERM/SIGINT, then shut down
    cleanly (socket unlinked, Store closed, writer lock released). Only
    installs signal handlers, so it must run on a process's main thread."""
    stop_event = threading.Event()

    def _handle_signal(signum, frame):
        stop_event.set()

    old_handlers = {}
    server = None
    try:
        # CoreServer binds its sockets in __init__, before start(). Install both
        # handlers before construction can publish either socket.
        for sig in (signal.SIGTERM, signal.SIGINT):
            old_handlers[sig] = signal.signal(sig, _handle_signal)
        material = {} if material_turn_verifier is None else {'material_turn_verifier':material_turn_verifier}
        server = CoreServer(db_path, blob_dir, socket_path, host_socket_path=host_socket_path,
                            memory_bindings=memory_bindings, mail_bindings=mail_bindings, memory_authority_path=memory_authority_path, **material)
        if trusted_host_setup is not None:
            if not callable(trusted_host_setup): raise ValueError('trusted_host_setup_required')
            trusted_host_setup(server)
        server.start()
        while not stop_event.is_set():
            stop_event.wait(0.2)
    finally:
        try:
            if server is not None:
                public_started = server._thread is not None and server._thread.ident is not None
                host_started = (server._host_sock_server is None or
                    (server._host_thread is not None and server._host_thread.ident is not None))
                if public_started and host_started:
                    server.stop()
                else:
                    # shutdown() waits forever for a serve_forever() that never
                    # started. Close those listeners directly; drain only the
                    # threads which actually started before an error.
                    server.memory_guard.retire()
                    server.services.material_authority.close()
                    for listener, thread in ((server._host_sock_server, server._host_thread),
                                             (server._sock_server, server._thread)):
                        if listener is None:
                            continue
                        if thread is not None and thread.ident is not None:
                            listener.shutdown()
                        listener.server_close()
                        try:
                            os.unlink(listener.server_address)
                        except FileNotFoundError:
                            pass
                        if thread is not None and thread.ident is not None:
                            thread.join(timeout=5)
                    server.store.close()
        finally:
            for sig, handler in old_handlers.items():
                signal.signal(sig, handler)


def load_startup_memory_bindings(path):
    """Read trusted host grants before any Store or socket startup side effects.

    Check the leaf, allowing system ancestor aliases such as macOS /tmp.
    Ownership/mode checks do not isolate hostile processes with the same UID.
    """
    from .memory_service import validate_memory_bindings

    path = os.fspath(path)
    if not path or not os.path.isabs(path):
        raise ValueError('memory_config_invalid_path')

    def validate_file(info):
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_mode & 0o022):
            raise ValueError('memory_config_unsafe_file')

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('memory_config_duplicate_key')
            result[key] = value
        return result

    before = os.lstat(path)
    validate_file(before)
    # NOFOLLOW rejects a swapped leaf symlink; NONBLOCK avoids hanging if the
    # leaf becomes a FIFO between lstat and open. Verify the actual descriptor.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        opened = os.fstat(fd)
        validate_file(opened)
        if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
            raise ValueError('memory_config_file_changed')
        with os.fdopen(fd, 'r', encoding='utf-8', closefd=False) as source:
            try:
                config = json.load(source, object_pairs_hook=unique_object)
            except RecursionError as exc:
                raise ValueError('memory_config_invalid_json') from exc
    finally:
        os.close(fd)
    if not isinstance(config, dict) or set(config) != {'memory_bindings'}:
        raise ValueError('memory_config_invalid_envelope')
    bindings = validate_memory_bindings(config['memory_bindings'])
    if not bindings:
        raise ValueError('memory_config_missing_bindings')
    return bindings


def main(*, trusted_host_setup=None):
    try:
        db_path = os.environ["ASSISTHUB_DB_PATH"]
        blob_dir = os.environ["ASSISTHUB_BLOB_DIR"]
        socket_path = os.environ["ASSISTHUB_CORE_SOCKET"]
    except KeyError as exc:
        _log("error: missing required env var %s" % exc)
        sys.exit(2)

    try:
        from .interpretation import load_mail_bindings
        mail_config = os.environ.get('ASSISTHUB_MAIL_BINDINGS_FILE')
        if mail_config is not None and (not mail_config or not os.path.isabs(mail_config)):
            raise ValueError('mail_config_invalid_path')
        mail_bindings = load_mail_bindings(mail_config)
        bindings = None
        if 'ASSISTHUB_CORE_MEMORY_CONFIG' in os.environ:
            bindings = load_startup_memory_bindings(os.environ['ASSISTHUB_CORE_MEMORY_CONFIG'])
        serve(db_path, blob_dir, socket_path,
              host_socket_path=os.environ.get("ASSISTHUB_CORE_HOST_SOCKET"),
              memory_bindings=bindings, mail_bindings=mail_bindings, trusted_host_setup=trusted_host_setup,
              memory_authority_path=os.environ.get("ASSISTHUB_MEMORY_AUTHORITY_PATH"))
    except (store.WriterLockError, SocketInUseError) as exc:
        _log("error: %s" % exc)
        sys.exit(1)
    except (OSError, ValueError) as exc:
        _log("error: invalid startup configuration (%s)" % type(exc).__name__)
        sys.exit(2)


if __name__ == "__main__":
    main()
