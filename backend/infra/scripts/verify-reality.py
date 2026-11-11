#!/usr/bin/env python3
"""Verify each configured REALITY identity through its owned local client."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid


def listener_inodes(port, proc=Path('/proc/net')):
    """Read listening TCP socket identities, including wildcard/IPv6 collisions."""
    listeners = set()
    for name in ('tcp', 'tcp6'):
        try:
            lines = (proc / name).read_text().splitlines()[1:]
        except FileNotFoundError:
            if name == 'tcp6':
                continue
            raise
        for line in lines:
            fields = line.split()
            if fields[3] == '0A' and int(fields[1].rsplit(':', 1)[1], 16) == port:
                listeners.add(fields[9])
    return listeners


def owns_listener(client, port):
    """Bind readiness to a socket FD held by this exact child process."""
    if client.poll() is not None:
        return False
    listeners = listener_inodes(port)
    sockets = set()
    try:
        for fd in (Path('/proc') / str(client.pid) / 'fd').iterdir():
            try:
                target = fd.readlink().as_posix()
            except FileNotFoundError:
                continue
            if target.startswith('socket:[') and target.endswith(']'):
                sockets.add(target[8:-1])
    except FileNotFoundError:
        # Child exit can race with the preceding poll and fd-directory scan.
        return False
    return bool(listeners) and listeners <= sockets


def wait_ready(client, port, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if client.poll() is not None:
            raise RuntimeError(f'client exited before readiness (exit {client.returncode})')
        if owns_listener(client, port):
            return
        time.sleep(0.05)
    raise RuntimeError('owned client listener readiness timed out')


def stop_client(client):
    if client.poll() is None:
        client.terminate()
    try:
        client.wait(timeout=5)
    except subprocess.TimeoutExpired:
        client.kill()
        client.wait(timeout=5)


def verify_user(user, reality, port):
    if listener_inodes(port):
        raise RuntimeError(f'local listener port {port} is already occupied')
    cfg = {
        'log': {'level': 'error'},
        'inbounds': [{'type': 'socks', 'tag': 'in', 'listen': '127.0.0.1', 'listen_port': port}],
        'outbounds': [{
            'type': 'vless', 'tag': 'out', 'server': '127.0.0.1', 'server_port': 8445,
            'uuid': user['uuid'], 'flow': 'xtls-rprx-vision',
            'tls': {
                'enabled': True, 'server_name': reality['server_name'],
                'utls': {'enabled': True, 'fingerprint': 'chrome'},
                'reality': {'enabled': True, 'public_key': reality['public_key'],
                            'short_id': reality['short_id']},
            },
        }],
    }
    client = subprocess.Popen(['sing-box', 'run', '-c', '/dev/stdin'],
                              stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, text=True)
    try:
        try:
            client.stdin.write(json.dumps(cfg))
        finally:
            client.stdin.close()
        wait_ready(client, port)
        # -q must be the first curl argument to disable curlrc. Explicitly clear
        # noproxy and inherited proxy variables so the SOCKS leg is mandatory.
        env = {k: v for k, v in os.environ.items() if not k.lower().endswith('_proxy')}
        result = subprocess.run(
            ['curl', '-q', '--noproxy', '', '-sS', '-o', '/dev/null', '-w', '%{http_code}',
             '--max-time', '18', '--proxy', f'socks5h://127.0.0.1:{port}',
             'https://www.google.com/'],
            env=env, capture_output=True, text=True, timeout=25)
        if result.returncode != 0:
            raise RuntimeError(f'curl failed (exit {result.returncode})')
        if result.stdout.strip() != '200':
            raise RuntimeError(f'unexpected HTTP status {result.stdout.strip()!r}')
        if not owns_listener(client, port):
            raise RuntimeError('owned client listener lost during probe')
    finally:
        stop_client(client)


def main():
    try:
        with open('/root/.runcaihub-cred.json') as source:
            cred = json.load(source)
        users = cred['users']
        reality = cred['reality']
        if not isinstance(users, list) or not users or len(users) > 65536 - 11080:
            raise ValueError('invalid users list')
        names = set()
        for user in users:
            name = user['name']
            if not isinstance(name, str) or not name or name in names:
                raise ValueError('invalid or duplicate user name')
            names.add(name)
            uuid.UUID(user['uuid'])
        for key in ('server_name', 'public_key', 'short_id'):
            if not isinstance(reality[key], str) or not reality[key]:
                raise ValueError('invalid REALITY settings')
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        print('ERROR: malformed or unreadable REALITY credentials', file=sys.stderr)
        return 1

    failed = False
    for index, user in enumerate(users):
        try:
            verify_user(user, reality, 11080 + index)
            print(f"  {user['name']}  ->  200")
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            failed = True
            print(f"  {user['name']}  ->  ERROR {exc}", file=sys.stderr)
    return int(failed)


if __name__ == '__main__':
    sys.exit(main())
