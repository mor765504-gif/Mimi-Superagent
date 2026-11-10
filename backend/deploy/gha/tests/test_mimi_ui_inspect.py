"""Synthetic S0 verification only: never SSH or inspect the host."""
import ast
import contextlib
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[1]

def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, BASE / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

remote = load('s0_remote', 'mimi-ui-inspect-remote.py')
transport = load('s0_transport', 'mimi-ui-inspect.py')
SECRET = 'SYNTHETIC_PRIVATE_SENTINEL_DO_NOT_ECHO'
TARGET = r"printf 'Host vps\n  HostName 192.0.2.10\n  User fixture\n'"


class SchemaTests(unittest.TestCase):
    def test_blank_is_fixed_and_valid(self):
        result = remote.blank()
        remote.validate(result)
        self.assertEqual(transport.decode_report(json.dumps(result).encode()), result)
        self.assertIn('UNVERIFIED_NO_WRITE_PROBE', json.dumps(result))
        self.assertIn('UNVERIFIED_NO_MODEL_REQUEST', json.dumps(result))

    def test_malicious_fields_types_enums(self):
        mutations = [lambda x: x.update(secret=SECRET),
                     lambda x: x.update(native_source_locator=SECRET),
                     lambda x: x['units']['core'].update(pid=True),
                     lambda x: x['units']['core'].update(release_label_revision=SECRET),
                     lambda x: x['units']['core'].update(active=SECRET),
                     lambda x: x['global_health'].update(status=-1),
                     lambda x: x['global_health'].update(status=600),
                     lambda x: x['profiles']['default'].update(profile_env_file_present=SECRET),
                     lambda x: x['markers'].update(message_identity=SECRET)]
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                value = remote.blank()
                mutate(value)
                with self.assertRaises(transport.DiagnosticFailure):
                    transport.decode_report(json.dumps(value).encode())

    def test_invalid_stdout(self):
        for data in (b'\xff', b'[]', b'null', b'{}\n'+SECRET.encode(), b'x'*65537,
                     b'{"schema":"MIMI_UI_S0_V2","schema":"MIMI_UI_S0_V2"}', b'{"x":NaN}'):
            with self.subTest(data=data[:10]), self.assertRaises(transport.DiagnosticFailure):
                transport.decode_report(data)


