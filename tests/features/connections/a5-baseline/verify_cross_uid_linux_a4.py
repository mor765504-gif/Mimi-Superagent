#!/usr/bin/env python3
"""C0-only isolated Linux protocol proof using EXISTING service identities.

No SSH, service/account/group change, provider IO or production install. Stage
paths with I0-native-bridge-a4.md first. Requires root only to drop child processes
into two existing non-root service identities; parent never runs a bridge.
Native adapter here is a fixture: this proves IPC/config/SO_PEERCRED, not lifecycle.
"""
import argparse
import asyncio
import grp
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import pwd
import socket
import stat
import subprocess
import sys
import time
from types import ModuleType, SimpleNamespace


def load_bridge(path):
    spec = importlib.util.spec_from_file_location('u07_bridge_under_test', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def policy(path, owner, mode, gid=None):
    info = path.lstat()
    assert not stat.S_ISLNK(info.st_mode), str(path)
    assert info.st_uid == owner and stat.S_IMODE(info.st_mode) == mode, str(path)
    assert gid is None or info.st_gid == gid, str(path)


async def serve(args, bridge):
    class FixtureAdapter:
        _bot_id = 'isolated-bot'
        is_connected = False
        _ws = _listen_task = None
        async def connect(self):
            self.is_connected = True
            self._ws = SimpleNamespace(closed=False)
            self._listen_task = SimpleNamespace(done=lambda: False)
            return True
        async def disconnect(self):
            self.is_connected = False
            self._ws = self._listen_task = None
    adapter = FixtureAdapter()
    runner = SimpleNamespace(_primary_profile_name='isolated', adapters={'wecom': adapter},
        _authorization_adapter=lambda *unused: adapter)
    config_module = ModuleType('gateway.config')
    config_module.Platform = SimpleNamespace(WECOM='wecom')
    sys.modules['gateway.config'] = config_module
    os.environ['UI26_CONNECTIONS_BRIDGE_CONFIG'] = str(args.stage / 'config/bridge.json')
    await bridge.start_from_config(runner)
    print(json.dumps(dict(ready=True, uid=os.getuid(), groups=os.getgroups(),
        allowed_peer_uids=sorted(runner._ui26_connections_bridge.allowed_peer_uids))), flush=True)
    try:
        # Root coordinator's stdin pipe controls shutdown; no public stop endpoint.
        await asyncio.to_thread(sys.stdin.buffer.read, 1)
    finally:
        await bridge.stop_bridge(runner)


def child(args):
    bridge = load_bridge(args.bridge)
    endpoint = args.stage / 'ipc/bridge.sock'
    if args.role == 'server':
        asyncio.run(serve(args, bridge))
        return
    client = bridge.BridgeClient(endpoint, 'isolated', 'isolated', 'isolated-bot',
        trusted_server_uids=[args.hermes_uid], socket_group_gid=args.group_gid)
    if args.role == 'allowed':
        # Independent raw observation of the actual connected Linux peer.
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.connect(str(endpoint))
            actual = bridge.peer_uid(sock)
            assert actual == args.hermes_uid
            sock.sendall(b'{"selector":"isolated","profile":"isolated","bot_id":"isolated-bot","operation":"observe"}\n')
            response = json.loads(sock.recv(4096))
            assert response['observation']['healthy'] is False
        assert client.call('connect')['healthy'] is True
        assert client.call('disconnect')['healthy'] is False
        print(json.dumps(dict(status='PASS', uid=os.getuid(), peer_uid=actual,
                             kernel='SO_PEERCRED', groups=os.getgroups())))
    else:
        # Hermes' own UID can reach its socket and shares the group, yet it is
        # deliberately absent from allowed_peer_uids=[CoreUID]. No third account.
        try:
            client.call('connect')
        except bridge.BridgeError as exc:
            assert exc.code == 'wecom_bridge_peer_denied', exc.code
        else:
            raise AssertionError('same-group unauthorized UID was accepted')
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.connect(str(endpoint))
            sock.sendall(json.dumps(dict(uid=args.core_uid, principal='core', operation='connect',
                selector='isolated', profile='isolated', bot_id='isolated-bot')).encode()+b'\n')
            response = json.loads(sock.recv(4096))
            assert response['error']['code'] == 'wecom_bridge_peer_denied'
        print(json.dumps(dict(status='PASS', uid=os.getuid(), groups=os.getgroups(),
                             rejected='wecom_bridge_peer_denied', forged_uid=args.core_uid)))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--stage', required=True, type=Path)
    p.add_argument('--bridge', required=True, type=Path)
    p.add_argument('--hermes-user', required=True)
    p.add_argument('--core-user', required=True)
    p.add_argument('--group', default='assisthub-notify')
    p.add_argument('--role', choices=['server', 'allowed', 'denied'])
    p.add_argument('--stop-file', type=Path, default=Path.home() / '.control-plane/failover/STOP_REQUESTED')
    args = p.parse_args()
    if not sys.platform.startswith('linux') or not hasattr(socket, 'SO_PEERCRED'):
        raise SystemExit('NOT_RUN: requires actual Linux SO_PEERCRED')
    hermes, core = pwd.getpwnam(args.hermes_user), pwd.getpwnam(args.core_user)
    args.hermes_uid, args.core_uid = hermes.pw_uid, core.pw_uid
    args.group_gid = grp.getgrnam(args.group).gr_gid
    assert hermes.pw_uid > 0 and core.pw_uid > 0 and hermes.pw_uid != core.pw_uid
    assert args.group_gid > 0
    for user in (hermes, core):
        assert args.group_gid in os.getgrouplist(user.pw_name, user.pw_gid), 'existing group membership required'
    if args.role:
        child(args)
        return 0
    if args.stop_file.exists():
        raise SystemExit('STOP_REQUESTED')
    assert os.getuid() == 0, 'C0 must run coordinator as root solely for existing-UID subprocesses'
    assert args.stage.is_absolute() and args.stage.resolve() == args.stage
    assert args.bridge.is_absolute() and args.bridge.resolve() == args.bridge
    policy(args.stage, 0, 0o711)
    policy(args.stage / 'config', hermes.pw_uid, 0o700)
    policy(args.stage / 'config/bridge.json', hermes.pw_uid, 0o600)
    policy(args.stage / 'ipc', hermes.pw_uid, 0o2710, args.group_gid)
    assert not (args.stage / 'ipc/bridge.sock').exists()
    evidence = args.stage / 'evidence'
    evidence.mkdir(mode=0o700)  # A new evidence path; refuse overwriting any old run.
    expected = dict(socket=str(args.stage / 'ipc/bridge.sock'),
        bindings={'isolated': dict(profile='isolated', bot_id='isolated-bot')},
        access=dict(allowed_peer_uids=[core.pw_uid], socket_group_gid=args.group_gid))
    assert json.loads((args.stage / 'config/bridge.json').read_text()) == expected
    base = [sys.executable, str(Path(__file__).resolve()), '--stage', str(args.stage),
        '--bridge', str(args.bridge), '--hermes-user', args.hermes_user,
        '--core-user', args.core_user, '--group', args.group]
    def demote(user):
        def apply():
            os.initgroups(user.pw_name, user.pw_gid)
            os.setgid(user.pw_gid)
            os.setuid(user.pw_uid)
        return apply
    processes, runs = [], []
    server = None
    inputs = {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in (Path(__file__).resolve(), args.bridge, args.stage / 'config/bridge.json')}
    try:
        with (evidence / 'server.log').open('w') as log:
            server_cmd = base + ['--role', 'server']
            server = subprocess.Popen(server_cmd, preexec_fn=demote(hermes), stdin=subprocess.PIPE,
                stdout=log, stderr=subprocess.STDOUT, env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
            processes.append(server)
            for _ in range(200):
                if args.stop_file.exists(): raise RuntimeError('STOP_REQUESTED')
                if (args.stage / 'ipc/bridge.sock').exists(): break
                assert server.poll() is None, 'server startup failed; inspect server.log'
                time.sleep(0.05)
            else:
                raise AssertionError('server startup timed out')
            policy(args.stage / 'ipc/bridge.sock', hermes.pw_uid, 0o660, args.group_gid)
            for role, user in [('allowed', core), ('denied', hermes)]:
                if args.stop_file.exists(): raise RuntimeError('STOP_REQUESTED')
                cmd = base + ['--role', role]
                result = subprocess.run(cmd, preexec_fn=demote(user), capture_output=True, text=True,
                    timeout=20, env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
                (evidence / (role + '.log')).write_text(result.stdout + result.stderr)
                runs.append(dict(command=cmd, uid=user.pw_uid, exit=result.returncode))
                assert result.returncode == 0, role + ' failed; inspect log'
            server.stdin.write(b'x'); server.stdin.flush(); server.stdin.close()
            server.wait(timeout=10)
            runs.append(dict(command=server_cmd, uid=hermes.pw_uid, exit=server.returncode))
            assert server.returncode == 0
            assert not (args.stage / 'ipc/bridge.sock').exists(), 'shutdown did not unlink own endpoint'
        assert inputs == {p: hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in inputs}
        status = 'PASS'
    except BaseException:
        status = 'FAIL'
        raise
    finally:
        for proc in processes:
            if proc.poll() is None:
                proc.terminate()
                try: proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill(); proc.wait(timeout=5)
        (evidence / 'receipt.json').write_text(json.dumps(dict(status=locals().get('status', 'FAIL'),
            evidence_level='actual Linux cross-UID protocol/config; fixture native adapter; no provider effects',
            kernel='SO_PEERCRED', hermes_uid=hermes.pw_uid, core_uid=core.pw_uid,
            shared_gid=args.group_gid, input_sha256=inputs, runs=runs,
            not_run=['full native lifecycle on selected host', 'I0 full candidate', 'production', 'real external sends']), indent=2)+'\n')
    print(str(evidence / 'receipt.json'))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
