"""Explicit service-UID authenticated AF_UNIX bridge on the existing Hermes event loop.

Offline patcher: python ui26_connections_bridge.py ISOLATED_HERMES_ROOT [--check]
I0 provisions UI26_CONNECTIONS_BRIDGE_CONFIG (a private non-secret JSON file).
No credential loader, TCP listener, adapter construction, external send or restart.
"""
from __future__ import annotations

import argparse
import asyncio
import ctypes
import json
import os
from pathlib import Path
import socket
import stat
import struct
import sys

LIMIT = 4096
TIMEOUT = 35
MARK = '# ui26-connections-native-bridge-v1'
START_ANCHOR = '        await self._start_finish_wiring(connected_count)\n'
START_BLOCK = (MARK + '\n'
               '        from gateway.ui26_connections_bridge import start_from_config\n'
               '        await start_from_config(self)\n')
STOP_ANCHOR = '        """Stop the gateway and disconnect all adapters."""\n'
STOP_BLOCK = (MARK + '\n'
              '        from gateway.ui26_connections_bridge import stop_bridge\n'
              '        await stop_bridge(self)\n')


class BridgeError(Exception):
    def __init__(self, code, status=503):
        self.code, self.status = code, status
        super().__init__(code)


def peer_uid(sock):
    """Kernel identity, on both endpoints. Never trust a JSON UID/header."""
    if sys.platform.startswith('linux'):
        return struct.unpack('3i', sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
    if sys.platform == 'darwin':
        uid, gid = ctypes.c_uint(), ctypes.c_uint()
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.getpeereid(sock.fileno(), ctypes.byref(uid), ctypes.byref(gid)) != 0:
            raise BridgeError('wecom_bridge_peer_unavailable')
        return uid.value
    raise BridgeError('wecom_bridge_peer_platform_unsupported')


def private_path(path, *, is_socket=False, is_file=False):
    path = Path(path)
    if not path.is_absolute() or path.parent.resolve() != path.parent:
        raise BridgeError('wecom_bridge_path_invalid')
    parent = path.parent.stat()
    if not stat.S_ISDIR(parent.st_mode) or parent.st_uid != os.getuid() or parent.st_mode & 0o077:
        raise BridgeError('wecom_bridge_directory_not_private')
    if is_socket or is_file:
        info = path.lstat()
        kind = stat.S_ISSOCK if is_socket else stat.S_ISREG
        if not kind(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise BridgeError('wecom_bridge_endpoint_not_private')
    return path


def access_policy(peer_uids, group_gid):
    """Trusted host configuration only; group access never authenticates a peer."""
    own = os.getuid()
    if peer_uids is None:
        peers = frozenset({own})
    else:
        if (not isinstance(peer_uids, (list, tuple, set, frozenset)) or not peer_uids
                or any(type(uid) is not int or uid <= 0 for uid in peer_uids)):
            raise BridgeError('wecom_bridge_access_invalid')
        peers = frozenset(peer_uids)
    if group_gid is None:
        if peers != {own}:
            raise BridgeError('wecom_bridge_shared_group_required')
    elif (type(group_gid) is not int or group_gid <= 0
          or group_gid not in {*os.getgroups(), os.getegid()}):
        raise BridgeError('wecom_bridge_shared_group_invalid')
    return peers, group_gid


def socket_path(path, *, owner_uids, group_gid, is_socket=False):
    if group_gid is None:
        return private_path(path, is_socket=is_socket)
    path = Path(path)
    if not path.is_absolute() or path.parent.resolve() != path.parent:
        raise BridgeError('wecom_bridge_path_invalid')
    parent = path.parent.stat()
    # Hermes owns namespace mutation. Core gets search only, never rename/write.
    if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid not in owner_uids
            or parent.st_gid != group_gid or stat.S_IMODE(parent.st_mode) != 0o2710):
        raise BridgeError('wecom_bridge_directory_not_private')
    if is_socket:
        info = path.lstat()
        if (not stat.S_ISSOCK(info.st_mode) or info.st_uid not in owner_uids
                or info.st_gid != group_gid or stat.S_IMODE(info.st_mode) != 0o660):
            raise BridgeError('wecom_bridge_endpoint_not_private')
    return path


def validate_bindings(bindings):
    if not isinstance(bindings, dict) or not bindings:
        raise BridgeError('wecom_bridge_bindings_invalid')
    seen = set()
    for selector, binding in bindings.items():
        if (not isinstance(selector, str) or not selector or len(selector) > 128
                or not isinstance(binding, dict) or set(binding) != {'profile', 'bot_id'}
                or any(not isinstance(v, str) or not v or len(v) > 128 or '/' in v for v in binding.values())):
            raise BridgeError('wecom_bridge_binding_invalid')
        target = (binding['profile'], binding['bot_id'])
        if target in seen:
            raise BridgeError('wecom_bridge_binding_duplicate')
        seen.add(target)


class NativeBridge:
    def __init__(self, runner, path, bindings, platform, *, allowed_peer_uids=None, socket_group_gid=None):
        validate_bindings(bindings)
        self.allowed_peer_uids, self.socket_group_gid = access_policy(allowed_peer_uids, socket_group_gid)
        self.runner, self.path, self.bindings, self.platform = runner, Path(path), bindings, platform
        self.server, self.inode = None, None
        self.locks, self.handlers = {}, set()

    def adapter(self, profile, bot_id):
        # The native resolver permits shared-bot satellites. Lifecycle authority
        # must be narrower: require this profile's OWN transport, with no fallback.
        if profile == getattr(self.runner, '_primary_profile_name', None):
            owned = self.runner.adapters.get(self.platform)
        else:
            owned = (getattr(self.runner, '_profile_adapters', {}) or {}).get(profile, {}).get(self.platform)
        resolved = self.runner._authorization_adapter(self.platform, profile)
        if owned is None or resolved is not owned:
            raise BridgeError('wecom_profile_adapter_missing', 503)
        if getattr(owned, '_bot_id', None) != bot_id:
            raise BridgeError('wecom_bot_binding_mismatch', 403)
        return owned

    async def start(self):
        path = socket_path(self.path, owner_uids={os.getuid()}, group_gid=self.socket_group_gid)
        # Refuse any existing endpoint, including stale sockets; never unlink another owner.
        if path.exists() or path.is_symlink():
            raise BridgeError('wecom_bridge_endpoint_exists')
        seen = set()
        for binding in self.bindings.values():
            adapter = self.adapter(**binding)
            if id(adapter) in seen:
                raise BridgeError('wecom_adapter_must_be_scope_owned')
            seen.add(id(adapter))
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.bind(str(path))
            self.inode = path.lstat().st_ino
            os.chmod(path, 0o600 if self.socket_group_gid is None else 0o660)
            socket_path(path, owner_uids={os.getuid()}, group_gid=self.socket_group_gid, is_socket=True)
            sock.setblocking(False)
            self.server = await asyncio.start_unix_server(self.handle, sock=sock, limit=LIMIT + 1)
        except BaseException:
            sock.close()
            if self.inode is not None and path.exists() and path.lstat().st_ino == self.inode:
                path.unlink()
            raise
        return self

    async def close(self):
        if self.server:
            self.server.close()
            await self.server.wait_closed()
        tasks = list(self.handlers)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        if self.inode is not None and self.path.exists() and self.path.lstat().st_ino == self.inode:
            self.path.unlink()

    @staticmethod
    def observation(adapter, profile, bot_id):
        # Native is_connected is _running; a dead WebSocket during backoff must
        # not advertise a healthy connection just because _running is still true.
        ws, listener = getattr(adapter, '_ws', None), getattr(adapter, '_listen_task', None)
        connected = (adapter.is_connected is True and ws is not None and not ws.closed
                     and listener is not None and not listener.done())
        return dict(configured=True, authorized=connected, healthy=connected,
                    target=profile + '/' + bot_id, permissions=['receive'],
                    lifecycle_enabled=connected, activation_scope='hermes_profile_bot',
                    reason=None if connected else 'wecom_bot_disconnected')

    async def dispatch(self, request):
        if (not isinstance(request, dict) or set(request) != {'selector', 'profile', 'bot_id', 'operation'}
                or any(not isinstance(v, str) for v in request.values())):
            raise BridgeError('wecom_bridge_request_invalid', 400)
        binding = self.bindings.get(request['selector'])
        if binding is None or any(request[k] != binding[k] for k in ('profile', 'bot_id')):
            raise BridgeError('wecom_bridge_scope_denied', 403)
        if request['operation'] not in ('observe', 'connect', 'disconnect'):
            raise BridgeError('wecom_bridge_operation_invalid', 400)
        adapter = self.adapter(**binding)
        async with self.locks.setdefault(id(adapter), asyncio.Lock()):
            # Revalidate after waiting: profile reconcile may have replaced it.
            if self.adapter(**binding) is not adapter:
                raise BridgeError('wecom_runtime_changed', 409)
            operation = request['operation']
            if operation == 'connect' and not self.observation(adapter, **binding)['healthy']:
                # A stale native _running flag is not a successful transport.
                # Retire that adapter's tasks/resources before authenticating it again.
                if adapter.is_connected is True or getattr(adapter, '_ws', None) is not None:
                    await adapter.disconnect()
                result = await adapter.connect()
                if result is not True:
                    raise BridgeError('wecom_native_connect_failed', 502)
            elif operation == 'disconnect':
                # Always await native cleanup, even when _running is false.
                await adapter.disconnect()
            if self.adapter(**binding) is not adapter:
                raise BridgeError('wecom_runtime_changed', 409)
            observation = self.observation(adapter, **binding)
            if operation == 'connect' and not observation['healthy']:
                raise BridgeError('wecom_adapter_readback_failed', 502)
            if operation == 'disconnect' and (adapter.is_connected is True
                    or getattr(adapter, '_ws', None) is not None
                    or getattr(adapter, '_listen_task', None) is not None):
                raise BridgeError('wecom_adapter_readback_failed', 502)
            return observation

    async def handle(self, reader, writer):
        task = asyncio.current_task()
        self.handlers.add(task)
        try:
            try:
                authorized = peer_uid(writer.get_extra_info('socket')) in self.allowed_peer_uids
                try:
                    # Authenticate first, then consume one bounded opaque frame.
                    # Closing a Linux stream with the client's request unread can
                    # reset it before the client receives the peer-denied frame.
                    raw = await asyncio.wait_for(reader.readline(), timeout=5)
                except (asyncio.TimeoutError, ValueError):
                    if not authorized:
                        raise BridgeError('wecom_bridge_peer_denied', 403) from None
                    raise
                if not authorized:
                    raise BridgeError('wecom_bridge_peer_denied', 403)
                if not raw.endswith(b'\n') or len(raw) > LIMIT:
                    raise BridgeError('wecom_bridge_request_invalid', 400)
                request = json.loads(raw)
                result = await asyncio.wait_for(self.dispatch(request), timeout=TIMEOUT - 2)
                response = {'observation': result}
            except BridgeError as exc:
                response = {'error': {'code': exc.code, 'status': exc.status}}
            except asyncio.TimeoutError:
                response = {'error': {'code': 'wecom_runtime_timeout', 'status': 503}}
            except (ValueError, UnicodeError):
                response = {'error': {'code': 'wecom_bridge_request_invalid', 'status': 400}}
            except Exception:
                # Native exceptions may contain credentials. Never serialize them.
                response = {'error': {'code': 'wecom_bridge_runtime_failed', 'status': 503}}
            try:
                writer.write(json.dumps(response, separators=(',', ':')).encode() + b'\n')
                await writer.drain()
            except (ConnectionError, OSError):
                pass  # Peer closed before response; no delivery or effect is inferred.
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except (ConnectionError, OSError):
                pass  # Peer has gone; no result is reported as delivered.
            finally:
                self.handlers.discard(task)


class BridgeClient:
    """Synchronous Core-side client; no auto-retry of ambiguous native effects."""
    def __init__(self, path, selector, profile, bot_id, *, timeout=TIMEOUT,
                 trusted_server_uids=None, socket_group_gid=None):
        validate_bindings({selector: dict(profile=profile, bot_id=bot_id)})
        self.path, self.selector, self.profile, self.bot_id = Path(path), selector, profile, bot_id
        self.trusted_server_uids, self.socket_group_gid = access_policy(trusted_server_uids, socket_group_gid)
        self.timeout = timeout
        self.binding_key = (str(self.path.resolve()), profile, bot_id)

    def call(self, operation):
        try:
            path = socket_path(self.path, owner_uids=self.trusted_server_uids,
                               group_gid=self.socket_group_gid, is_socket=True)
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(self.timeout)
                sock.connect(str(path))
                if peer_uid(sock) not in self.trusted_server_uids:
                    raise BridgeError('wecom_bridge_peer_denied', 403)
                sock.sendall(json.dumps(dict(selector=self.selector, profile=self.profile,
                    bot_id=self.bot_id, operation=operation)).encode() + b'\n')
                raw = bytearray()
                while b'\n' not in raw and len(raw) <= LIMIT:
                    part = sock.recv(LIMIT + 1 - len(raw))
                    if not part:
                        break
                    raw.extend(part)
                if not raw.endswith(b'\n') or len(raw) > LIMIT:
                    raise BridgeError('wecom_bridge_response_invalid', 502)
                response = json.loads(raw)
        except BridgeError:
            raise
        except (OSError, ValueError, UnicodeError):
            raise BridgeError('wecom_bridge_unavailable', 503) from None
        if not isinstance(response, dict):
            raise BridgeError('wecom_bridge_response_invalid', 502)
        if set(response) == {'error'}:
            error = response['error']
            if (not isinstance(error, dict) or set(error) != {'code', 'status'}
                    or not isinstance(error['code'], str) or error['code'] not in ERROR_CODES
                    or type(error['status']) is not int
                    or error['status'] not in (400, 403, 409, 502, 503)):
                raise BridgeError('wecom_bridge_response_invalid', 502)
            raise BridgeError(error['code'], error['status'])
        obs = response.get('observation')
        fields = {'configured', 'authorized', 'healthy', 'target', 'permissions',
                  'lifecycle_enabled', 'activation_scope', 'reason'}
        if (set(response) != {'observation'} or not isinstance(obs, dict) or set(obs) != fields
                or obs['target'] != self.profile + '/' + self.bot_id
                or obs['permissions'] != ['receive'] or obs['activation_scope'] != 'hermes_profile_bot'
                or any(type(obs[k]) is not bool for k in ('configured', 'authorized', 'healthy', 'lifecycle_enabled'))
                or obs['reason'] not in (None, 'wecom_bot_disconnected')):
            raise BridgeError('wecom_bridge_response_invalid', 502)
        return obs


ERROR_CODES = frozenset({
    'wecom_bridge_request_invalid', 'wecom_bridge_scope_denied', 'wecom_bridge_operation_invalid',
    'wecom_profile_adapter_missing', 'wecom_bot_binding_mismatch', 'wecom_runtime_changed',
    'wecom_native_connect_failed', 'wecom_adapter_readback_failed', 'wecom_bridge_peer_denied',
    'wecom_bridge_peer_unavailable', 'wecom_bridge_peer_platform_unsupported',
    'wecom_runtime_timeout', 'wecom_bridge_runtime_failed',
})


async def start_from_config(runner):
    config_path = os.environ.get('UI26_CONNECTIONS_BRIDGE_CONFIG')
    if not config_path:
        return  # Explicitly opt-in; no listener without I0 configuration.
    if getattr(runner, '_ui26_connections_bridge', None) is not None:
        raise BridgeError('wecom_bridge_already_started')
    path = private_path(config_path, is_file=True)
    raw = path.read_bytes()
    if len(raw) > LIMIT:
        raise BridgeError('wecom_bridge_config_invalid')
    config = json.loads(raw)
    if (not isinstance(config, dict) or set(config) not in
            ({'socket', 'bindings'}, {'socket', 'bindings', 'access'})):
        raise BridgeError('wecom_bridge_config_invalid')
    access = config.get('access', {})
    if (not isinstance(access, dict) or (access and set(access) !=
            {'allowed_peer_uids', 'socket_group_gid'})):
        raise BridgeError('wecom_bridge_access_invalid')
    from gateway.config import Platform
    bridge = NativeBridge(runner, config['socket'], config['bindings'], Platform.WECOM, **access)
    runner._ui26_connections_bridge = await bridge.start()


async def stop_bridge(runner):
    bridge = getattr(runner, '_ui26_connections_bridge', None)
    if bridge is not None:
        await bridge.close()
        runner._ui26_connections_bridge = None


def patched_source(source, kind):
    import ast
    anchor, block, method = ((START_ANCHOR, START_BLOCK, '_start_impl') if kind == 'startup'
                             else (STOP_ANCHOR, STOP_BLOCK, 'stop'))
    block = '        ' + block
    if MARK in source:
        if source.count(MARK) != 1 or source.count(anchor + block) != 1:
            raise ValueError('wecom_bridge_partial_patch')
        source = source.replace(anchor + block, anchor, 1)
    tree = ast.parse(source)
    methods = [node for node in ast.walk(tree) if isinstance(node, ast.AsyncFunctionDef) and node.name == method]
    if len(methods) != 1 or ast.get_source_segment(source, methods[0]).count(anchor.strip()) != 1 or source.count(anchor) != 1:
        raise ValueError('wecom_bridge_native_anchor_changed')
    result = source.replace(anchor, anchor + block, 1)
    compile(result, '<patched-native-' + kind + '>', 'exec')
    return result


def install(root, check=False):
    """Only an explicitly named isolated source tree. No default runtime path."""
    root = Path(root)
    helper = root / 'gateway/ui26_connections_bridge.py'
    files = [(root / 'gateway/run_startup.py', 'startup'),
             (root / 'gateway/run_shutdown.py', 'shutdown')]
    changes = []
    for path, kind in files:
        if path.is_symlink() or not path.is_file():
            raise ValueError('wecom_bridge_regular_source_required')
        changes.append((path, patched_source(path.read_text(), kind)))
    own = Path(__file__).read_text()
    if helper.exists() and (helper.is_symlink() or helper.read_text() != own):
        raise ValueError('wecom_bridge_helper_conflict')
    compile(own, str(helper), 'exec')
    if not check:
        # All inputs preflighted before any write. I0 applies only to a stopped,
        # isolated candidate, then owns deployment and rollback.
        for path, result in changes:
            path.write_text(result)
        helper.write_text(own)
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('isolated_source_root', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    install(args.isolated_source_root, check=args.check)
    print('wecom bridge patch: validated' if args.check else 'wecom bridge patch: applied to explicit source tree')


if __name__ == '__main__':
    main()
