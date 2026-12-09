"""Trusted startup config through the real CLI and AF_UNIX CoreClient."""
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from assisthub_core import contracts, server
from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable


ROOT = Path(__file__).resolve().parents[2]
GRANTS = {
    'opaque-rw': {'owner_ref': 'synthetic-owner', 'scope': 'work:synthetic', 'read': True, 'write': True},
    'opaque-read': {'owner_ref': 'synthetic-owner', 'scope': 'work:synthetic', 'read': True, 'write': False},
    'opaque-write': {'owner_ref': 'synthetic-owner', 'scope': 'work:synthetic', 'read': False, 'write': True},
}


class StartupCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir='/tmp', prefix='d12-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / 'home'
        self.home.mkdir(mode=0o700)
        home_patch = patch.dict(os.environ, HOME=str(self.home))
        home_patch.start()
        self.addCleanup(home_patch.stop)
        self.config_dir = self.root / 'config'
        self.config_dir.mkdir(mode=0o700)
        self.config = self.config_dir / 'core-memory.json'
        self.runtime = self.root / 'runtime'
        self.db = self.runtime / 'core.db'
        self.blobs = self.runtime / 'blobs'
        self.public_path = self.runtime / 'public.sock'
        self.host_path = self.runtime / 'host.sock'

    def write_config(self, value=None, *, raw=None):
        self.config.write_text(raw if raw is not None else json.dumps(
            {'memory_bindings': GRANTS} if value is None else value), encoding='utf-8')
        self.config.chmod(0o600)
        return self.config

    def load(self, path=None):
        return server.load_startup_memory_bindings(self.config if path is None else path)

    def spawn(self, *, config=None, host=True, adopt=False):
        env = {
            'HOME': str(self.home), 'PATH': os.environ.get('PATH', '/usr/bin:/bin'),
            'PYTHONPATH': os.pathsep.join((str(ROOT), str(ROOT / 'core'))),
            'PYTHONDONTWRITEBYTECODE': '1', 'ASSISTHUB_DB_PATH': str(self.db),
            'ASSISTHUB_BLOB_DIR': str(self.blobs), 'ASSISTHUB_CORE_SOCKET': str(self.public_path),
        }
        env['TEST_INVOCATION_RECEIPT']=str(self.root/'invocation-ref')
        if adopt:
            env["ASSISTHUB_MEMORY_ADOPT_CURRENT"] = "1"
        if config is not None:
            env['ASSISTHUB_CORE_MEMORY_CONFIG'] = str(config)
        if host is True:
            env['ASSISTHUB_CORE_HOST_SOCKET'] = str(self.host_path)
        elif isinstance(host, str):
            env['ASSISTHUB_CORE_HOST_SOCKET'] = host
        process = subprocess.Popen([sys.executable, '-c', 'from core.tests.authority_fixture import startup;startup()'], cwd=ROOT,
                                   env=env, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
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
        client = CoreClient(self.public_path, timeout=0.5)
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if process.poll() is not None:
                self.fail('CLI exited before ready: %r' % (process.communicate(),))
            try:
                self.assertEqual(client.ping()['schema_version'], contracts.SCHEMA_VERSION)
                if host:
                    self.assertEqual(CoreClient(self.host_path, timeout=0.5).ping()['schema_version'],
                                     contracts.SCHEMA_VERSION)
                client.binding_ref=(self.root/'invocation-ref').read_text()
                return client
            except CoreUnavailable:
                time.sleep(0.02)
        self.fail('CLI never answered real CoreClient ping')

    def rejected_cli(self, config, *, host=True):
        process = self.spawn(config=config, host=host)
        # The released server ignores the new env and starts: expose that RED
        # without leaving a daemon behind or waiting for every timeout.
        deadline = time.monotonic() + 5
        while process.poll() is None and time.monotonic() < deadline:
            if self.public_path.exists():
                self.fail('invalid startup created a public socket')
            time.sleep(0.02)
        self.assertIsNotNone(process.poll(), 'invalid startup did not exit')
        stdout, stderr = process.communicate(timeout=1)
        self.assertEqual(process.returncode, 2)
        self.assertEqual(stdout, b'')
        self.assertIn(b'invalid startup configuration', stderr)
        for private in (str(config), 'synthetic-owner', 'opaque-rw', 'work:synthetic', 'secret-config-marker'):
            if private:
                self.assertNotIn(private.encode(), stderr)
        self.assertNotIn(b'Traceback', stderr)
        self.assertFalse(self.runtime.exists(), 'Store/blob/socket directories created before rejection')
        self.assertEqual(list(self.home.iterdir()), [])

    def denied(self, client, operation, args=None, *, selector='opaque-rw', code='BAD_REQUEST'):
        with self.assertRaises(CoreError) as caught:
            client.memory(operation, args, selector=selector)
        self.assertEqual(caught.exception.code, code)


class StartupLoaderTests(StartupCase):
    def test_valid_mapping_and_tmp_ancestor_alias(self):
        self.write_config()
        self.assertEqual(self.load(), GRANTS)
        # On macOS the requested /tmp spelling traverses Apple's /private/tmp alias.
        self.assertTrue(str(self.config).startswith('/tmp/'))
        self.assertEqual(self.load(self.config.resolve()), GRANTS)

    def test_invalid_path_rejected_before_open(self):
        self.write_config()
        leaf = self.config_dir / 'link.json'
        leaf.symlink_to(self.config)
        fifo = self.config_dir / 'fifo'
        os.mkfifo(fifo, 0o600)
        sock_path = self.config_dir / 'socket'
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.bind(str(sock_path))
            for path in ('', 'relative.json', self.config_dir / 'missing', self.config_dir, leaf, fifo, sock_path):
                with self.subTest(path=path), patch.object(server.os, 'open', side_effect=AssertionError('opened')) as opened:
                    with self.assertRaises((ValueError, OSError)):
                        self.load(path)
                    opened.assert_not_called()

    def test_unsafe_modes_rejected_before_open(self):
        self.write_config()
        for mode in (0o620, 0o602, 0o666):
            self.config.chmod(mode)
            with self.subTest(mode=mode), patch.object(server.os, 'open', side_effect=AssertionError('opened')) as opened:
                with self.assertRaises(ValueError):
                    self.load()
                opened.assert_not_called()

    def test_wrong_owner_rejected_before_open(self):
        self.write_config()
        with patch.object(server.os, 'geteuid', return_value=self.config.stat().st_uid + 1), \
             patch.object(server.os, 'open', side_effect=AssertionError('opened')) as opened:
            with self.assertRaises(ValueError):
                self.load()
            opened.assert_not_called()

    def test_duplicate_keys_at_envelope_selector_and_grant_levels(self):
        grant = json.dumps(GRANTS['opaque-rw'])
        cases = [
            '{"memory_bindings":{},"memory_bindings":{"s":' + grant + '}}',
            '{"memory_bindings":{"s":' + grant + ',"s":' + grant + '}}',
            '{"memory_bindings":{"s":{"owner_ref":"a","owner_ref":"b","scope":"s","read":true,"write":false}}}',
            '{"memory_bindings":{"s":{"owner_ref":"a","scope":"s","read":true,"read":false,"write":true}}}',
        ]
        for raw in cases:
            self.write_config(raw=raw)
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.load()

    def test_malformed_envelopes_and_grants(self):
        invalid = [[], {}, {'memory_bindings': None}, {'memory_bindings': {}},
                   {'memory_bindings': GRANTS, 'extra': True}, {'memory_bindings': []}]
        for grant in ({}, dict(GRANTS['opaque-rw'], read='true'), dict(GRANTS['opaque-rw'], write=1),
                      dict(GRANTS['opaque-rw'], owner_ref=''), dict(GRANTS['opaque-rw'], scope=' '),
                      dict(GRANTS['opaque-rw'], read=False, write=False), dict(GRANTS['opaque-rw'], extra=True)):
            invalid.append({'memory_bindings': {'s': grant}})
        invalid.append({'memory_bindings': {' ': GRANTS['opaque-rw']}})
        for value in invalid:
            self.write_config(value)
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.load()
        for raw in ('{', '', 'secret-config-marker'):
            self.write_config(raw=raw)
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.load()
        self.config.write_bytes(b'\xff')
        with self.assertRaises(ValueError):
            self.load()

    def test_leaf_swap_to_symlink_during_open_is_rejected(self):
        self.write_config()
        other = self.config_dir / 'other.json'
        other.write_text(self.config.read_text())
        other.chmod(0o600)
        real_open = os.open

        def swap(path, flags, *args, **kwargs):
            self.config.unlink()
            self.config.symlink_to(other)
            return real_open(path, flags, *args, **kwargs)

        with patch.object(server.os, 'open', side_effect=swap), self.assertRaises((ValueError, OSError)):
            self.load()

    def test_replaced_regular_descriptor_is_rejected_before_read(self):
        self.write_config()
        other = self.config_dir / 'other.json'
        other.write_text(self.config.read_text())
        other.chmod(0o600)
        real_open = os.open

        def replace(path, flags, *args, **kwargs):
            os.replace(other, self.config)
            return real_open(path, flags, *args, **kwargs)

        with patch.object(server.os, 'open', side_effect=replace), \
             patch.object(server.json, 'load', side_effect=AssertionError('read')) as read:
            with self.assertRaises(ValueError):
                self.load()
            read.assert_not_called()

    def test_descriptor_mode_owner_and_type_rechecked_before_read_and_closed(self):
        self.write_config()
        real_fstat = os.fstat
        for field, value in ((0, stat.S_IFREG | 0o622), (4, os.geteuid() + 1), (0, stat.S_IFIFO | 0o600)):
            descriptor = []

            def unsafe(fd):
                descriptor.append(fd)
                info = list(real_fstat(fd))
                info[field] = value
                return os.stat_result(info)

            with self.subTest(field=field, value=value), patch.object(server.os, 'fstat', side_effect=unsafe), \
                 patch.object(server.json, 'load', side_effect=AssertionError('read')) as read:
                with self.assertRaises(ValueError):
                    self.load()
                read.assert_not_called()
            self.assertEqual(len(descriptor), 1)
            with self.assertRaises(OSError):
                real_fstat(descriptor[0])

    def test_main_passes_trusted_external_authority_path_to_host(self):
        self.write_config()
        authority=str(self.root/'continuity.json')
        env={'ASSISTHUB_DB_PATH':str(self.db),'ASSISTHUB_BLOB_DIR':str(self.blobs),
             'ASSISTHUB_CORE_SOCKET':str(self.public_path),'ASSISTHUB_CORE_HOST_SOCKET':str(self.host_path),
             'ASSISTHUB_CORE_MEMORY_CONFIG':str(self.config),'ASSISTHUB_MEMORY_AUTHORITY_PATH':authority}
        with patch.dict(os.environ,env,clear=True), patch.object(server,'serve') as serve:
            server.main()
        self.assertEqual(serve.call_args.kwargs['memory_authority_path'],authority)
        self.assertEqual(serve.call_args.kwargs['memory_bindings'],GRANTS)
        self.assertFalse(self.runtime.exists())

    def test_constructor_requires_host_before_store_for_configured_bindings(self):
        with patch.object(server.store, 'Store', side_effect=AssertionError('Store opened')) as store:
            for host in (None, '', ' ', self.public_path):
                with self.subTest(host=host), self.assertRaises(ValueError):
                    server.CoreServer(self.db, self.blobs, self.public_path,
                                      memory_bindings=GRANTS, host_socket_path=host)
            store.assert_not_called()


class StartupCLITests(StartupCase):
    def test_absent_env_preserves_unconfigured_legacy_and_clean_shutdown(self):
        process = self.spawn()
        public = self.ready(process)
        self.denied(CoreClient(self.host_path), 'get_memory_snapshot', code='SERVICE_UNAVAILABLE')
        self.denied(public, 'get_memory_snapshot', code='SERVICE_REJECTED')
        self.assertEqual(stat.S_IMODE(self.host_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.public_path.stat().st_mode), 0o660)
        process.terminate()
        process.communicate(timeout=5)
        self.assertEqual(process.returncode, 0)
        self.assertFalse(self.public_path.exists())
        self.assertFalse(self.host_path.exists())

    def test_absent_env_still_allows_legacy_public_only(self):
        process = self.spawn(host=False)
        self.ready(process, host=False)
        self.assertFalse(self.host_path.exists())

    def test_valid_config_cli_enforces_grants_and_binding_over_real_sockets(self):
        self.write_config()
        process = self.spawn(config=self.config)
        public = self.ready(process)
        host = CoreClient(self.host_path)
        receipt = host.memory('upsert_context', {'subject_key': 'style', 'summary': 'synthetic private fact',
                              'expected_version': 0, 'request_key': 'startup-write'}, selector='opaque-rw')
        self.assertTrue(receipt['applied'])
        snapshot = host.memory('get_memory_snapshot', selector='opaque-read')
        self.assertEqual((snapshot['owner_ref'], snapshot['scope']), ('synthetic-owner', 'work:synthetic'))
        self.assertEqual(snapshot['facts'], [receipt['context']])
        self.assertEqual(host.memory('upsert_context', {'subject_key': 'style', 'summary': 'synthetic private fact',
                         'expected_version': 0, 'request_key': 'startup-write'}, selector='opaque-rw')['reason'],
                         'already_recorded')
        for op in ('upsert_context', 'close_context', 'withdraw_context'):
            self.denied(host, op, {}, selector='opaque-read', code='SERVICE_REJECTED')
        for op in ('get_context', 'get_memory_snapshot'):
            self.denied(host, op, selector='opaque-write', code='SERVICE_REJECTED')
        self.denied(host, 'get_memory_snapshot', selector='missing', code='SERVICE_UNAVAILABLE')
        for op in ('get_context', 'get_memory_snapshot', 'upsert_context', 'close_context', 'withdraw_context'):
            self.denied(public, op, code='SERVICE_REJECTED')
        for forged in ({'owner_ref': 'other'}, {'scope': 'other'}):
            self.denied(host, 'get_memory_snapshot', forged)
            with self.assertRaises(CoreError) as caught:
                host.call('memory', dict(selector='opaque-rw', operation='get_memory_snapshot', args={}, **forged))
            self.assertEqual(caught.exception.code, 'BAD_REQUEST')
        self.assertEqual(host.memory('get_memory_snapshot', selector='opaque-rw'), snapshot)
        self.assertEqual(public.tool('get_context')['data']['items'], [])
        self.assertEqual(stat.S_IMODE(self.host_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.public_path.stat().st_mode), 0o660)

    def test_existing_original_cli_adoption_and_persistent_restart(self):
        from assisthub_core.store import Store
        with Store(self.db,self.blobs) as original:
            original.command('upsert_context',dict(subject_key='original',summary='legal original'),
                             owner_ref='synthetic-owner',scope='work:synthetic')
        self.write_config()
        rejected=self.spawn(config=self.config)
        stdout,stderr=rejected.communicate(timeout=5)
        self.assertEqual(rejected.returncode,2)
        self.assertFalse(self.public_path.exists());self.assertFalse(self.host_path.exists())
        process=self.spawn(config=self.config,adopt=True)
        self.ready(process)
        self.assertEqual(CoreClient(self.host_path).memory('get_context',selector='opaque-read')[0]['summary'],
                         'legal original')
        control=Path(str(self.db)+'.memory-control.json')
        before=control.read_bytes()
        self.close_process(process)
        successor=self.spawn(config=self.config)
        self.ready(successor)
        self.assertEqual(control.read_bytes(),before)
        self.assertEqual(CoreClient(self.host_path).memory('get_context',selector='opaque-read')[0]['summary'],
                         'legal original')

    def recovery_fixture(self, state, *, with_authority=True):
        from assisthub_core.store import Store
        from assisthub_core.memory_service import bind_host_memory, host_memory_paths
        with Store(self.db, self.blobs) as st:
            st.command('upsert_context', dict(subject_key='retained', summary='private retained fact'),
                       owner_ref='synthetic-owner', scope='work:synthetic')
            guard = bind_host_memory(st, provision=True)
            identity = guard.authority.identity()
            guard.begin_restore(recovery_id='fixture-restore', snapshot_manifest={})
        authority, control = host_memory_paths(self.db)
        record = json.loads(control.read_text())
        record['state'] = state
        if state == 'READY_TO_ACTIVATE':
            record.update({k:identity[k] for k in ('authority_id', 'authority_epoch')})
        control.write_text(json.dumps(record))
        if not with_authority:
            authority.unlink()
        # Snapshot packages use DELETE even when the current runtime prefers WAL.
        # Startup must preserve this header instead of silently converting it.
        import sqlite3
        with sqlite3.connect(self.db) as db:
            db.execute('PRAGMA journal_mode=DELETE')
        self.write_config()
        return [self.db, control] + ([authority] if with_authority else [])

    def assert_recovery_socket_closed(self, state, *, with_authority=True):
        paths = self.recovery_fixture(state, with_authority=with_authority)
        before = {p:p.read_bytes() for p in paths}
        process = self.spawn(config=self.config, adopt=True)
        self.ready(process)
        self.assertEqual({p:p.read_bytes() for p in paths}, before)
        public, host = CoreClient(self.public_path, binding_ref=(self.root/'invocation-ref').read_text()), CoreClient(self.host_path)
        self.assertIn('memory_recovery_quarantined', public.ping()['memory']['blockers'])
        for operation, args in (
                ('get_context', {}), ('get_memory_snapshot', {}),
                ('upsert_context', dict(subject_key='new', summary='must not write')),
                ('close_context', dict(subject_key='retained', expected_version=1)),
                ('withdraw_context', dict(subject_key='retained', expected_version=1))):
            with self.subTest(operation=operation):
                with self.assertRaises(CoreError) as caught:
                    host.memory(operation, args, selector='opaque-rw')
                self.assertEqual(caught.exception.code, 'SERVICE_UNAVAILABLE')
                self.assertIn('memory_recovery_quarantined', str(caught.exception))
                if operation != 'get_memory_snapshot':
                    result = public.tool(operation, args)
                    self.assertEqual(result['status'], 'unavailable')
                    self.assertEqual(result['error'], 'memory_recovery_quarantined')
        # No configured selector is necessary to surface the domain blocker.
        with self.assertRaises(CoreError) as caught:
            host.memory('get_context', selector='missing')
        self.assertEqual(caught.exception.code, 'SERVICE_UNAVAILABLE')
        self.assertIn('memory_recovery_quarantined', str(caught.exception))
        self.assertNotEqual(public.tool('get_tasks')['status'], 'unavailable')
        for name in ('get_system_overview', 'get_source_health'):
            result = public.tool(name)
            self.assertIn('memory_recovery_quarantined', result['coverage_gaps'])
        self.assertEqual({p:p.read_bytes() for p in paths}, before)
        self.close_process(process)
        self.assertEqual(process.returncode, 0)
        self.assertEqual({p:p.read_bytes() for p in paths}, before)
        if not with_authority:
            self.assertFalse(Path(str(self.db)+'.memory-authority.json').exists())

    def test_quarantined_core_real_socket_memory_context_closed_bytes_unchanged(self):
        self.assert_recovery_socket_closed('QUARANTINED', with_authority=False)

    def test_reconciling_core_real_socket_memory_context_closed_bytes_unchanged(self):
        self.assert_recovery_socket_closed('RECONCILING')

    def test_ready_to_activate_core_real_socket_memory_context_closed_bytes_unchanged(self):
        self.assert_recovery_socket_closed('READY_TO_ACTIVATE')

    def test_recovery_invalid_control_still_refuses_startup_without_writes(self):
        paths = self.recovery_fixture('QUARANTINED')
        control = paths[1]
        original = json.loads(control.read_text())
        for changes in ({'state':'INVALID'}, {'store_id':'/foreign/db'}, {'recovery_id':None},
                        {'authority_id':'foreign', 'authority_epoch':'foreign'},
                        {'state':'READY_TO_ACTIVATE'}):
            with self.subTest(changes=changes):
                control.write_text(json.dumps(dict(original, **changes)))
                before = {p:p.read_bytes() for p in paths}
                process = self.spawn(config=self.config, adopt=True)
                process.communicate(timeout=5)
                self.assertEqual(process.returncode, 2)
                self.assertFalse(self.public_path.exists())
                self.assertFalse(self.host_path.exists())
                self.assertEqual({p:p.read_bytes() for p in paths}, before)

    def test_recovery_newer_schema_still_refuses_startup_without_writes(self):
        import sqlite3
        paths = self.recovery_fixture('QUARANTINED', with_authority=False)
        with sqlite3.connect(self.db) as db:
            db.execute("UPDATE schema_meta SET value=? WHERE key='schema_version'",
                       (str(contracts.SCHEMA_VERSION+1),))
        before = {p:p.read_bytes() for p in paths}
        process = self.spawn(config=self.config)
        _, stderr = process.communicate(timeout=5)
        self.assertNotEqual(process.returncode, 0)
        self.assertIn(b'newer than supported', stderr)
        self.assertFalse(self.public_path.exists())
        self.assertEqual({p:p.read_bytes() for p in paths}, before)

    def test_empty_config_env_rejects_before_store(self):
        self.rejected_cli('')

    def test_relative_config_rejects_before_store(self):
        self.rejected_cli('secret-config-marker.json')

    def test_missing_config_rejects_before_store(self):
        self.rejected_cli(self.config)

    def test_leaf_symlink_config_rejects_before_store(self):
        self.write_config()
        leaf = self.config_dir / 'link'
        leaf.symlink_to(self.config)
        self.rejected_cli(leaf)

    def test_directory_config_rejects_before_store(self):
        self.rejected_cli(self.config_dir)

    def test_fifo_config_rejects_without_hanging_or_store(self):
        os.mkfifo(self.config, 0o600)
        self.rejected_cli(self.config)

    def test_unsafe_mode_config_rejects_before_store(self):
        self.write_config()
        self.config.chmod(0o620)
        self.rejected_cli(self.config)

    def test_malformed_config_rejects_without_leaking_content(self):
        self.write_config(raw='secret-config-marker')
        self.rejected_cli(self.config)

    def test_invalid_utf8_config_rejects_before_store(self):
        self.write_config()
        self.config.write_bytes(b'\xff')
        self.rejected_cli(self.config)

    def test_duplicate_config_rejects_before_store(self):
        self.write_config(raw='{"memory_bindings":{},"memory_bindings":' + json.dumps(GRANTS) + '}')
        self.rejected_cli(self.config)

    def test_extra_envelope_config_rejects_before_store(self):
        self.write_config({'memory_bindings': GRANTS, 'extra': 'secret-config-marker'})
        self.rejected_cli(self.config)

    def test_empty_mapping_config_rejects_before_store(self):
        self.write_config({'memory_bindings': {}})
        self.rejected_cli(self.config)

    def test_null_mapping_config_rejects_before_store(self):
        self.write_config({'memory_bindings': None})
        self.rejected_cli(self.config)

    def test_invalid_grant_config_rejects_before_store(self):
        self.write_config({'memory_bindings': {'s': dict(GRANTS['opaque-rw'], write='true')}})
        self.rejected_cli(self.config)

    def test_configured_cli_requires_privileged_host_socket(self):
        self.write_config()
        self.rejected_cli(self.config, host=False)

    def test_configured_cli_rejects_empty_host_socket(self):
        self.write_config()
        self.rejected_cli(self.config, host='')

    def test_configured_cli_rejects_same_host_and_public_socket(self):
        self.write_config()
        self.rejected_cli(self.config, host=str(self.public_path))