class FilesystemTests(unittest.TestCase):
    def test_source_ast_never_executes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'core/assisthub_core'
            source.mkdir(parents=True)
            path = source / 'contracts.py'
            path.write_text('raise RuntimeError("'+SECRET+'")\nSCHEMA_VERSION = 41\n')
            self.assertEqual(remote.code_schema(root), 41)
            path.write_text('SCHEMA_VERSION = __import__("os").getpid()')
            with self.assertRaises(ValueError):
                remote.code_schema(root)
            self.assertEqual(remote.source_marker(root, 'missing', 'abc'), 'UNKNOWN')
            self.assertEqual(remote.source_marker(root, 'core/assisthub_core/contracts.py', 'abc'), 'NOT_FOUND_IN_CANDIDATE')

    def test_database_read_only_metadata_and_missing_no_create(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'db.sqlite'
            with contextlib.closing(sqlite3.connect(path)) as db:
                db.execute('CREATE TABLE schema_meta (key TEXT, value TEXT)')
                db.execute("INSERT INTO schema_meta VALUES ('schema_version','41')")
                db.execute('CREATE TABLE sessions (secret TEXT)')
                db.execute('INSERT INTO sessions VALUES (?)', (SECRET,))
                db.commit()
            before = path.read_bytes()
            self.assertEqual(remote.db_schema(path), 41)
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()), ['db.sqlite'])
            missing = Path(tmp) / 'missing'
            with self.assertRaises(sqlite3.OperationalError):
                remote.db_schema(missing)
            self.assertFalse(missing.exists())

    def test_path_escape_and_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'allowed'
            root.mkdir()
            (root / 'outside').symlink_to('/etc')
            with self.assertRaises(ValueError):
                remote.under(root / 'outside/passwd', [root])

    def test_outside_env_symlink_is_unknown_not_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / 'home'
            home.mkdir()
            external = Path(tmp) / 'external'
            external.write_text(SECRET)
            (home / '.env').symlink_to(external)
            self.assertIsNone(remote.file_present(home / '.env', [home]))
            self.assertFalse(remote.file_present(home / 'missing', [home]))
            self.assertEqual(remote.source_marker(home, '.env', SECRET), 'UNKNOWN')

    def test_active_wal_latest_metadata_no_logical_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'live.sqlite'
            with contextlib.closing(sqlite3.connect(path)) as writer:
                self.assertEqual(writer.execute('PRAGMA journal_mode=WAL').fetchone()[0], 'wal')
                writer.execute('PRAGMA wal_autocheckpoint=0')
                writer.execute('CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT)')
                writer.execute("INSERT INTO schema_meta VALUES ('schema_version','40')")
                writer.execute('CREATE TABLE business (value TEXT)')
                writer.execute('INSERT INTO business VALUES (?)', (SECRET,))
                writer.commit()
                writer.execute('PRAGMA wal_checkpoint(TRUNCATE)')
                writer.execute("UPDATE schema_meta SET value='41' WHERE key='schema_version'")
                writer.commit()
                self.assertGreater(Path(str(path) + '-wal').stat().st_size, 0)
                # Control demonstrates that the newly committed metadata is in WAL.
                with contextlib.closing(sqlite3.connect(path.as_uri()+'?immutable=1', uri=True)) as stale:
                    self.assertEqual(stale.execute('SELECT value FROM schema_meta').fetchone()[0], '40')
                before = list(writer.iterdump())
                changes = writer.total_changes
                trace = []
                connect = sqlite3.connect
                def reader(*args, **kwargs):
                    db = connect(*args, **kwargs)
                    db.set_trace_callback(trace.append)
                    return db
                with patch.object(remote.sqlite3, 'connect', reader):
                    self.assertEqual(remote.db_schema(path), 41)
                self.assertEqual(list(writer.iterdump()), before)
                self.assertEqual(writer.total_changes, changes)
                self.assertEqual(trace, ['PRAGMA query_only=ON',
                    "SELECT value FROM schema_meta WHERE key='schema_version' LIMIT 1"])

    def test_projection_and_unsupported(self):
        value = remote.yaml_projection('platforms:\n  other: {enabled: false}\n  api_server:\n    enabled: true\n    port: 8642\nplatform_toolsets:\n  api_server: [mcp-ai-daily, clarify]\nplugins:\n  enabled:\n    - mimi_memory\n')
        self.assertEqual(value[('platforms', 'api_server', 'port')], '8642')
        self.assertEqual(value[('plugins', 'enabled')], ['mimi_memory'])
        self.assertEqual(remote.yaml_projection('model:\n  unrelated: |\n    arbitrary text\nplugins:\n  enabled: [mimi_memory]'), {('plugins',): {'enabled': ['mimi_memory']}, ('plugins','enabled'): ['mimi_memory']})
        for text in ('plugins: &anchor foo', 'plugins: !python/object foo', 'plugins: |\n  secret', 'plugins: 1\nplugins: 2', 'plugins:\n  - {anything: value}'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                remote.yaml_projection(text)

    def test_process_locator_does_not_emit_other_environment(self):
        with patch.object(remote, 'read', return_value='SECRET='+SECRET+'\x00ASSISTHUB_DB_PATH=/var/lib/assisthub-core/core.db\x00'):
            result = remote.process_locations(123)
            self.assertEqual(set(result), {'ASSISTHUB_DB_PATH'})

    def test_unit_subprocess_no_arbitrary_output(self):
        completed = subprocess.CompletedProcess([], 0, ('ActiveState='+SECRET+'\nMainPID=0\nSubState=running\nWorkingDirectory=/private/'+SECRET).encode())
        with patch.object(remote.subprocess, 'run', return_value=completed) as run:
            public, internal = remote.unit('assisthub-core.service')
        self.assertNotIn(SECRET, json.dumps(public))
        self.assertEqual(public['active'], 'UNKNOWN')
        self.assertEqual(run.call_args.kwargs['stderr'], subprocess.DEVNULL)
        self.assertEqual(run.call_args.kwargs['timeout'], 4)

    def test_uid_read_check_fork_does_not_change_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'key'
            path.write_text(SECRET)
            uid = os.geteuid()
            self.assertTrue(remote.uid_readable(path, uid))
            self.assertEqual(os.geteuid(), uid)
            self.assertIsNone(remote.uid_readable(path, None))

    def test_socket_connect_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'socket'
            with socket.socket(socket.AF_UNIX) as listener:
                listener.bind(str(path))
                listener.listen()
                self.assertTrue(remote.socket_check(path))
                conn, _ = listener.accept()
                with conn:
                    self.assertEqual(conn.recv(1), b'')


class YamlCoverageTests(unittest.TestCase):
    # Golden projection is independent of parser internals. The first shape is
    # ordinary PyYAML safe_dump's default indentless block sequence formatting.
    GOLDEN = {
        ('plugins', 'enabled'): ['mimi_orchestration', 'mimi_search_strategy'],
        ('platform_toolsets', 'api_server'): ['web', 'mimi_orchestration'],
        ('platform_toolsets', 'feishu'): ['mcp-ai-daily'],
    }
    def test_independent_yaml_golden_shapes(self):
        fixtures = (
            'plugins:\n  enabled:\n  - mimi_orchestration\n  - mimi_search_strategy\nplatform_toolsets:\n  api_server:\n  - web\n  - mimi_orchestration\n  feishu:\n  - mcp-ai-daily\n',
            'plugins:\n  enabled:\n    - mimi_orchestration\n    - mimi_search_strategy\nplatform_toolsets:\n  api_server:\n    - web\n    - mimi_orchestration\n  feishu: [mcp-ai-daily]\n',
            'plugins:\n  enabled: [mimi_orchestration, mimi_search_strategy]\nplatform_toolsets:\n  api_server: [web, mimi_orchestration]\n  feishu: [mcp-ai-daily]\n',
        )
        for text in fixtures:
            with self.subTest(text=text):
                result = remote.yaml_projection(text)
                self.assertEqual({key: result[key] for key in self.GOLDEN}, self.GOLDEN)
                self.assertIsInstance(result[('plugins',)], dict)
                self.assertIsInstance(result[('platform_toolsets',)], dict)
        try:
            import yaml
        except ImportError:
            return  # No dependency installation; static goldens above always run.
        dumped = yaml.safe_dump({'plugins': {'enabled': ['mimi_orchestration','mimi_search_strategy']},
            'platform_toolsets': {'api_server': ['web','mimi_orchestration'], 'feishu': ['mcp-ai-daily']}})
        result = remote.yaml_projection(dumped)
        self.assertEqual({key: result[key] for key in self.GOLDEN}, self.GOLDEN)

    def test_null_is_unknown_and_explicit_empty_is_known_empty(self):
        for text in ('plugins:\n  enabled:\nplatform_toolsets:\n  api_server:\n',
                     'plugins:\n  enabled: null\nplatform_toolsets:\n  api_server: ~\n'):
            result = remote.yaml_projection(text)
            self.assertIsNone(result[('plugins', 'enabled')])
            self.assertIsNone(result[('platform_toolsets', 'api_server')])
        result = remote.yaml_projection('plugins:\n  enabled: []\nplatform_toolsets:\n  api_server: []\n')
        self.assertEqual(result[('plugins', 'enabled')], [])
        self.assertEqual(result[('platform_toolsets', 'api_server')], [])

    def test_mixed_duplicate_or_complex_nodes_rejected_non_echo(self):
        for body in (
            '  enabled:\n    - web\n    other: value',
            '  enabled:\n    other: value\n    - web',
            '  enabled: []\n  - web',
            '  enabled:\n  - web\n  enabled: []',
            '  enabled:\n  - web\n   - mimi_orchestration',
            '  enabled:\n  - key: value',
            '  enabled:\n  - [web]',
            '  enabled: [web,]',
            '  enabled: [true]',
            '  enabled: [123]',
            '  enabled:\n  - no',
            '  enabled: [web]\n---\nplatform_toolsets:\n  api_server: [web]',
            '  enabled: &anchor '+SECRET,
            '  enabled: [web]\n  enabled: [other]',
            '  enabled: {duplicate: true, duplicate: false}',
            '  enabled: {ambiguous:true}',
        ):
            with self.subTest(body=body):
                with self.assertRaises(ValueError) as error:
                    remote.yaml_projection('plugins:\n'+body+'\n')
                self.assertEqual(str(error.exception), 'UNSUPPORTED_CONFIG')
                self.assertNotIn(SECRET, str(error.exception))


class SourceLocatorTests(unittest.TestCase):
    def make_source(self, root):
        # Required base modules independent from the inspector constant.
        for path in ('gateway/platforms/api_server.py', 'gateway/run.py', 'agent/turn_context.py'):
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('# synthetic source only')

    def test_profile_cwd_outside_source_uses_known_candidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp).resolve()
            native = tmp / 'opt/hermes-agent'
            self.make_source(native)
            profile = tmp / 'profile'
            profile.mkdir()
            root, mode = remote.hermes_source({'cwd': profile, 'working_directory': profile},
                [native, tmp / 'home-alias'])
            self.assertEqual((root, mode), (native, 'KNOWN_INSTALLATION_CANDIDATE'))
            # No raw process/candidate paths are included in the schema report.
            report = remote.blank()
            report['native_source_locator'] = mode
            remote.validate(report)
            self.assertNotIn(str(tmp), json.dumps(report))

    def test_symlink_alias_deduped_process_association_honest(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp).resolve()
            native, alias = tmp / 'native', tmp / 'alias'
            self.make_source(native)
            alias.symlink_to(native, target_is_directory=True)
            with patch.object(remote, 'under', wraps=remote.under) as under:
                root, mode = remote.hermes_source({'cwd': alias}, [native, alias])
            self.assertEqual((root, mode), (native, 'PROCESS_BOUND_CANDIDATE'))
            self.assertEqual(under.call_count, 3)  # alias not revalidated/scanned

    def test_no_valid_candidate_and_module_escape_is_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp).resolve()
            native = tmp / 'native'
            native.mkdir()
            self.assertEqual(remote.hermes_source({'cwd': tmp}, [native]), (None, 'UNKNOWN'))
            self.make_source(native)
            module = native / 'gateway/run.py'
            module.unlink()
            outside = tmp / 'external.py'
            outside.write_text(SECRET)
            module.symlink_to(outside)
            self.assertEqual(remote.hermes_source({'cwd': native}, [native]), (None, 'UNKNOWN'))

    def test_candidates_are_fixed_and_process_hint_never_selects_arbitrary_path(self):
        self.assertEqual(remote.HERMES_CANDIDATES,
            ('/opt/hermes-agent', '/home/hermes/.hermes/hermes-agent'))
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp).resolve()
            self.make_source(tmp / 'unapproved')
            self.assertEqual(remote.hermes_source({'cwd': tmp / 'unapproved'}, [tmp / 'missing']),
                (None, 'UNKNOWN'))



