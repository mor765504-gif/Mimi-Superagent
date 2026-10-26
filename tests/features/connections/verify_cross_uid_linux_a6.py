#!/usr/bin/env python3
"""C0-only attempt6 isolated Linux proof; a5 runtime identity checks unchanged.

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
import re
import socket
import stat
import subprocess
import sys
import time
from types import ModuleType, SimpleNamespace


class IdentityError(RuntimeError):
    """Fail closed on invalid, changing or mismatched runtime metadata."""


def require(condition, message):
    if not condition:
        raise IdentityError(message)


UNIT_FIELDS = ('Id', 'LoadState', 'ActiveState', 'MainPID', 'User', 'Group',
               'SupplementaryGroups')


def unit_metadata(unit):
    # A single explicitly named service, never a pattern or a systemctl verb.
    require(isinstance(unit, str) and re.fullmatch(r'[A-Za-z0-9_:@.\\-]+\.service', unit)
            and not unit.startswith(('-', '.')), 'explicit .service unit name required')
    result = subprocess.run(['systemctl', 'show', '--no-pager', '--all',
        '--property=' + ','.join(UNIT_FIELDS), '--', unit],
        check=True, capture_output=True, text=True, timeout=10)
    values = {}
    for line in result.stdout.splitlines():
        key, sep, value = line.partition('=')
        require(sep and key in UNIT_FIELDS and key not in values,
                'malformed/duplicate systemctl identity property')
        values[key] = value
    require(set(values) == set(UNIT_FIELDS), 'incomplete systemctl identity properties')
    return values


def proc_starttime(pid):
    text = (Path('/proc') / str(pid) / 'stat').read_text()
    prefix, sep, tail = text.rpartition(') ')
    require(sep and prefix.partition(' (')[0] == str(pid), 'invalid /proc stat PID')
    fields = tail.split()
    require(len(fields) >= 20 and fields[19].isdecimal() and int(fields[19]) > 0,
            'invalid /proc starttime')
    return int(fields[19])  # Field 22; comm can itself contain spaces/parentheses.


def proc_identity(pid):
    wanted, values = {'Pid', 'Uid', 'Gid', 'Groups'}, {}
    for line in (Path('/proc') / str(pid) / 'status').read_text().splitlines():
        key, sep, value = line.partition(':')
        if key in wanted:
            require(sep and key not in values, 'duplicate /proc identity field')
            parts = value.split()
            require(all(p.isdecimal() for p in parts), 'invalid /proc identity number')
            values[key] = [int(p) for p in parts]
    require(set(values) == wanted and values['Pid'] == [pid], 'incomplete/mismatched /proc PID')
    return dict(uids=values['Uid'], gids=values['Gid'], groups=values['Groups'])


def service_identity(unit, user, gid, shared_gid):
    before = unit_metadata(unit)
    require(before['Id'] == unit and before['LoadState'] == 'loaded'
            and before['ActiveState'] == 'active', 'selected service is not loaded/active or exact Id')
    require(before['User'] in (user.pw_name, str(user.pw_uid)), 'service User differs from expected User')
    configured_group = before['Group']
    actual_gid = (int(configured_group) if configured_group.isdecimal() else
                  grp.getgrnam(configured_group).gr_gid) if configured_group else user.pw_gid
    require(actual_gid == gid, 'service Group differs from expected Group')
    require(before['MainPID'].isdecimal() and int(before['MainPID']) > 1,
            'selected service has no valid MainPID')
    pid = int(before['MainPID'])
    start = proc_starttime(pid)
    identity = proc_identity(pid)
    after = unit_metadata(unit)
    final_identity = proc_identity(pid)
    end = proc_starttime(pid)
    require(start == end and before == after and identity == final_identity,
            'service process identity changed during snapshot')
    require(identity['uids'] == [user.pw_uid]*4, '/proc Uid differs from expected service User')
    require(identity['gids'] == [gid]*4, '/proc Gid differs from expected service Group')
    groups = identity['groups']
    require(all(type(g) is int and g >= 0 for g in groups) and len(groups) == len(set(groups)),
            'invalid /proc supplementary Groups')
    require(shared_gid in {*groups, gid}, 'shared group missing from actual runtime process')
    return dict(unit=unit, main_pid=pid, starttime_ticks=start, uid=user.pw_uid, gid=gid,
                groups=sorted(groups), metadata=before)


def identity_plan(args):
    require(bool(args.hermes_unit) == bool(args.core_unit), 'select BOTH HERMES_UNIT and CORE_UNIT')
    hermes, core = pwd.getpwnam(args.hermes_user), pwd.getpwnam(args.core_user)
    shared_gid = grp.getgrnam(args.group).gr_gid
    require(hermes.pw_uid > 0 and core.pw_uid > 0 and hermes.pw_uid != core.pw_uid
            and shared_gid > 0, 'distinct existing non-root UIDs and existing shared GID required')
    plan = dict(source='systemd-runtime' if args.hermes_unit else 'account', shared_gid=shared_gid,
                selection={key: getattr(args, key) for key in
                    ('hermes_user', 'core_user', 'group', 'hermes_group', 'core_group',
                     'hermes_unit', 'core_unit')})
    for role, user in [('hermes', hermes), ('core', core)]:
        group = getattr(args, role + '_group')
        gid = (int(group) if group.isdecimal() else grp.getgrnam(group).gr_gid) if group else user.pw_gid
        require(gid > 0, 'expected service Group must be non-root')
        unit = getattr(args, role + '_unit')
        if unit:
            plan[role] = service_identity(unit, user, gid, shared_gid)
        else:
            require(gid == user.pw_gid, 'account mode requires account primary Group')
            groups = sorted(set(os.getgrouplist(user.pw_name, gid)))
            require(shared_gid in groups, 'existing account shared group membership required')
            plan[role] = dict(uid=user.pw_uid, gid=gid, groups=groups)
    return plan


def check_identities(plan):
    current = identity_plan(SimpleNamespace(**plan['selection']))
    require(current == plan, 'selected service/account identity changed since initial verification')
    return current


def child_credentials(identity):
    # Only called with a freshly verified identity_plan; no caller privilege list.
    return dict(user=identity['uid'], group=identity['gid'], extra_groups=identity['groups'])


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


def effect_evidence(records):
    require(len(records) == 2, 'expected initial and final immutable effect snapshots')
    initial, final = records
    require(initial['adapter_effects'] == [], 'adapter called before clients')
    require(final == dict(adapter_effects=['connect', 'disconnect'],
        connect_calls=1, disconnect_calls=1),
        'denied/forged peer reached adapter or legitimate lifecycle did not execute exactly once')
    return final


async def serve(args, bridge):
    # Monotonic effects recorded only at the fixture adapter method boundary.
    # Tuple snapshots cannot be mutated by client payloads or reset per request.
    effects = ()
    class FixtureAdapter:
        _bot_id = 'isolated-bot'
        is_connected = False
        _ws = _listen_task = None
        async def connect(self):
            nonlocal effects
            effects += ('connect',)
            self.is_connected = True
            self._ws = SimpleNamespace(closed=False)
            self._listen_task = SimpleNamespace(done=lambda: False)
            return True
        async def disconnect(self):
            nonlocal effects
            effects += ('disconnect',)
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
    print(json.dumps(dict(ready=True, uid=os.getuid(), gid=os.getgid(), groups=os.getgroups(),
        allowed_peer_uids=sorted(runner._ui26_connections_bridge.allowed_peer_uids),
        adapter_effects=list(effects))), flush=True)
    try:
        # Root coordinator's stdin pipe controls shutdown; no public stop endpoint.
        await asyncio.to_thread(sys.stdin.buffer.read, 1)
    finally:
        await bridge.stop_bridge(runner)
        print(json.dumps(dict(adapter_effects=list(effects),
            connect_calls=effects.count('connect'), disconnect_calls=effects.count('disconnect'))), flush=True)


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
        print(json.dumps(dict(status='PASS', uid=os.getuid(), gid=os.getgid(), peer_uid=actual,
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
        for _ in range(15):
            try:
                client.call('connect')
            except bridge.BridgeError as exc:
                assert (exc.code, exc.status) == ('wecom_bridge_peer_denied', 403), (exc.code, exc.status)
            else:
                raise AssertionError('repeated unauthorized UID was accepted')
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.connect(str(endpoint))
            sock.sendall(json.dumps(dict(uid=args.core_uid, principal='core', operation='connect',
                selector='isolated', profile='isolated', bot_id='isolated-bot')).encode()+b'\n')
            response = json.loads(sock.recv(4096))
            assert response['error']['code'] == 'wecom_bridge_peer_denied'
        print(json.dumps(dict(status='PASS', uid=os.getuid(), gid=os.getgid(), groups=os.getgroups(),
                             rejected='wecom_bridge_peer_denied', denied_calls=16, forged_uid=args.core_uid)))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--stage', required=True, type=Path)
    p.add_argument('--bridge', required=True, type=Path)
    p.add_argument('--hermes-user', required=True)
    p.add_argument('--core-user', required=True)
    p.add_argument('--group', default='assisthub-notify')
    p.add_argument('--hermes-unit')
    p.add_argument('--core-unit')
    p.add_argument('--hermes-group', help='expected primary Group; default account primary GID')
    p.add_argument('--core-group', help='expected primary Group; default account primary GID')
    p.add_argument('--check-identities', action='store_true', help='read-only preflight, no staging/children')
    p.add_argument('--role', choices=['server', 'allowed', 'denied'])
    p.add_argument('--stop-file', type=Path, default=Path.home() / '.control-plane/failover/STOP_REQUESTED')
    args = p.parse_args()
    if not sys.platform.startswith('linux') or not hasattr(socket, 'SO_PEERCRED'):
        raise SystemExit('NOT_RUN: requires actual Linux SO_PEERCRED')
    hermes, core = pwd.getpwnam(args.hermes_user), pwd.getpwnam(args.core_user)
    args.hermes_uid, args.core_uid = hermes.pw_uid, core.pw_uid
    args.group_gid = grp.getgrnam(args.group).gr_gid
    require(hermes.pw_uid > 0 and core.pw_uid > 0 and hermes.pw_uid != core.pw_uid,
            'distinct non-root service UIDs required')
    if args.role:
        # A demoted child uses its actual inherited groups, never NSS initgroups.
        require(not args.hermes_unit and not args.core_unit and not args.check_identities,
                'runtime metadata is read only by the root coordinator')
        user = core if args.role == 'allowed' else hermes
        group = args.core_group if args.role == 'allowed' else args.hermes_group
        gid = int(group) if group else user.pw_gid
        require(os.getresuid() == (user.pw_uid,)*3 and os.getresgid() == (gid,)*3,
                'isolated child did not drop to expected non-root identity')
        require(args.group_gid in {*os.getgroups(), os.getgid()}, 'child missing shared group')
        child(args)
        return 0
    if args.stop_file.exists():
        raise SystemExit('STOP_REQUESTED')
    assert os.getuid() == 0, 'C0 must run coordinator as root solely for existing-UID subprocesses'
    identities = identity_plan(args)
    check_identities(identities)
    if args.check_identities:
        print(json.dumps(identities, sort_keys=True))
        return 0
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
        '--core-user', args.core_user, '--group', args.group,
        '--hermes-group', str(identities['hermes']['gid']),
        '--core-group', str(identities['core']['gid'])]
    processes, runs = [], []
    identity_checks = []
    def identity_check(label):
        if args.stop_file.exists():
            raise RuntimeError('STOP_REQUESTED')
        check_identities(identities)
        identity_checks.append(label)
    server = None
    inputs = {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in (Path(__file__).resolve(), args.bridge, args.stage / 'config/bridge.json')}
    try:
        with (evidence / 'server.log').open('w') as log:
            identity_check('before-server')
            server_cmd = base + ['--role', 'server']
            server = subprocess.Popen(server_cmd, **child_credentials(identities['hermes']), stdin=subprocess.PIPE,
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
            identity_check('after-server-start')
            for role, user, source in [('allowed', core, 'core'), ('denied', hermes, 'hermes')]:
                identity_check('before-' + role)
                cmd = base + ['--role', role]
                result = subprocess.run(cmd, **child_credentials(identities[source]), capture_output=True, text=True,
                    timeout=20, env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})
                (evidence / (role + '.log')).write_text(result.stdout + result.stderr)
                runs.append(dict(command=cmd, uid=user.pw_uid, exit=result.returncode))
                assert result.returncode == 0, role + ' failed; inspect log'
                observed = json.loads(result.stdout)
                require(observed['uid'] == identities[source]['uid']
                        and observed['gid'] == identities[source]['gid']
                        and sorted(observed['groups']) == identities[source]['groups'],
                        'child actual credentials differ from verified identity')
                identity_check('after-' + role)
            server.stdin.write(b'x'); server.stdin.flush(); server.stdin.close()
            server.wait(timeout=10)
            runs.append(dict(command=server_cmd, uid=hermes.pw_uid, exit=server.returncode))
            assert server.returncode == 0
            server_records = [json.loads(line) for line in (evidence / 'server.log').read_text().splitlines()]
            effect_snapshot = effect_evidence(server_records)
            observed = server_records[0]
            require(observed['uid'] == identities['hermes']['uid']
                    and observed['gid'] == identities['hermes']['gid']
                    and sorted(observed['groups']) == identities['hermes']['groups'],
                    'server actual credentials differ from verified identity')
            assert not (args.stage / 'ipc/bridge.sock').exists(), 'shutdown did not unlink own endpoint'
        identity_check('after-server-stop')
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
            identity_source=identities['source'], verified_identities=identities,
            identity_checks=identity_checks,
            adapter_effects=locals().get('effect_snapshot'),
            not_run=['full native lifecycle on selected host', 'I0 full candidate', 'production', 'real external sends']), indent=2)+'\n')
    print(str(evidence / 'receipt.json'))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
