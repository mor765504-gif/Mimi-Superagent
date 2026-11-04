#!/usr/bin/env python3
"""Private runner read-only SSH transport; no production values in diagnostics."""
import ipaddress
import json
import os
from pathlib import Path
import re
import runpy
import selectors
import signal
import subprocess
import sys
import tempfile
import time

SOURCE = Path('.github/workflows/vps-run.yml')
REMOTE = Path(__file__).with_name('mimi-ui-inspect-remote.py')
CHILD_ENV = {'PATH': os.defpath, 'LANG': 'C', 'LC_ALL': 'C'}
MAX_REPLY = 65536

class DiagnosticFailure(Exception):
    pass


def stopped():
    return any(p.exists() for p in (Path.home() / '.control-plane/failover/STOP_REQUESTED',
                                    Path('../control/STOP_REQUESTED')))


def bounded_run(argv, payload=b'', timeout=80):
    """Bound both stdout bytes and total wall time, drain no raw stderr."""
    process = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, env=CHILD_ENV)
    output = bytearray()
    deadline = time.monotonic() + timeout
    selector = selectors.DefaultSelector()
    try:
        for stream in (process.stdin, process.stdout):
            os.set_blocking(stream.fileno(), False)
        selector.register(process.stdout, selectors.EVENT_READ)
        if payload:
            selector.register(process.stdin, selectors.EVENT_WRITE)
        else:
            process.stdin.close()
        offset = 0
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(argv, timeout)
            if stopped():
                raise DiagnosticFailure('STOP_REQUESTED')
            for item, event in selector.select(min(remaining, 0.5)):
                if event == selectors.EVENT_WRITE:
                    try:
                        offset += os.write(item.fd, payload[offset:offset+4096])
                    except BrokenPipeError:
                        offset = len(payload)
                    if offset == len(payload):
                        selector.unregister(item.fileobj)
                        process.stdin.close()
                else:
                    data = os.read(item.fd, 4096)
                    if not data:
                        selector.unregister(item.fileobj)
                    else:
                        output.extend(data)
                        if len(output) > MAX_REPLY:
                            raise DiagnosticFailure('REPLY_TOO_LARGE')
        return subprocess.CompletedProcess(argv, process.wait(timeout=max(0.01, deadline-time.monotonic())), bytes(output))
    finally:
        selector.close()
        if process.poll() is None:
            process.kill()
        process.wait()
        for stream in (process.stdin, process.stdout):
            stream.close()


def configured_target(source):
    """Read the literal SSH config in the reviewed workflow, without YAML/shell eval."""
    hosts = re.findall(r'\\n[ \t]*HostName[ \t]+([^\\\s]+)\\n', source)
    users = re.findall(r'\\n[ \t]*User[ \t]+([^\\\s]+)\\n', source)
    if len(hosts) != 1 or len(users) != 1:
        raise DiagnosticFailure('CONFIG_INVALID')
    host, user = hosts[0], users[0]
    try:
        ipaddress.ip_address(host)
    except ValueError:
        labels = host.split('.')
        if (len(host) > 253 or not labels or
                any(not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', x)
                    for x in labels)):
            raise DiagnosticFailure('CONFIG_INVALID') from None
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]{0,31}', user):
        raise DiagnosticFailure('CONFIG_INVALID')
    return host, user


def write_credential(path, value):
    # Exclusive creation and restrictive mode apply before any bytes are written.
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'w', encoding='utf-8') as stream:
        os.chmod(path, 0o600)
        stream.write(value.rstrip('\n') + '\n')


def ssh_command(host, user, key, pins):
    return [
        'ssh', '-F', '/dev/null', '-T', '-i', str(key), '-l', user,
        '-o', 'StrictHostKeyChecking=yes', '-o', 'BatchMode=yes',
        '-o', 'ConnectTimeout=7', '-o', 'ConnectionAttempts=1',
        '-o', 'IdentitiesOnly=yes', '-o', 'IdentityAgent=none',
        '-o', 'PasswordAuthentication=no', '-o', 'KbdInteractiveAuthentication=no',
        '-o', 'PreferredAuthentications=publickey',
        '-o', 'GlobalKnownHostsFile=/dev/null', '-o', f'UserKnownHostsFile={pins}',
        '-o', 'UpdateHostKeys=no', '-o', 'VerifyHostKeyDNS=no',
        '-o', 'ForwardAgent=no', '-o', 'ClearAllForwardings=yes',
        '-o', 'ControlMaster=no', '-o', 'ControlPath=none',
        '-o', 'PermitLocalCommand=no',
        host, 'python3 -B -',
    ]


