"""Inference-only Unix-socket gateway in front of a pinned `agy` CLI.

Runs as the dedicated `assisthub-agy` user, which alone owns the Google login
(system keyring) and agy config. Clients get text-in/structured-out over the
socket: no argv, cwd, tools, agent, environment or arbitrary model choice. The
agy process gets a fixed argv from the root-owned config, an empty working
directory, a scrubbed environment and the prompt on stdin (never in argv).

When `region_proxy` is configured (a dedicated loopback sing-box inbound whose
traffic all exits via Korea; other Google services stay on the HK route), every
agy process uses it from its first request. agy is never tried from Hong Kong
first: direct requests got the Google account judged ineligible for its location.
A location refusal is reported as `region`, never retried.
"""
import argparse
import asyncio
import json
import math
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

from . import protocol

FORBIDDEN_ARGS = ('--dangerously-skip-permissions', '--yolo', '--approval-mode', '--cwd', '--add-dir')
PASSABLE_ENV = frozenset(('HOME', 'DBUS_SESSION_BUS_ADDRESS', 'XDG_RUNTIME_DIR', 'LANG', 'LC_ALL'))
MAX_TIMEOUT = 300


class ConfigError(ValueError):
    pass


def _substitute(value, prompt):
    if value == '{prompt}':
        return prompt
    if isinstance(value, dict):
        return {k: _substitute(v, prompt) for k, v in value.items()}
    if isinstance(value, list):
        return [_substitute(v, prompt) for v in value]
    return value