class InstallerAnchorTests(unittest.TestCase):
    def test_markers_against_independent_repository_installer_facts(self):
        hermes = BASE.parent / 'hermes'
        def constant(filename, name):
            tree = ast.parse((hermes / filename).read_text())
            node = next(node for node in tree.body if isinstance(node, ast.Assign)
                and any(isinstance(target, ast.Name) and target.id == name for target in node.targets))
            return ast.literal_eval(node.value)
        bridge = (hermes / 'ui26_connections_bridge.py').read_text()
        for key, path, kind in (
                ('connections_bridge_startup', 'gateway/run_startup.py', 'startup'),
                ('connections_bridge_shutdown', 'gateway/run_shutdown.py', 'shutdown')):
            self.assertIn("root / '" + path + "', '" + kind + "'", bridge)
            self.assertEqual(remote.MARKERS[key], (path, constant('ui26_connections_bridge.py', 'MARK')))
        self.assertEqual(remote.MARKERS['memory_prompt'], ('agent/turn_context.py',
            constant('patch_hermes_memory_prompt.py', 'MARK')))
        self.assertIn("root / 'agent/turn_context.py'", (hermes / 'patch_hermes_memory_prompt.py').read_text())
        self.assertEqual(remote.MARKERS['approvals'], ('gateway/platforms/api_server.py',
            constant('patch_hermes_approval.py', 'SESSION_APPROVAL_MARK')))
        self.assertIn("'gateway/platforms/api_server.py': patch_native_session_source", (hermes / 'patch_hermes_approval.py').read_text())
        identity = (hermes / 'ui26_message_identity.py').read_text()
        self.assertIn("api = 'gateway/platforms/api_server.py'", identity)
        self.assertEqual(remote.MARKERS['message_identity'], ('gateway/platforms/api_server.py',
            constant('ui26_message_identity.py', 'MARK')))
        self.assertIn('async def _run_agent(', identity)
        self.assertEqual(remote.MARKERS['api_direct_agent_entry'], ('gateway/platforms/api_server.py', 'async def _run_agent('))
        self.assertIn('request_profile', (hermes / 'patch_hermes_approval.py').read_text())
        self.assertEqual(remote.MARKERS['api_request_profile_argument'], ('gateway/platforms/api_server.py', 'request_profile'))
        self.assertEqual(remote.MARKERS['gateway_canonical_session_profile'], ('gateway/run.py',
            constant('patch_hermes_session_profile.py', 'MARKER')))
        self.assertIn("root / 'gateway/run.py'", (hermes / 'patch_hermes_session_profile.py').read_text())
        routines = constant('ui26_routines_hook.py', '_PATCHES')
        self.assertIn('cron/scheduler_tick.py', routines)
        self.assertIn('observe_tick', routines['cron/scheduler_tick.py'][1][0][1])
        self.assertEqual(remote.MARKERS['routine_hook'], ('cron/scheduler_tick.py', 'observe_tick'))
        native = constant('patch_hermes_orchestration_native.py', 'CHANGES')
        self.assertIn('_mimi_managed', native['tools/delegate_tool.py'][0][1])
        self.assertEqual(remote.MARKERS['native_orchestration'], ('tools/delegate_tool.py', '_mimi_managed'))
        gateway = constant('patch_hermes_orchestration_gateway.py', 'CHANGES')
        for key, path, marker in (
                ('orchestration_startup', 'gateway/run_startup.py', '# mimi-orchestration-gateway-v1'),
                ('orchestration_shutdown', 'gateway/run_shutdown.py', '# mimi-orchestration-gateway-v1'),
                ('orchestration_turn_binding', 'gateway/run_turn_runner.py', 'with gateway_turn(self._runner, ctx, agent):')):
            self.assertIn(marker, gateway[path][0][1])
            self.assertEqual(remote.MARKERS[key], (path, marker))
        # Native web source path/declaration is the pinned public contract cited
        # by the plugin README, not a marker installed by one of our patchers.
        readme = (hermes / 'plugins/mimi_search_strategy/README.md').read_text()
        self.assertIn('/c07501ec411b5364e5b12b7258c25a6a4c758545/tools/web_tools.py', readme)
        self.assertIn('web_search(query, limit)', readme)
        self.assertEqual(remote.MARKERS['native_search'], ('tools/web_tools.py', 'web_search'))
        plugin = (hermes / 'plugins/mimi_orchestration/__init__.py').read_text()
        self.assertIn("toolset='mimi_orchestration'", plugin)
        self.assertIn('mimi_orchestration', remote.TOOLS)