def decode_report(raw):
    if type(raw) is not bytes or len(raw) > MAX_REPLY:
        raise DiagnosticFailure('REPLY_INVALID')
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('DUPLICATE')
            result[key] = value
        return result
    try:
        value = json.loads(raw.decode('utf-8'), object_pairs_hook=unique,
                           parse_constant=lambda _: (_ for _ in ()).throw(ValueError('INVALID')))
        runpy.run_path(str(REMOTE))['validate'](value)
        return value
    except Exception:
        raise DiagnosticFailure('REPLY_INVALID') from None


def diagnostic(env, runner=bounded_run, source=SOURCE):
    result = dict(ok=False, code='INTERNAL_ERROR', ssh_connected=False,
                  cleanup_ok=True, inspection=None)
    paths, attempt = [], None
    stage = 'PREFLIGHT_FAILED'
    # Remove secret-bearing variables even on early failure and from real parent
    # environment when invoked by main. Children receive only CHILD_ENV.
    key_value, pin_value = env.pop('KEY', ''), env.pop('HOST_KEY', '')
    try:
        if stopped():
            raise DiagnosticFailure('STOP_REQUESTED')
        if not key_value.strip() or not pin_value.strip():
            raise DiagnosticFailure('SECRETS_MISSING')
        host, user = configured_target(source.read_text(encoding='utf-8'))
        payload = REMOTE.read_bytes()
        if len(payload) > MAX_REPLY:
            raise DiagnosticFailure('SCRIPT_INVALID')
        stage = 'TEMP_SETUP_FAILED'
        attempt = Path(tempfile.mkdtemp(prefix='mimi-ui-inspect-', dir=env['RUNNER_TEMP']))
        os.chmod(attempt, 0o700)
        key, pins = attempt / 'identity', attempt / 'known_hosts'
        paths = [key, pins]
        write_credential(key, key_value)
        write_credential(pins, pin_value)
        key_value = pin_value = ''
        stage = 'HOST_PIN_INVALID'
        pin = runner(['ssh-keygen', '-l', '-f', str(pins), '-E', 'sha256'], timeout=5)
        if pin.returncode:
            raise DiagnosticFailure('HOST_PIN_INVALID')
        stage = 'SSH_FAILED'
        remote = runner(ssh_command(host, user, key, pins), payload=payload, timeout=85)
        if remote.returncode:
            raise DiagnosticFailure('REMOTE_TIMEOUT' if remote.returncode == 124 else 'SSH_OR_REMOTE_FAILED')
        result['ssh_connected'] = True
        result['inspection'] = decode_report(remote.stdout)
        result.update(ok=True, code='PASS')
    except DiagnosticFailure as error:
        result['code'] = str(error)
    except subprocess.TimeoutExpired:
        result['code'] = 'SSH_TIMEOUT' if stage == 'SSH_FAILED' else 'HOST_PIN_TIMEOUT'
    except Exception:
        result['code'] = stage
    finally:
        for path in paths:
            try:
                path.unlink(missing_ok=True)
            except Exception:
                result.update(ok=False, code='CLEANUP_FAILED', cleanup_ok=False)
        if attempt is not None:
            try:
                # Only schema-checked facts and fixed diagnostics persist locally.
                (attempt / 'summary.json').write_text(json.dumps(result, sort_keys=True) + '\n', encoding='utf-8')
            except Exception:
                result.update(ok=False, code='SUMMARY_WRITE_FAILED')
    return result


def main():
    # Convert graceful runner cancellation into stack unwinding/credential cleanup.
    def cancelled(*_):
        raise DiagnosticFailure('CANCELLED')
    signal.signal(signal.SIGTERM, cancelled)
    signal.signal(signal.SIGINT, cancelled)
    result = diagnostic(os.environ)
    encoded = json.dumps(result, sort_keys=True)
    print(encoded)
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        try:
            with open(summary, 'a', encoding='utf-8') as stream:
                stream.write('```json\n' + encoded + '\n```\n')
        except Exception:
            return 1
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
