"""Real namespace/socket checks use only empty fixtures in a private mount ns."""
import importlib.util
import json
import os
from pathlib import Path
import pwd
import shlex
import socket
import subprocess
import tempfile
import unittest
import uuid

HERE = Path(__file__).parent


class PreflightTests(unittest.TestCase):
    def test_historical_probe_masks_all_three_failures(self):
        for failed in ('id', 'python3', 'pdftotext'):
            with self.subTest(failed=failed), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                for name in ('id', 'python3', 'pdftotext'):
                    script = root / name
                    script.write_text('#!/bin/bash\necho public-version\nexit ' + ('19' if name == failed else '0') + '\n')
                    script.chmod(0o755)
                result = subprocess.run(['/bin/bash', '-c', 'id; python3 --version; pdftotext -v 2>&1 | /usr/bin/head -1'],
                                        env=dict(os.environ, PATH=d), stdin=subprocess.DEVNULL, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_provider_failure_mode_is_exclusive_and_non_sending(self):
        spec = importlib.util.spec_from_file_location('boundary_acceptance', HERE / 'acceptance.py')
        module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
        args = module.parse_args(['--provider-failure-only'])
        self.assertTrue(args.provider_failure_only)
        self.assertFalse(args.send_test)
        for other in (['--send-test'], ['--context-input-only'], ['--delivery-only'], ['--handoff-race-only']):
            result = subprocess.run(['/usr/bin/python3', '-B', str(HERE / 'acceptance.py'), '--provider-failure-only'] + other,
                                    stdin=subprocess.DEVNULL, capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertNotIn('Traceback', result.stderr)
            self.assertEqual(result.stdout, '')

    def test_each_failure_short_circuits_before_gateway_configuration(self):
        for failed in ('id', 'python3', 'pdftotext'):
            with self.subTest(failed=failed), tempfile.TemporaryDirectory() as d:
                root = Path(d)
                for name in ('id', 'python3', 'pdftotext'):
                    script = root / name
                    script.write_text('#!/bin/bash\nprintf "%s\\n" ' + name + ' >> "$MTS_TEST_LOG"\nexit ' + ('19' if name == failed else '0') + '\n')
                    script.chmod(0o755)
                log = root / 'calls'
                result = subprocess.run(['/bin/bash', '-c', 'source "$1"; sandbox_preflight || exit $?; printf configured > "$2"',
                                         'test', str(HERE / 'setup.sh'), str(root / 'gateway')],
                                        env=dict(os.environ, PATH=d, MTS_TEST_LOG=str(log)),
                                        stdin=subprocess.DEVNULL, capture_output=True, text=True)
                self.assertEqual(result.returncode, 19, result.stderr)
                expected = ['id', 'python3', 'pdftotext']
                self.assertEqual(log.read_text().splitlines(), expected[:expected.index(failed) + 1])
                self.assertFalse((root / 'gateway').exists())

    def test_success_preserves_each_program_exit_and_output(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for name in ('id', 'python3', 'pdftotext'):
                script = root / name
                script.write_text('#!/bin/bash\necho ' + name + '\n')
                script.chmod(0o755)
            result = subprocess.run(['/bin/bash', '-c', 'source "$1"; sandbox_preflight', 'test', str(HERE / 'setup.sh')],
                                    env=dict(os.environ, PATH=d), stdin=subprocess.DEVNULL, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), ['id', 'python3', 'pdftotext'])


@unittest.skipUnless(os.uname().sysname == 'Linux' and os.geteuid() == 0,
                     'requires Linux root, installed sandbox and private mount namespace')
class NetworkBoundaryTests(unittest.TestCase):
    def test_actual_launcher_denies_only_our_host_tcp_and_abstract_fixtures(self):
        self.assertNotEqual(os.readlink('/proc/self/ns/mnt'), os.readlink('/proc/1/ns/mnt'),
                            'run with unshare --mount --propagation private')
        identity = pwd.getpwnam('mimi-sandbox')
        with tempfile.TemporaryDirectory(prefix='mts1-offline-test-') as d, socket.socket() as tcp, socket.socket(socket.AF_UNIX) as abstract:
            root = Path(d); root.chmod(0o755)
            for name in ('home', 'tmp', 'inbox', 'handoff'):
                p = root / name; p.mkdir(); os.chown(p, identity.pw_uid, identity.pw_gid)
            source = root / 'launcher.py'; source.write_bytes((HERE / 'launcher.py').read_bytes()); source.chmod(0o644)
            tcp.bind(('127.0.0.1', 0)); tcp.listen(2)
            name = '\0mts1-unit-' + uuid.uuid4().hex
            abstract.bind(name); abstract.listen(2)
            endpoints = [(int(socket.AF_INET), tcp.getsockname()), (int(socket.AF_UNIX), name)]
            for family, address in endpoints:
                with socket.socket(family) as client: client.connect(address)
            code = '''import errno,json,os,socket
assert os.readlink('/proc/self/ns/net') != %r
results=[]
for family,address in %r:
 with socket.socket(family) as s:
  s.settimeout(2)
  try: s.connect(address)
  except OSError as exc:
   assert exc.errno in (errno.ECONNREFUSED,errno.ENETUNREACH,errno.EHOSTUNREACH), repr(exc)
   results.append(exc.errno)
  else: raise AssertionError('host fixture reachable')
print(json.dumps(results))
''' % (os.readlink('/proc/self/ns/net'), endpoints)
            script = 'python3 -c ' + shlex.quote(code)
            # Execute actual argv assembled by launcher, with only synthetic
            # workspace paths. Lifecycle/cancel has its own existing tests.
            runner = '''import base64,importlib.util,os,subprocess,sys
from pathlib import Path
spec=importlib.util.spec_from_file_location('launcher',sys.argv[1]);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
m.ROOT=Path(sys.argv[2])
m.run_command=lambda token,cmd,seconds: subprocess.run(cmd,stdin=subprocess.DEVNULL).returncode
os.environ['SSH_ORIGINAL_COMMAND']='run '+ 'f'*32 +' 15 '+base64.b64encode(sys.argv[3].encode()).decode()
sys.exit(m.main())
'''
            result = subprocess.run(['runuser', '-u', 'mimi-sandbox', '--', '/usr/bin/python3', '-B', '-c', runner,
                                     str(source), str(root), script], stdin=subprocess.DEVNULL,
                                    capture_output=True, text=True, timeout=25)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(json.loads(result.stdout)), 2)


if __name__ == '__main__': unittest.main()