class InspectionFixtureTests(unittest.TestCase):
    def test_full_report_profiles_markers_and_scoped_gaps(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp).resolve()
            root = tmp / '90d1adc-ui26'
            root.mkdir()
            source = root / 'core/assisthub_core/contracts.py'
            source.parent.mkdir(parents=True)
            source.write_text('SCHEMA_VERSION = 41')
            # Independent installer facts, not generated from inspector.MARKERS.
            representative = {
                'gateway/platforms/api_server.py': '# ui26-chat-identity-v1\n# ui26-session-approval-v1\nrequest_profile\nasync def _run_agent(',
                'agent/turn_context.py': '# assisthub-mimi-memory-prompt-v1',
                'gateway/run_startup.py': '# ui26-connections-native-bridge-v1\n# mimi-orchestration-gateway-v1',
                'gateway/run_shutdown.py': '# ui26-connections-native-bridge-v1\n# mimi-orchestration-gateway-v1',
                'gateway/run.py': '# assisthub-canonical-session-profile-v1',
                'gateway/run_turn_runner.py': 'with gateway_turn(self._runner, ctx, agent):',
                'cron/scheduler_tick.py': 'from deploy.hermes.ui26_routines_hook import observe_tick',
                'tools/web_tools.py': 'def web_search(',
                'tools/delegate_tool.py': '_mimi_managed=None',
            }
            for relative, text in representative.items():
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            home = tmp / 'home/hermes/.hermes'
            for profile in remote.PROFILES:
                base = home if profile == 'default' else home / 'profiles' / profile
                base.mkdir(parents=True, exist_ok=True)
                text = 'platforms:\n  api_server:\n    enabled: true\n'
                if profile == 'default':
                    text += '    host: 127.0.0.1\n    port: 8642\n'
                text += 'plugins:\n  enabled:\n  - mimi_memory\n  - mimi_search_strategy\nplatform_toolsets:\n  feishu: [mcp-ai-daily]\n'
                if profile == 'default':
                    text += '  api_server:\n  - mimi_orchestration\n'
                if profile == 'ai-daily':
                    text += '  - malformed-mapping-list-mixture\n'
                (base / 'config.yaml').write_text(text)
                (base / '.env').write_text('API_SERVER_KEY=' + SECRET + profile)
            dbpath = tmp / 'var/lib/assisthub-core/core.db'
            dbpath.parent.mkdir(parents=True)
            with contextlib.closing(sqlite3.connect(dbpath)) as db:
                db.execute('CREATE TABLE schema_meta (key TEXT, value TEXT)')
                db.execute("INSERT INTO schema_meta VALUES ('schema_version','40')")
                db.commit()
            original_read = remote.read
            def guarded_read(path, *args):
                self.assertNotIn(Path(path).name, ('.env', 'mimi-desk.env'))
                self.assertNotEqual(Path(path).suffix, '.key')
                return original_read(path, *args)
            original = remote.under
            def under(path, parents):
                path = Path(path)
                if str(path).startswith(str(tmp)):
                    return original(path, [tmp])
                return original(tmp / str(path).lstrip('/'), [tmp])
            def unit(name):
                value = remote.blank(remote.schema()['units']['core'])
                value.update(active='active', substate='running', uid=os.getuid(), pid=100, diagnostic='OK')
                return value, {'pid': 100}
            calls = []
            def http(port):
                calls.append(port)
                return dict(status=200, diagnostic='OK')
            with contextlib.ExitStack() as stack:
                for name, value in [('read', guarded_read), ('under', under), ('unit', unit), ('source_root', lambda *args: root), ('hermes_source', lambda *args: (root, 'KNOWN_INSTALLATION_CANDIDATE')),
                        ('process_locations', lambda pid: dict(ASSISTHUB_DB_PATH='/var/lib/assisthub-core/core.db', ASSISTHUB_CORE_SOCKET='/run/assisthub-core/core.sock')),
                        ('socket_check', lambda path: True), ('http_check', http), ('uid_readable', lambda *args: False)]:
                    stack.enter_context(patch.object(remote, name, value))
                stack.enter_context(patch.object(remote.os, 'statvfs', return_value=SimpleNamespace(f_bavail=10, f_frsize=4096, f_favail=20)))
                report = remote.inspect()
            remote.validate(report)
            self.assertNotIn(SECRET, json.dumps(report))
            self.assertEqual(report['units']['core']['release_label_revision'], '90d1adc')
            self.assertEqual(report['units']['core']['revision_evidence'], 'RELEASE_LABEL_ONLY_NOT_GIT_TREE')
            self.assertEqual(report['core']['code_schema'], 41)
            self.assertEqual(report['core']['db_schema'], 40)
            self.assertEqual(set(report['markers'].values()), {'PRESENT'})
            self.assertEqual(calls, [8642])
            self.assertEqual(report['native_source_locator'], 'KNOWN_INSTALLATION_CANDIDATE')
            self.assertTrue(report['profiles']['default']['plugins']['mimi_search_strategy'])
            self.assertEqual(report['profiles']['ai-daily']['config_diagnostic'], 'UNSUPPORTED_CONFIG')
            self.assertIsNone(report['profiles']['ai-daily']['plugins']['mimi_search_strategy'])
            self.assertIsNone(report['profiles']['ai-daily']['api_server_toolsets']['mimi_orchestration'])
            self.assertFalse(report['profiles']['default']['api_server_toolsets']['mcp-ai-daily'])
            self.assertTrue(report['profiles']['default']['api_server_toolsets']['mimi_orchestration'])
            self.assertIsNone(report['profiles']['maint']['api_server_toolsets']['mcp-ai-daily'])
            for facts in report['profiles'].values():
                self.assertEqual(facts['runtime_route_auth'], 'UNVERIFIED_SOURCE_ONLY')
                self.assertNotIn('health', facts)
                self.assertNotIn('sessions', facts)
            self.assertNotIn('frugal', report['profiles'])
            self.assertNotIn('school', report['profiles'])



