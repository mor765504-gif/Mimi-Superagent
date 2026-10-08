"""D17 actual CLI startup, bounded private config, no effects before rejection."""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from assisthub_core import server
from assisthub_core.interpretation import load_mail_bindings
from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable
from datetime import datetime, timezone
from adapters.google_sources import gmail

EVIDENCE = Path(os.environ.get('ASSISTHUB_MAIL_WIRING_TEST_ROOT', tempfile.gettempdir()))
GRANT = dict(owner_ref='legacy', scope='shared', account_ref='fixture@example.invalid', read=True, write=True)


def envelope():
    message = {'id': 'cli', 'threadId': 'cli-thread', 'payload': {'mimeType': 'text/plain'}}
    return gmail.semantic_observation_envelope(message, {'id': 'cli-thread', 'messages': [message]},
        datetime(2026, 10, 8, tzinfo=timezone.utc).isoformat(), account_ref=GRANT['account_ref'])

ROOT = Path(__file__).resolve().parents[2]
GRANTS = {'mail-reader': GRANT}


class MailStartupTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=EVIDENCE, prefix='s-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root/'home'
        self.home.mkdir(mode=0o700)
        self.config = self.root/'mail.json'
        self.runtime = self.root/'run'
        self.db, self.blobs = self.runtime/'db', self.runtime/'blobs'
        self.public_path, self.host_path = self.runtime/'c.sock', self.runtime/'h.sock'
    def write_config(self, value=None, *, raw=None):
        self.config.write_text(raw if raw is not None else json.dumps(GRANTS if value is None else value))
        self.config.chmod(0o600)
        return self.config
    def spawn(self, config=None, *, host=True):
        env = {'HOME': str(self.home), 'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
               'PYTHONPATH': os.pathsep.join((str(ROOT), str(ROOT/'core'))),
               'PYTHONDONTWRITEBYTECODE': '1', 'ASSISTHUB_DB_PATH': str(self.db),
               'ASSISTHUB_BLOB_DIR': str(self.blobs), 'ASSISTHUB_CORE_SOCKET': str(self.public_path)}
        if config is not None:
            env['ASSISTHUB_MAIL_BINDINGS_FILE'] = os.fspath(config)
        if host is True:
            env['ASSISTHUB_CORE_HOST_SOCKET'] = str(self.host_path)
        elif isinstance(host, str):
            env['ASSISTHUB_CORE_HOST_SOCKET'] = host
        process = subprocess.Popen([sys.executable, '-m', 'assisthub_core.server'], cwd=ROOT,
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(self.close_process, process)
        return process
    @staticmethod
    def close_process(process):
        if process.poll() is None:
            process.terminate()
        try:
            process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate(timeout=5)
    def ready(self, process, *, host=True):
        deadline = time.monotonic()+6
        while time.monotonic() < deadline:
            if process.poll() is not None:
                self.fail('CLI exited before readiness: %r' % (process.communicate(),))
            try:
                client = CoreClient(self.public_path, timeout=0.2)
                client.ping()
                if host:
                    CoreClient(self.host_path, timeout=0.2).ping()
                return client
            except CoreUnavailable:
                time.sleep(0.02)
        self.fail('CLI never answered AF_UNIX ping')
    def rejected(self, config, *, host=True):
        process = self.spawn(config, host=host)
        deadline = time.monotonic()+5
        while process.poll() is None and time.monotonic() < deadline:
            self.assertFalse(self.runtime.exists(), 'Store/filesystem effects preceded invalid-config rejection')
            time.sleep(0.02)
        self.assertIsNotNone(process.poll(), 'invalid config did not exit')
        stdout, stderr = process.communicate(timeout=1)
        self.assertEqual(process.returncode, 2)
        self.assertEqual(stdout, b'')
        self.assertIn(b'invalid startup configuration', stderr)
        self.assertNotIn(b'Traceback', stderr)
        for private in (str(config), 'mail-reader', GRANT['account_ref'], 'private-config-marker'):
            if private:
                self.assertNotIn(private.encode(), stderr)
        self.assertFalse(self.runtime.exists(), 'rejected startup left DB/blob/socket or writer-lock directory')
        self.assertEqual(list(self.home.iterdir()), [])
    def test_absence_keeps_legacy_startup_and_no_mail_grants(self):
        process = self.spawn(host=False)
        client = self.ready(process, host=False)
        self.assertTrue(self.db.is_file())
        self.assertFalse(self.host_path.exists())
        with self.assertRaises(CoreError) as caught:
            client.service('state_interpretation', 'basis', {'receipt_id': 'missing'}, scope='mail-reader')
        self.assertEqual(caught.exception.code, 'SERVICE_REJECTED')
    def test_absent_config_on_host_socket_is_unconfigured(self):
        process = self.spawn()
        self.ready(process)
        with self.assertRaises(CoreError) as caught:
            CoreClient(self.host_path).service('state_interpretation', 'basis', {'receipt_id': 'missing'}, scope='mail-reader')
        self.assertEqual(caught.exception.code, 'SERVICE_UNAVAILABLE')
    def test_configured_real_socket_basis_apply_and_shutdown(self):
        process = self.spawn(self.write_config())
        client = self.ready(process)
        receipt = client.ingest(envelope())
        host = CoreClient(self.host_path)
        basis = host.service('state_interpretation', 'basis', {'receipt_id': receipt['receipt_id']}, scope='mail-reader')
        result = host.service('state_interpretation', 'apply', {'receipt_id': receipt['receipt_id'],
            'expected_versions': [], 'effects': [{'type': 'record_task', 'args': {'title': 'CLI mail task'}}]}, scope='mail-reader')
        self.assertTrue(result['applied'])
        self.assertEqual(result['request_key'], basis['request_key'])
        self.assertEqual(stat.S_IMODE(self.host_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.public_path.stat().st_mode), 0o660)
        with self.assertRaises(CoreError) as caught:
            client.service('state_interpretation', 'basis', {'receipt_id': receipt['receipt_id']}, scope='mail-reader')
        self.assertEqual(caught.exception.code, 'SERVICE_REJECTED')
        self.close_process(process)
        self.assertEqual(process.returncode, 0)
        self.assertFalse(self.public_path.exists())
        self.assertFalse(self.host_path.exists())
    def test_empty_grants_do_not_require_host_socket(self):
        process = self.spawn(self.write_config({}), host=False)
        self.ready(process, host=False)
    def test_tmp_ancestor_alias_preserves_existing_loader_semantics(self):
        config = self.write_config()
        for path in dict.fromkeys((str(config), str(config.resolve()))):
            self.assertEqual(load_mail_bindings(path), GRANTS)
    def test_relative_and_empty_config_paths_rejected_before_store(self):
        self.write_config()
        for config in ('', os.path.relpath(self.config, ROOT)):
            with self.subTest(config=config):
                self.rejected(config)
    def test_missing_malformed_and_oversized_config_rejected_before_store(self):
        self.rejected(self.root/'missing.json')
        for raw in ('{private-config-marker', '[]', '"private-config-marker"', ' '*65537):
            self.write_config(raw=raw)
            with self.subTest(length=len(raw)):
                self.rejected(self.config)
    def test_invalid_grants_rejected_by_actual_cli_before_store(self):
        invalid = [{'mail-reader': {**GRANT, 'write': 'true'}},
                   {'mail-reader': {**GRANT, 'read': 1}},
                   {'mail-reader': {**GRANT, 'account_ref': ''}},
                   {'mail-reader': {**GRANT, 'scope': None}},
                   {'mail-reader': {**GRANT, 'owner_ref': ''}},
                   {'mail-reader': {**GRANT, 'extra': 'private-config-marker'}},
                   {'mail-reader': []}, {'': GRANT}]
        for value in invalid:
            with self.subTest(value=value):
                self.rejected(self.write_config(value))
    def test_unsafe_mode_and_symlink_config_rejected_before_store(self):
        self.write_config()
        for mode in (0o644, 0o620, 0o602):
            self.config.chmod(mode)
            with self.subTest(mode=mode):
                self.rejected(self.config)
        self.config.chmod(0o600)
        alias = self.root/'alias.json'
        alias.symlink_to(self.config)
        self.rejected(alias)
    def test_nonempty_grants_require_missing_blank_and_separate_host_socket_pre_store(self):
        self.write_config()
        for host in (False, '', ' ', str(self.public_path), str(self.public_path.resolve())):
            with self.subTest(host=host):
                self.rejected(self.config, host=host)
    def test_constructor_validates_grants_and_host_socket_before_store(self):
        bad = [{'mail-reader': {**GRANT, 'write': 'true'}}, {'mail-reader': {**GRANT, 'account_ref': None}}]
        for mapping in bad:
            with self.subTest(mapping=mapping), patch.object(server.store, 'Store', side_effect=AssertionError('Store called')) as store:
                with self.assertRaises(ValueError):
                    server.CoreServer(self.db, self.blobs, self.public_path, mail_bindings=mapping, host_socket_path=self.host_path)
                store.assert_not_called()
        for host in (None, '', ' ', self.public_path, self.public_path.resolve()):
            with self.subTest(host=host), patch.object(server.store, 'Store', side_effect=AssertionError('Store called')) as store:
                with self.assertRaises(ValueError):
                    server.CoreServer(self.db, self.blobs, self.public_path, mail_bindings=GRANTS, host_socket_path=host)
                store.assert_not_called()
        self.assertFalse(self.runtime.exists())


if __name__ == '__main__':
    unittest.main()
