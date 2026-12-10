"""Host-private, revocable TextEdit read grant. No window discovery or desktop fallback.

Local test interface (operator only; no HTTP configuration endpoint): set the private
product setup key ``desktop_window_grant_file`` to an absolute owner-only JSON file.
Schema: version=1, grant_id, principal, profile, session_id, pid, window_id,
title, process_started_at, issued_at/ expires_at (Unix seconds, at most 900 apart),
revoked=false, driver_cmd (absolute installed executable), driver_socket (absolute
existing owner-only Unix socket or null), driver_embedded (bool; requires socket).
Get exact identity with ``read_window_identity(PID, WINDOW_ID)`` in the host Python;
it reads only that window and process. Copy title/process_started_at into the file.
Root can read back ``app.services['desktop_window_grant'].readback(identity, sid)``.
This returns typed availability and that grant only, never a list of private windows.
Delete the file or set revoked=true to revoke; replacement requires reselection.
Tests may inject ``window_reader``/``clock``; these ports are never read from JSON.
"""
import ctypes as C
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import plistlib
import stat
import sys
import time

from .native_gui_runtime import EnvironmentIdentity, probe_cua_driver_status


class GrantUnavailable(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def read_window_identity(pid, window_id):
    """CGWindow includingWindow, never all/on-screen windows; no capture or AX writes."""
    if sys.platform != 'darwin':
        raise GrantUnavailable('WINDOW_HOST_UNSUPPORTED')
    if type(pid) is not int or type(window_id) is not int or min(pid, window_id) <= 0:
        raise GrantUnavailable('WINDOW_IDENTITY_INVALID')
    cg = C.CDLL('/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics')
    cf = C.CDLL('/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation')
    proc = C.CDLL('/usr/lib/libproc.dylib')
    cg.CGWindowListCopyWindowInfo.argtypes = [C.c_uint32, C.c_uint32]
    cg.CGWindowListCopyWindowInfo.restype = C.c_void_p
    cf.CFPropertyListCreateData.argtypes = [C.c_void_p, C.c_void_p, C.c_long, C.c_ulong, C.c_void_p]
    cf.CFPropertyListCreateData.restype = C.c_void_p
    cf.CFDataGetLength.argtypes = [C.c_void_p]
    cf.CFDataGetLength.restype = C.c_long
    cf.CFDataGetBytePtr.argtypes = [C.c_void_p]
    cf.CFDataGetBytePtr.restype = C.POINTER(C.c_ubyte)
    cf.CFRelease.argtypes = [C.c_void_p]
    rows = cg.CGWindowListCopyWindowInfo(1 << 3, window_id)
    if not rows:
        raise GrantUnavailable('WINDOW_IDENTITY_UNAVAILABLE')
    data = None
    try:
        data = cf.CFPropertyListCreateData(None, rows, 100, 0, None)
        if not data:
            raise GrantUnavailable('WINDOW_IDENTITY_UNAVAILABLE')
        windows = plistlib.loads(C.string_at(cf.CFDataGetBytePtr(data), cf.CFDataGetLength(data)))
    finally:
        if data: cf.CFRelease(data)
        cf.CFRelease(rows)
    if len(windows) != 1:
        raise GrantUnavailable('WINDOW_IDENTITY_UNAVAILABLE')
    w = windows[0]
    bounds = w.get('kCGWindowBounds', {})
    if (w.get('kCGWindowOwnerPID') != pid or w.get('kCGWindowNumber') != window_id or
            w.get('kCGWindowLayer') != 0 or w.get('kCGWindowIsOnscreen') is not True or
            bounds.get('Width', 0) <= 0 or bounds.get('Height', 0) <= 0 or
            w.get('kCGWindowOwnerName') != 'TextEdit' or not w.get('kCGWindowName')):
        raise GrantUnavailable('WINDOW_NOT_READY')
    path = C.create_string_buffer(4096)
    proc.proc_pidpath.argtypes = [C.c_int, C.c_void_p, C.c_uint32]
    if proc.proc_pidpath(pid, path, len(path)) <= 0 or path.value.decode() != '/System/Applications/TextEdit.app/Contents/MacOS/TextEdit':
        raise GrantUnavailable('WINDOW_PROCESS_MISMATCH')
    # Darwin proc_bsdinfo: preserve microsecond process birth to fence PID reuse.
    class BsdInfo(C.Structure):
        _fields_ = [('ids', C.c_uint32 * 12), ('comm', C.c_char * 16),
                    ('name', C.c_char * 32), ('details', C.c_uint32 * 6),
                    ('start_sec', C.c_uint64), ('start_usec', C.c_uint64)]
    info = BsdInfo()
    proc.proc_pidinfo.argtypes = [C.c_int, C.c_int, C.c_uint64, C.c_void_p, C.c_int]
    if proc.proc_pidinfo(pid, 3, 0, C.byref(info), C.sizeof(info)) != C.sizeof(info) or info.start_sec == 0:
        raise GrantUnavailable('WINDOW_PROCESS_UNAVAILABLE')
    if info.ids[3] != pid or info.ids[5] != os.getuid():
        raise GrantUnavailable('WINDOW_PROCESS_OWNER_MISMATCH')
    return dict(pid=pid, window_id=window_id, title=w['kCGWindowName'],
                process_started_at=f'{info.start_sec}.{info.start_usec:06d}', app='TextEdit')


class DesktopWindowGrant:
    def __init__(self, path, *, scope, workspace, window_reader=read_window_identity, clock=time.time, readiness=None):
        self.path = Path(path) if isinstance(path, (str, Path)) else None
        self.scope, self.workspace = tuple(scope), str(workspace)
        self.window_reader, self.clock = window_reader, clock
        self.readiness = readiness or (lambda env: probe_cua_driver_status(env.driver_cmd))

    def _load(self, identity, sid):
        if self.path is None or not self.path.is_absolute():
            raise GrantUnavailable('WINDOW_GRANT_NOT_CONFIGURED')
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, 'rb') as stream:
                meta = os.fstat(stream.fileno())
                if not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077 or meta.st_size > 16384:
                    raise GrantUnavailable('WINDOW_GRANT_FILE_UNSAFE')
                raw = stream.read(16385)
            g = json.loads(raw)
        except (OSError, ValueError) as exc:
            if isinstance(exc, GrantUnavailable): raise
            raise GrantUnavailable('WINDOW_GRANT_UNAVAILABLE') from exc
        fields = {'version', 'grant_id', 'principal', 'profile', 'session_id', 'pid', 'window_id',
                  'title', 'process_started_at', 'issued_at', 'expires_at', 'revoked',
                  'driver_cmd', 'driver_socket', 'driver_embedded'}
        if not isinstance(g, dict) or set(g) != fields or type(g['version']) is not int or g['version'] != 1:
            raise GrantUnavailable('WINDOW_GRANT_INVALID')
        if g['revoked'] is not False:
            raise GrantUnavailable('WINDOW_GRANT_REVOKED')
        if (identity.get('authenticated') is not True or
                (identity.get('principal'), identity.get('profile')) != self.scope or
                (g['principal'], g['profile']) != self.scope or g['session_id'] != sid):
            raise GrantUnavailable('WINDOW_GRANT_SCOPE_DENIED')
        for name in ('grant_id', 'principal', 'profile', 'session_id', 'title', 'process_started_at', 'driver_cmd'):
            if not isinstance(g[name], str) or not g[name].strip():
                raise GrantUnavailable('WINDOW_GRANT_INVALID')
        if any(type(g[k]) is not int or g[k] <= 0 for k in ('pid', 'window_id')):
            raise GrantUnavailable('WINDOW_GRANT_INVALID')
        issued, expires, now = g['issued_at'], g['expires_at'], self.clock()
        if (any(type(v) not in (int, float) or not math.isfinite(v) for v in (issued, expires)) or
                not issued <= now < expires or not 0 < expires - issued <= 900):
            raise GrantUnavailable('WINDOW_GRANT_EXPIRED')
        if not Path(g['driver_cmd']).is_absolute() or type(g['driver_embedded']) is not bool:
            raise GrantUnavailable('WINDOW_DRIVER_INVALID')
        sock = g['driver_socket']
        if g['driver_embedded'] and sock is None:
            raise GrantUnavailable('WINDOW_DRIVER_SOCKET_REQUIRED')
        if sock is not None:
            if not isinstance(sock, str) or not Path(sock).is_absolute():
                raise GrantUnavailable('WINDOW_DRIVER_INVALID')
            try: meta = os.lstat(sock)
            except OSError as exc: raise GrantUnavailable('WINDOW_DRIVER_SOCKET_UNAVAILABLE') from exc
            if not stat.S_ISSOCK(meta.st_mode) or meta.st_uid != os.getuid() or meta.st_mode & 0o077:
                raise GrantUnavailable('WINDOW_DRIVER_SOCKET_UNSAFE')
        observed = self.window_reader(g['pid'], g['window_id'])
        if any(observed.get(k) != g[k] for k in ('pid', 'window_id', 'title', 'process_started_at')) or observed.get('app') != 'TextEdit':
            raise GrantUnavailable('WINDOW_IDENTITY_CHANGED')
        return g, hashlib.sha256(raw).hexdigest()

    def target(self, identity, sid):
        g, digest = self._load(identity, sid)
        env = EnvironmentIdentity(environment_id='env:host:window:' + digest, node_id='node:local',
            session_id=sid, lease_id=g['grant_id'] + ':' + digest, kind='host', provider='macos-host',
            os='darwin', arch=platform.machine(), capabilities=('gui',), lifecycle_state='ready',
            workspace_root=self.workspace, handoff_dir=self.workspace,
            driver_cmd=g['driver_cmd'], driver_socket=g['driver_socket'], driver_embedded=g['driver_embedded'])
        if self.readiness(env).get('ready') is not True:
            raise GrantUnavailable('WINDOW_DRIVER_UNAVAILABLE')
        # Driver readiness may block; re-read revocation, expiry and exact identity
        # before publishing a usable target. A replacement is never auto-adopted.
        _, current_digest = self._load(identity, sid)
        if current_digest != digest:
            raise GrantUnavailable('WINDOW_GRANT_CHANGED')
        return env, {'window_grant': g}

    def resolve(self, sid):
        # Host-selected configuration binds scope; web admission separately verifies owner/session.
        try:
            return self.target(dict(authenticated=True, principal=self.scope[0], profile=self.scope[1]), sid)[0]
        except Exception:
            return None

    def readback(self, identity, sid):
        try:
            env, policy = self.target(identity, sid)
            return dict(available=True, code='WINDOW_GRANT_READY', environment=env.to_dict(), grant=policy['window_grant'])
        except Exception as exc:
            return dict(available=False, code=getattr(exc, 'code', 'WINDOW_IDENTITY_UNAVAILABLE'))


