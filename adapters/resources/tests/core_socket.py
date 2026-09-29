"""Real CoreServer fixture: bind failures deliberately remain test errors."""
from pathlib import Path
import socket
import tempfile
from unittest.mock import patch
from assisthub_core.server import CoreServer


def start_core(test):
    tmp = tempfile.TemporaryDirectory(prefix='i3c-', dir='/tmp')
    test.addCleanup(tmp.cleanup)
    root = Path(tmp.name).resolve()
    original_connect = socket.socket.connect

    def local_connect(sock, address):
        if sock.family != socket.AF_UNIX:
            raise AssertionError('outbound network forbidden')
        return original_connect(sock, address)

    for guard in (patch.object(socket.socket, 'connect', local_connect),
                  patch.object(socket, 'create_connection', side_effect=AssertionError('network forbidden')),
                  patch.object(socket, 'getaddrinfo', side_effect=AssertionError('DNS forbidden'))):
        guard.start()
        test.addCleanup(guard.stop)
    server = CoreServer(root/'core.db', root/'blobs', root/'worker.sock', service_scopes={
        'secretary': {'owner': 'hidden-owner', 'profile': 'secretary'},
        'frugal': {'owner': 'hidden-owner', 'profile': 'frugal', 'chat': 'hidden-chat'},
        'other': {'owner': 'other-owner', 'profile': 'secretary', 'chat': 'other-chat'},
    })
    server.start()
    test.addCleanup(server.stop)
    return root, server