class HTTPTests(unittest.TestCase):
    def test_no_body_read_and_only_loopback_get(self):
        class Response:
            code = 200
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def read(self, *args): raise AssertionError('body read')
        class Opener:
            def open(self, request, timeout):
                self.request = request
                self.timeout = timeout
                return Response()
        opener = Opener()
        result = remote.http_check(8642, opener)
        self.assertEqual(result, {'status': 200, 'diagnostic': 'OK'})
        self.assertEqual(opener.request.full_url, 'http://127.0.0.1:8642/health')
        self.assertEqual(opener.request.method, 'GET')
        self.assertFalse(opener.request.has_header('Authorization'))
        self.assertEqual(opener.request.header_items(), [])
        self.assertNotIn(SECRET, json.dumps(result))
        self.assertEqual(opener.timeout, 2)

    def test_real_fixture_redirect_and_proxy_disabled(self):
        hits = []
        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                hits.append(self.path)
                self.send_response(302)
                self.send_header('Location', 'http://invalid.example/never-follow')
                self.end_headers()
            def log_message(self, *args): pass
        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with patch.dict(os.environ, {'http_proxy': 'http://127.0.0.1:1', 'no_proxy': ''}):
                result = remote.http_check(server.server_port)
            self.assertEqual(result, {'status': 302, 'diagnostic': 'OK'})
            self.assertEqual(hits, ['/health'])
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_failure_is_fixed_scoped_diagnostic(self):
        class Opener:
            def open(self, *args, **kwargs): raise TimeoutError(SECRET)
        self.assertEqual(remote.http_check(8642, Opener()), {'status': None, 'diagnostic': 'TIMEOUT'})


