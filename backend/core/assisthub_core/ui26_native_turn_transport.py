"""Dedicated C1 socket. Host supplies existing services/ports; no Store/key loading."""
import asyncio
import base64
import json
import os
import socket
import time
from pathlib import Path
from deploy.hermes.ui26_connections_bridge import peer_uid, socket_path
from .ui26_profiles import ProfileError

LIMIT = 2 * 1024 * 1024
TIMEOUT = 5


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()


class NativeTurnServer:
    def __init__(self, store, bindings, *, path, gateway_uid, group_gid=None, lineage_verifier=None, socket_recovery=None):
        if type(gateway_uid) is not int or gateway_uid < 0 or not bindings:
            raise ValueError('explicit_gateway_uid_and_bindings_required')
        for scope, (service, port) in bindings.items():
            if scope != (service.principal, service.core_profile) or service.store is not store:
                raise ValueError('existing_scope_service_store_required')
            service._peer(port)
        self.bindings = dict(bindings)
        self._configure_endpoint(path=path, gateway_uid=gateway_uid, group_gid=group_gid)
        self.lineage_verifier = lineage_verifier
        self.socket_recovery = socket_recovery
        if socket_recovery is not None:
            from .ui26_owned_socket_recovery import OwnedSocketRecovery
            if type(socket_recovery) is not OwnedSocketRecovery or socket_recovery.store is not store:
                raise ValueError('owned_socket_store_mismatch')

    def _configure_endpoint(self, *, path, gateway_uid, group_gid):
        if type(gateway_uid) is not int or gateway_uid < 0:
            raise ValueError('explicit_peer_uid_required')
        self.path, self.gateway_uid, self.group_gid = Path(path), gateway_uid, group_gid
        self.server = self.inode = None
        self._handlers = set()
        self._drain_task = None
        self._closing = False

    async def start(self):
        if self.server is not None:
            raise ValueError('native_turn_already_started')
        socket_path(self.path, owner_uids={os.getuid()}, group_gid=self.group_gid)
        # Even stale sockets require explicit host cleanup: never steal a namespace.
        if self.path.exists() or self.path.is_symlink():
            if getattr(self, 'socket_recovery', None) is None:
                raise ValueError('native_turn_endpoint_exists')
            self.socket_recovery.reclaim(self.path)
        self._closing = False
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            listener.bind(str(self.path))  # bind fails on collision; no implicit unlink
            self.inode = self.path.lstat().st_ino
            os.chmod(self.path, 0o660 if self.group_gid is not None else 0o600)
            listener.listen(16)
            if getattr(self, 'socket_recovery', None) is not None:
                self.socket_recovery.record(self.path)
            listener.setblocking(False)
            self.server = await asyncio.start_unix_server(self._receive, sock=listener, limit=LIMIT + 1)
        except BaseException:
            listener.close()
            try:
                if self.inode is not None and self.path.lstat().st_ino == self.inode:
                    self.path.unlink()
            except FileNotFoundError:
                pass
            self.inode = None
            raise
        return self

    async def close(self):
        self._closing = True
        if self.server:
            self.server.close()
        async def drain():
            if self.server:
                await self.server.wait_closed()
            if self._handlers:
                await asyncio.gather(*tuple(self._handlers), return_exceptions=True)
        # A timeout does not cancel an in-flight Store write. The host must retain
        # Store ownership and retry close after NATIVE_DRAIN_PENDING.
        if self._drain_task is None:
            self._drain_task = asyncio.create_task(drain())
        draining = self._drain_task
        try:
            await asyncio.wait_for(asyncio.shield(draining), TIMEOUT * 3)
        except asyncio.TimeoutError:
            raise ProfileError(503, 'NATIVE_DRAIN_PENDING') from None
        self.server = None
        self._drain_task = None
        if self.inode is not None and self.path.exists() and self.path.lstat().st_ino == self.inode:
            self.path.unlink()
        self.inode = None

    def dispatch(self, req):
        if not isinstance(req, dict) or set(req) != {'scope', 'operation', 'args'}:
            raise ProfileError(400, 'INVALID_NATIVE_OPERATION')
        scope = req['scope']
        if not isinstance(scope, list) or len(scope) != 2 or any(not isinstance(x, str) for x in scope):
            raise ProfileError(400, 'INVALID_NATIVE_SCOPE')
        service, port = self.bindings.get(tuple(scope), (None, None))
        if service is None:
            raise ProfileError(403, 'NATIVE_SCOPE_DENIED')
        op, args = req['operation'], req['args']
        if not isinstance(args, dict):
            raise ProfileError(400, 'INVALID_NATIVE_ARGS')
        if op == 'admit' and set(args) == {'envelope','native_sid','hermes_profile','method','path','body'}:
            args = dict(args)
            args['body'] = base64.b64decode(args['body'], validate=True)
            return service.admit_turn(port, **args)
        if op == 'validate' and set(args) == {'operation_id'}:
            return service.validate_operation(port, **args)
        if op == 'outcome' and set(args) == {'operation_id','state','result_ref'}:
            return service.record_outcome(port, **args)
        if op == 'lineage' and set(args) == {'operation_id','parent_sid','new_sid','revision'}:
            d = service.validate_operation(port, args['operation_id'])
            if d['effective_native_sid'] == args['new_sid']:
                return d
            if not callable(self.lineage_verifier):
                raise ProfileError(503, 'LINEAGE_VERIFIER_UNAVAILABLE')
            service.reconcile_lineage(port, d['route_id'], args['parent_sid'], args['new_sid'], args['revision'], self.lineage_verifier)
            return service.validate_operation(port, args['operation_id'])
        raise ProfileError(400, 'INVALID_NATIVE_OPERATION')

    async def _receive(self, reader, writer):
        task = asyncio.current_task()
        self._handlers.add(task)
        try:
            if self._closing:
                writer.close()
                try:
                    await asyncio.wait_for(writer.wait_closed(), TIMEOUT)
                except (ConnectionError, OSError, asyncio.TimeoutError):
                    pass
                return
            await self._handle(reader, writer)
        finally:
            self._handlers.discard(task)

    async def _handle(self, reader, writer):
        try:
            if peer_uid(writer.get_extra_info('socket')) != self.gateway_uid:
                raise ProfileError(403, 'NATIVE_PEER_DENIED')
            raw = await asyncio.wait_for(reader.readline(), TIMEOUT)
            if not raw.endswith(b'\n') or len(raw) > LIMIT:
                raise ProfileError(400, 'NATIVE_FRAME_LIMIT')
            result = await asyncio.to_thread(self.dispatch, json.loads(raw))
            reply = {'result': result}
        except ProfileError as exc:
            reply = {'error': {'status': exc.status, 'code': exc.code}}
        except Exception:
            reply = {'error': {'status': 503, 'code': 'NATIVE_TURN_UNAVAILABLE'}}
        try:
            writer.write(encode(reply) + b'\n')
            await asyncio.wait_for(writer.drain(), TIMEOUT)
        except (ConnectionError, OSError, asyncio.TimeoutError):
            pass  # Client may have exhausted its own absolute deadline.
        finally:
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), TIMEOUT)
            except (ConnectionError, OSError, asyncio.TimeoutError):
                pass


