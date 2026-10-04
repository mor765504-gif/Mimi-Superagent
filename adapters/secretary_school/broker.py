"""Dedicated AF_UNIX transport: no arbitrary Core ops, scopes, paths or approval API."""
import asyncio
import json
import os
from pathlib import Path
import socket
import socketserver
import struct
import threading

from assisthub_core.core_protocol import MAX_LINE_BYTES
from .runtime import refused


def peer_uid(connection):
    if hasattr(socket,'SO_PEERCRED'):
        return struct.unpack('3i',connection.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1]
    if hasattr(connection,'getpeereid'):
        return connection.getpeereid()[0]
    if __import__('sys').platform=='darwin':
        import ctypes
        libc=ctypes.CDLL(None,use_errno=True)
        function=libc.getpeereid
        function.argtypes=(ctypes.c_int,ctypes.POINTER(ctypes.c_uint),ctypes.POINTER(ctypes.c_uint))
        function.restype=ctypes.c_int
        uid,gid=ctypes.c_uint(),ctypes.c_uint()
        if function(connection.fileno(),ctypes.byref(uid),ctypes.byref(gid))!=0:
            raise OSError(ctypes.get_errno(),'peer_identity_unavailable')
        return uid.value
    raise PermissionError('peer_identity_unavailable')


class BrokerClient:
    def __init__(self, path, *, timeout=300):
        self.path=str(path)
        self.timeout=timeout

    async def call(self, name, args, credential):
        return await asyncio.to_thread(self.call_sync,name,args,credential)

    def call_sync(self, name, args, credential):
        request=json.dumps(dict(tool=name,arguments=args,credential=credential),ensure_ascii=False).encode()+b'\n'
        if len(request)>MAX_LINE_BYTES: raise ValueError('school_request_too_large')
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as connection:
            connection.settimeout(self.timeout)
            connection.connect(self.path); connection.sendall(request)
            with connection.makefile('rb') as incoming:
                raw=incoming.readline(MAX_LINE_BYTES+1)
            if len(raw)>MAX_LINE_BYTES or not raw.endswith(b'\n'):
                raise ValueError('invalid_school_response')
            result=json.loads(raw)
            if not isinstance(result,dict) or result.get('status') not in ('ok','partial','unknown','failed','empty','unavailable'):
                raise ValueError('invalid_school_response')
            from .mcp_server import MOODLE_TOOLS
            if result.get('status') in ('empty', 'unavailable'):
                if name not in MOODLE_TOOLS: raise ValueError('invalid_school_response')
                from assisthub_core.contracts import validate_tool_response
                validate_tool_response(result)
                if result['tool'] != name: raise ValueError('invalid_school_response')
            return result


class _Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads=False
    block_on_close=True


class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(300)
        try:
            if peer_uid(self.connection)!=self.server.school_uid:raise PermissionError('school_peer_required')
            raw=self.rfile.readline(MAX_LINE_BYTES+1)
            if len(raw)>MAX_LINE_BYTES or not raw.endswith(b'\n'): raise ValueError('invalid_request')
            request=json.loads(raw)
            if not isinstance(request,dict) or set(request)!={'tool','arguments','credential'}: raise ValueError('invalid_request')
            result=asyncio.run(self.server.broker.call(request['tool'],request['arguments'],request['credential']))
        except Exception:
            result=refused()
        self.wfile.write(json.dumps(result,ensure_ascii=False).encode()+b'\n')


class BrokerServer:
    def __init__(self, path, broker, *, school_uid):
        self.path=Path(path)
        # Never reap a live or stale socket silently; owned RuntimeDirectory clears
        # on stop, or an operator investigates crash leftovers before restarting.
        if self.path.exists() or self.path.is_symlink(): raise FileExistsError('broker_socket_exists')
        self.server=_Server(str(self.path),_Handler)
        self.server.broker=broker; self.server.school_uid=school_uid
        os.chmod(self.path,0o600)
        self.thread=None

    def start(self):
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True);self.thread.start()

    def stop(self):
        self.server.broker.cancel()
        if self.thread:
            self.server.shutdown(); self.thread.join()
        self.server.server_close();self.path.unlink(missing_ok=True)