class TransportTests(unittest.TestCase):
    def diagnostic_fixture(self, raw=None, fail=None):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'workflow'
            source.write_text(TARGET)
            env = dict(KEY=SECRET, HOST_KEY=SECRET, RUNNER_TEMP=tmp)
            calls = []
            def runner(argv, **kwargs):
                calls.append(argv)
                if argv[0] == 'ssh-keygen':
                    for name in ('identity', 'known_hosts'):
                        path = next(Path(tmp).glob('mimi-ui-inspect-*')) / name
                        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                    return subprocess.CompletedProcess(argv, 0, b'ignored')
                self.assertEqual(kwargs['payload'], transport.REMOTE.read_bytes())
                self.assertEqual(argv[-1], 'python3 -B -')
                if fail:
                    raise fail
                return subprocess.CompletedProcess(argv, 0, raw if raw is not None else json.dumps(remote.blank()).encode())
            with patch.object(transport, 'stopped', return_value=False):
                result = transport.diagnostic(env, runner=runner, source=source)
            self.assertNotIn('KEY', env)
            self.assertNotIn('HOST_KEY', env)
            self.assertFalse(list(Path(tmp).glob('**/identity')))
            self.assertFalse(list(Path(tmp).glob('**/known_hosts')))
            self.assertNotIn(SECRET, json.dumps(result))
            for summary in Path(tmp).glob('**/summary.json'):
                self.assertNotIn(SECRET, summary.read_text())
            return result, calls

    def test_transport_success_cleanup_and_exact_options(self):
        result, calls = self.diagnostic_fixture()
        self.assertTrue(result['ok'])
        ssh = calls[-1]
        for option in ('StrictHostKeyChecking=yes', 'ForwardAgent=no', 'ClearAllForwardings=yes', 'IdentityAgent=none', 'ControlMaster=no'):
            self.assertIn(option, ssh)
        self.assertEqual(ssh[-2], '192.0.2.10')
        self.assertNotIn('ProxyCommand=none', ssh)

    def test_malicious_stdout_cleanup(self):
        result, _ = self.diagnostic_fixture(raw=(SECRET+'\n{}').encode())
        self.assertEqual(result['code'], 'REPLY_INVALID')
        self.assertIsNone(result['inspection'])

    def test_timeout_and_exception_cleanup(self):
        for error, expected in ((subprocess.TimeoutExpired('ssh', 1, output=SECRET), 'SSH_TIMEOUT'), (RuntimeError(SECRET), 'SSH_FAILED')):
            result, _ = self.diagnostic_fixture(fail=error)
            self.assertEqual(result['code'], expected)

    def test_stop_before_credentials(self):
        env = dict(KEY=SECRET, HOST_KEY=SECRET)
        with patch.object(transport, 'stopped', return_value=True):
            result = transport.diagnostic(env, runner=lambda *a, **k: self.fail('launched'))
        self.assertEqual(result['code'], 'STOP_REQUESTED')
        self.assertNotIn('KEY', env)

    def test_pin_failure_and_cancel_cleanup(self):
        for failure in ('HOST_PIN_INVALID', 'HOST_PIN_TIMEOUT', 'CANCELLED'):
            with tempfile.TemporaryDirectory() as tmp:
                source = Path(tmp) / 'workflow'
                source.write_text(TARGET)
                def runner(*args, **kwargs):
                    if failure == 'HOST_PIN_INVALID':
                        return subprocess.CompletedProcess([], 1, SECRET.encode())
                    if failure == 'HOST_PIN_TIMEOUT':
                        raise subprocess.TimeoutExpired('ssh-keygen', 5, output=SECRET)
                    raise transport.DiagnosticFailure('CANCELLED')
                with patch.object(transport, 'stopped', return_value=False):
                    result = transport.diagnostic(dict(KEY=SECRET, HOST_KEY=SECRET, RUNNER_TEMP=tmp), runner, source)
                self.assertEqual(result['code'], failure)
                self.assertNotIn(SECRET, json.dumps(result))
                self.assertFalse(list(Path(tmp).glob('**/identity')))
                self.assertFalse(list(Path(tmp).glob('**/known_hosts')))

    def test_component_unknown_is_not_transport_failure(self):
        result, _ = self.diagnostic_fixture()
        self.assertTrue(result['ok'])
        self.assertIsNone(result['inspection']['core']['db_schema'])
        self.assertEqual(result['inspection']['core']['db_diagnostic'], 'UNKNOWN')

    def test_target_rejects_expansion_and_ambiguous_literals(self):
        self.assertEqual(transport.configured_target(TARGET), ('192.0.2.10', 'fixture'))
        for target in (TARGET+TARGET, TARGET.replace('192.0.2.10', '$(secret)'), TARGET.replace('fixture', '-root')):
            with self.assertRaises(transport.DiagnosticFailure):
                transport.configured_target(target)

    def test_bounded_process_non_echo_size_and_timeout(self):
        with patch.object(transport, 'stopped', return_value=False):
            with patch.dict(os.environ, {'KEY': SECRET, 'HOST_KEY': SECRET}):
                result = transport.bounded_run([sys.executable, '-B', '-c',
                    'import os,sys;sys.stderr.write("'+SECRET+'");sys.stdout.write(str(os.getenv("KEY")))'])
                self.assertEqual(result.stdout, b'None')
            with self.assertRaises(transport.DiagnosticFailure):
                transport.bounded_run([sys.executable, '-B', '-c', 'print("x"*70000)'])
            with self.assertRaises(subprocess.TimeoutExpired):
                transport.bounded_run([sys.executable, '-B', '-c', 'import time;time.sleep(10)'], timeout=0.1)
            data = b'x' * 50000
            result = transport.bounded_run([sys.executable, '-B', '-c', 'import sys;sys.stdout.buffer.write(sys.stdin.buffer.read())'], payload=data)
            self.assertEqual(result.stdout, data)


class PackageTests(unittest.TestCase):
    def test_syntax_and_workflow_boundary(self):
        for filename in ('mimi-ui-inspect.py', 'mimi-ui-inspect-remote.py'):
            ast.parse((BASE / filename).read_text())
        remote_source = (BASE / 'mimi-ui-inspect-remote.py').read_text()
        for forbidden in ('/api/sessions', '/history', '/health/detailed', 'Authorization', 'API_SERVER_KEY'):
            self.assertNotIn(forbidden, remote_source)
        workflow = (BASE.parents[1] / '.github/workflows/mimi-ui-inspect.yml').read_text()
        for required in ('branches: [ops/mimi-ui-readback-20261104]', 'github.event.repository.private == true',
                         'runs-on: [self-hosted, Linux, X64, assisthub-ci]', 'timeout-minutes: 5',
                         'contents: read', 'persist-credentials: false', 'sparse-checkout:', 'workflow_dispatch:'):
            self.assertIn(required, workflow)
        for forbidden in ('pip install', 'scp ', 'src.tgz', 'deploy/gha/RUN', 'upload-artifact'):
            self.assertNotIn(forbidden, workflow)


if __name__ == '__main__':
    unittest.main()