class WindowReadRuntime:
    """Per-turn proxy: fresh reads of the host target; redundant selectors must match."""
    def __init__(self, guarded, environment, session_id, grant):
        self.guarded, self.environment, self.session_id, self.grant = guarded, environment, session_id, grant

    def execute(self, action, args=None, **kwargs):
        params = dict(args or {})
        if params.pop('action', action) != action:
            return dict(ok=False, status='failed', action=action, code='WINDOW_GRANT_ACTION_DENIED')
        if action not in ('capture', 'observe') or set(params) - {'mode', 'max_elements', 'app', 'pid', 'window_id'}:
            return dict(ok=False, status='failed', action=action, code='WINDOW_GRANT_ACTION_DENIED')
        target = dict(app='TextEdit', pid=self.grant['pid'], window_id=self.grant['window_id'])
        for key, expected in target.items():
            if key in params:
                supplied = params.pop(key)
                if type(supplied) is not type(expected) or supplied != expected:
                    return dict(ok=False, status='failed', action=action, code='WINDOW_GRANT_SCOPE_DENIED')
        if (kwargs.get('environment', self.environment) != self.environment or
                kwargs.get('session_id', self.session_id) != self.session_id):
            return dict(ok=False, status='failed', action=action, code='WINDOW_GRANT_SCOPE_DENIED')
        kwargs.update(environment=self.environment, session_id=self.session_id)
        params.update(target, expected_window_title=self.grant['title'])
        if action == 'observe': params['refresh'] = True
        with self.guarded.lock:
            result = self.guarded.execute(action, params, **kwargs)
            try:
                self.guarded.guard()
            except Exception:
                return dict(ok=False, status='failed', action=action, code='WINDOW_GRANT_CHANGED')
            return result