class Config:
    def __init__(self, data):
        if not isinstance(data, dict):
            raise ConfigError('config must be an object')
        self.binary = data.get('binary')
        self.expected_version = data.get('expected_version')
        self.argv = data.get('argv')
        self.input_line = data.get('input_line')
        self.models = data.get('models')
        self.max_sessions = data.get('max_sessions', 4)
        self.idle_seconds = data.get('idle_seconds', 120)
        self.default_timeout = data.get('default_timeout', 120)
        self.workdir = data.get('workdir')
        self.schema_dir = data.get('schema_dir')
        self.pass_env = data.get('pass_env', ['HOME', 'DBUS_SESSION_BUS_ADDRESS', 'XDG_RUNTIME_DIR'])
        self.region_proxy = data.get('region_proxy')
        if not isinstance(self.binary, str) or not os.path.isabs(self.binary):
            raise ConfigError('binary must be an absolute path')
        if not isinstance(self.expected_version, str) or not self.expected_version:
            raise ConfigError('expected_version required: agy is pinned, never latest')
        if (not isinstance(self.argv, list) or not all(isinstance(a, str) for a in self.argv)
                or '{schema_file}' not in self.argv or '{model}' not in self.argv):
            raise ConfigError('argv must be strings and contain {model} and {schema_file}')
        if any(a.split('=', 1)[0] in FORBIDDEN_ARGS or '{prompt}' in a for a in self.argv):
            raise ConfigError('argv contains a forbidden flag or the prompt')
        if '{prompt}' not in json.dumps(self.input_line):
            raise ConfigError('input_line must contain "{prompt}"')
        if (not isinstance(self.models, list) or not self.models
                or not all(isinstance(m, str) and m and not m.startswith('-') for m in self.models)):
            raise ConfigError('models allowlist required')
        for name in ('max_sessions', 'idle_seconds', 'default_timeout'):
            value = getattr(self, name)
            if type(value) is not int or not 0 < value <= 3600:
                raise ConfigError('invalid ' + name)
        for name in ('workdir', 'schema_dir'):
            if not isinstance(getattr(self, name), str) or not os.path.isabs(getattr(self, name)):
                raise ConfigError(name + ' must be an absolute path')
        if not isinstance(self.pass_env, list) or set(self.pass_env) - PASSABLE_ENV:
            raise ConfigError('pass_env may only name ' + ', '.join(sorted(PASSABLE_ENV)))
        if self.region_proxy is not None:
            url = urlsplit(self.region_proxy) if isinstance(self.region_proxy, str) else None
            if (url is None or url.scheme not in ('http', 'socks5', 'socks5h') or url.username or url.password
                    or url.hostname not in ('127.0.0.1', '::1', 'localhost') or not url.port or url.path not in ('', '/')):
                raise ConfigError('region_proxy must be a credential-free loopback proxy URL')

    @classmethod
    def load(cls, path):
        info = os.stat(path, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022:
            raise ConfigError('config must be a regular file not writable by group/others')
        with open(path) as stream:
            return cls(json.load(stream))

    def environment(self, source=None, via_proxy=False):
        source = os.environ if source is None else source
        env = {k: source[k] for k in self.pass_env if k in source}
        env.update(PATH='/usr/local/bin:/usr/bin:/bin', AGY_CLI_DISABLE_AUTO_UPDATE='true')
        if via_proxy:
            for key in ('HTTPS_PROXY', 'https_proxy', 'HTTP_PROXY', 'http_proxy', 'ALL_PROXY', 'all_proxy'):
                env[key] = self.region_proxy
            env['NO_PROXY'] = env['no_proxy'] = 'localhost,127.0.0.1,::1'
        return env


def check_version(config):
    try:
        out = subprocess.run([config.binary, '--version'], capture_output=True, text=True, timeout=30,
                             env=config.environment(), cwd=config.workdir, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        raise ConfigError('agy binary not runnable') from None
    if config.expected_version not in (out.stdout + out.stderr).split():
        raise ConfigError('agy version mismatch: expected ' + config.expected_version)


class Session:
    """One agy process; turns are fed as stream-json lines on its stdin."""

    def __init__(self, config, model, schema, capture=None, via_proxy=False):
        self.config, self.model, self.schema, self.via_proxy = config, model, schema, via_proxy
        self.proc, self.schema_file, self.broken, self.turns = None, None, False, 0
        self.stderr_tail = bytearray()
        self.capture = capture

    async def start(self):
        fd, self.schema_file = tempfile.mkstemp(dir=self.config.schema_dir, prefix='schema-', suffix='.json')
        with os.fdopen(fd, 'w') as out:
            os.fchmod(out.fileno(), 0o600)
            json.dump(self.schema, out)
        argv = [self.config.binary] + [
            self.model if a == '{model}' else self.schema_file if a == '{schema_file}' else a
            for a in self.config.argv]
        self.proc = await asyncio.create_subprocess_exec(
            *argv, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, cwd=self.config.workdir,
            env=self.config.environment(via_proxy=self.via_proxy),
            start_new_session=True, limit=protocol.MAX_LINE)
        self._stderr = asyncio.ensure_future(self._drain_stderr())

    async def _drain_stderr(self):
        while True:
            chunk = await self.proc.stderr.read(4096)
            if not chunk:
                return
            # Bounded tail, used only to classify a failure; never logged or returned.
            self.stderr_tail = (self.stderr_tail + chunk)[-8192:]

    def _exited(self):
        self.broken = True
        tail = self.stderr_tail.decode('utf-8', 'replace')
        return {'ok': False, 'error': protocol.classify(tail) if tail.strip() else 'process_exited'}

    async def turn(self, prompt, timeout):
        if self.broken or self.proc.returncode is not None:
            return self._exited()
        self.turns += 1
        try:
            self.proc.stdin.write(protocol.encode(_substitute(self.config.input_line, prompt)))
            await self.proc.stdin.drain()
            async with asyncio.timeout(timeout):
                while True:
                    raw = await self.proc.stdout.readline()
                    if not raw:
                        await asyncio.wait({self._stderr}, timeout=2)
                        return self._exited()
                    if self.capture is not None:
                        self.capture.append(raw.decode('utf-8', 'replace').rstrip('\n'))
                    try:
                        event = protocol.decode(raw)
                    except ValueError:
                        continue
                    if protocol.is_result(event):
                        reply = protocol.result_reply(event, self.model)
                        if not reply['ok']:
                            self.broken = True
                        return reply
        except TimeoutError:
            self.broken = True
            return {'ok': False, 'error': 'timeout'}
        except (BrokenPipeError, ConnectionResetError):
            return self._exited()
        except (ValueError, asyncio.LimitOverrunError):
            self.broken = True
            return {'ok': False, 'error': 'agent_error'}

    async def close(self):
        if self.proc is not None:
            try:
                self.proc.stdin.close()
                await asyncio.wait_for(self.proc.wait(), 3)
            except (TimeoutError, OSError):
                pass
            if self.proc.returncode is None:
                try:
                    os.killpg(self.proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                await self.proc.wait()
            # Read pipes to EOF so the subprocess transport closes with this session.
            try:
                await asyncio.wait_for(self.proc.stdout.read(), 2)
            except (TimeoutError, ValueError, OSError):
                pass
            await asyncio.wait({self._stderr}, timeout=2)
        if self.schema_file:
            try:
                os.unlink(self.schema_file)
            except FileNotFoundError:
                pass


class Gateway:
    def __init__(self, config):
        self.config, self.active, self.sessions = config, 0, set()
        self.via_proxy = config.region_proxy is not None

    async def _turn(self, session, prompt, timeout):
        return session, await session.turn(prompt, timeout)

    def _timeout(self, request):
        value = request.get('timeout', self.config.default_timeout)
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 < value <= MAX_TIMEOUT:
            return None
        return value

    async def handle(self, reader, writer):
        session = None
        def send(reply):
            writer.write(protocol.encode(reply))
        try:
            while True:
                try:
                    line = await asyncio.wait_for(reader.readline(), self.config.idle_seconds)
                except (TimeoutError, ValueError, asyncio.LimitOverrunError):
                    break
                if not line:
                    break
                try:
                    request = protocol.decode(line)
                except ValueError:
                    send({'ok': False, 'error': 'invalid_request'})
                    break
                op = request.get('op')
                if op == 'session_close':
                    break
                if op in ('session_start', 'infer_once'):
                    if session is not None:
                        send({'ok': False, 'error': 'session_exists'})
                        await writer.drain()
                        continue
                    model, schema = request.get('model'), request.get('schema')
                    if model not in self.config.models:
                        send({'ok': False, 'error': 'model_not_allowed'})
                        await writer.drain()
                        continue
                    if not isinstance(schema, dict) or schema.get('type') != 'object':
                        send({'ok': False, 'error': 'invalid_request'})
                        await writer.drain()
                        continue
                    if self.active >= self.config.max_sessions:
                        send({'ok': False, 'error': 'busy'})
                        await writer.drain()
                        continue
                    self.active += 1
                    session = Session(self.config, model, schema, via_proxy=self.via_proxy)
                    self.sessions.add(session)
                    try:
                        await session.start()
                    except OSError:
                        send({'ok': False, 'error': 'agent_error'})
                        break
                    if op == 'session_start':
                        send({'ok': True})
                        await writer.drain()
                        continue
                if op in ('session_turn', 'infer_once'):
                    prompt, timeout = request.get('prompt'), self._timeout(request)
                    if session is None:
                        send({'ok': False, 'error': 'no_session'})
                    elif not isinstance(prompt, str) or not prompt.strip() or timeout is None:
                        send({'ok': False, 'error': 'invalid_request'})
                    else:
                        session, reply = await self._turn(session, prompt, timeout)
                        send(reply)
                        if op == 'infer_once' or session.broken:
                            break
                    await writer.drain()
                    continue
                send({'ok': False, 'error': 'invalid_request'})
                await writer.drain()
        except (ConnectionResetError, BrokenPipeError):
            pass
        finally:
            if session is not None and session in self.sessions:
                self.sessions.discard(session)
                try:
                    await session.close()
                finally:
                    self.active -= 1
            try:
                await writer.drain()
                writer.close()
            except (ConnectionResetError, BrokenPipeError):
                pass

    async def serve(self, socket_path, ready=None):
        path = Path(socket_path)
        if path.is_socket():
            path.unlink()
        old = os.umask(0o117)
        try:
            server = await asyncio.start_unix_server(self.handle, path=str(path), limit=protocol.MAX_LINE)
        finally:
            os.umask(old)
        os.chmod(path, 0o660)
        if ready is not None:
            ready.set()
        try:
            async with server:
                await server.serve_forever()
        finally:
            sessions, self.sessions = list(self.sessions), set()
            self.active -= len(sessions)
            await asyncio.gather(*(s.close() for s in sessions), return_exceptions=True)


async def selftest(config, model, via_proxy=False):
    """Run one tiny turn and print raw agy events, to confirm the protocol live."""
    events = []
    schema = {'type': 'object', 'properties': {'ok': {'type': 'boolean'}}, 'required': ['ok'],
              'additionalProperties': False}
    if via_proxy and not config.region_proxy:
        raise ConfigError('--via-proxy needs region_proxy in the config')
    session = Session(config, model, schema, capture=events, via_proxy=via_proxy)
    await session.start()
    try:
        reply = await session.turn('Return the JSON object {"ok": true}.', config.default_timeout)
    finally:
        await session.close()
    for line in events:
        print('event: ' + line)
    if not reply.get('ok') and session.stderr_tail:
        # Operator diagnostics only: the selftest prompt is fixed, so this holds no user data.
        print('stderr tail: ' + session.stderr_tail.decode('utf-8', 'replace')[-2000:])
    print('reply: ' + json.dumps(reply))
    return 0 if reply.get('ok') else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='operation', required=True)
    serve = commands.add_parser('serve')
    serve.add_argument('--config', required=True)
    serve.add_argument('--socket', required=True)
    test = commands.add_parser('selftest')
    test.add_argument('--config', required=True)
    test.add_argument('--model', required=True)
    test.add_argument('--via-proxy', action='store_true', help='start agy through region_proxy')
    args = parser.parse_args(argv)
    try:
        config = Config.load(args.config)
        check_version(config)
    except (ConfigError, OSError, ValueError) as error:
        print('agy-gateway: ' + str(error), file=sys.stderr)
        return 2
    if args.operation == 'selftest':
        try:
            return asyncio.run(selftest(config, args.model, args.via_proxy))
        except ConfigError as error:
            print('agy-gateway: ' + str(error), file=sys.stderr)
            return 2
    asyncio.run(Gateway(config).serve(args.socket))
    return 0