class NativeTurnClient:
    def __init__(self, *, path, core_uid, group_gid=None, timeout=TIMEOUT):
        if type(core_uid) is not int or core_uid < 0 or not 0 < timeout <= 30:
            raise ValueError('explicit_core_uid_required')
        self.path, self.core_uid, self.group_gid, self.timeout = Path(path), core_uid, group_gid, timeout

    def call(self, scope, operation, **args):
        try:
            path = socket_path(self.path, owner_uids={self.core_uid}, group_gid=self.group_gid, is_socket=True)
            raw = encode(dict(scope=list(scope), operation=operation, args=args)) + b'\n'
            if len(raw) > LIMIT:
                raise ValueError('frame_limit')
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                deadline = time.monotonic() + self.timeout
                def remaining():
                    seconds = deadline - time.monotonic()
                    if seconds <= 0:
                        raise TimeoutError('native_call_deadline')
                    sock.settimeout(seconds)
                remaining()
                sock.connect(str(path))
                if peer_uid(sock) != self.core_uid:
                    raise ProfileError(403, 'NATIVE_PEER_DENIED')
                remaining()
                sock.sendall(raw)
                reply = bytearray()
                while not reply.endswith(b'\n') and len(reply) <= LIMIT:
                    remaining()
                    part = sock.recv(min(65536, LIMIT + 1 - len(reply)))
                    if not part:
                        break
                    reply.extend(part)
                remaining()
            if len(reply) > LIMIT or not reply.endswith(b'\n'):
                raise ValueError('invalid_frame')
            response = json.loads(reply)
            if set(response) == {'error'}:
                raise ProfileError(response['error']['status'], response['error']['code'])
            if set(response) != {'result'}:
                raise ValueError('invalid_response')
            return response['result']
        except ProfileError:
            raise
        except Exception:
            raise ProfileError(503, 'NATIVE_TURN_UNKNOWN') from None
