import sys
import json
import sqlite3
import os
import subprocess
import socket
import shutil
import threading
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'state'))
import collect  # noqa: E402
import redact  # noqa: E402
import nodeprobe  # noqa: E402


class ListeningTests(unittest.TestCase):
    def test_ephemeral_udp_is_dropped_and_pids_removed(self):
        ss = ('udp UNCONN 0 0 0.0.0.0:443 0.0.0.0:* users:(("sing-box",pid=1,fd=7))\n'
              'udp UNCONN 0 0 0.0.0.0:41409 0.0.0.0:* users:(("sing-box",pid=1,fd=9))\n'
              'tcp LISTEN 0 4096 *:8445 *:* users:(("sing-box",pid=1,fd=8))\n')
        with mock.patch.object(collect, '_ephemeral', return_value=(32768, 60999)):
            out = collect._norm_ss(ss)
        self.assertIn('0.0.0.0:443', out)
        self.assertIn('*:8445', out)
        self.assertNotIn('41409', out)
        self.assertNotIn('pid=', out)


class PatrolUnitTests(unittest.TestCase):
    def test_failed_units_are_not_duplicated_as_inactive(self):
        states = {
            'assisthub-core.service': ('failed', 'failed'),
            'assisthub-drain.service': ('inactive', 'dead'),
            'hermes-gateway-7944f2ae.service': ('activating', 'start'),
            'unrelated.service': ('failed', 'failed'),
        }

        problems = collect.unit_problems(states)

        self.assertIn('unit failed: assisthub-core.service', problems)
        self.assertIn('unit not active: assisthub-drain.service (inactive)', problems)
        self.assertIn('unit not active: hermes-gateway-7944f2ae.service (activating)', problems)
        self.assertIn('unit failed: unrelated.service', problems)
        self.assertNotIn('unit not active: assisthub-core.service (failed)', problems)

    def test_active_key_services_and_gateway_are_healthy(self):
        states = {
            'assisthub-core.service': ('active', 'running'),
            'assisthub-drain.service': ('active', 'running'),
            'hermes-gateway-random-suffix.service': ('active', 'running'),
        }

        self.assertEqual(collect.unit_problems(states), [])

    def test_gateway_prefix_matches_services_only(self):
        states = {
            'assisthub-core.service': ('active', 'running'),
            'assisthub-drain.service': ('active', 'running'),
            'hermes-gateway-new-suffix.service': ('inactive', 'dead'),
            'hermes-gateway-other-suffix.service': ('failed', 'failed'),
            'hermes-gateway-new-suffix.timer': ('inactive', 'dead'),
            'hermes-worker.service': ('inactive', 'dead'),
            'unrelated.service': ('inactive', 'dead'),
        }
        self.assertCountEqual(collect.unit_problems(states), [
            'unit not active: hermes-gateway-new-suffix.service (inactive)',
            'unit failed: hermes-gateway-other-suffix.service',
        ])

    def test_missing_required_units_are_not_healthy(self):
        self.assertCountEqual(collect.unit_problems({}), [
            'unit not active: assisthub-core.service (not found)',
            'unit not active: assisthub-drain.service (not found)',
            'unit not active: hermes-gateway-*.service (not found)',
        ])


class CoreSchemaTests(unittest.TestCase):
    def test_schema_equal_and_different(self):
        code = 'CONTRACT_VERSION = "1.0"\nSCHEMA_VERSION = 14  # current Core schema\n'
        self.assertIsNone(collect.schema_problem(14, code))
        self.assertEqual(collect.schema_problem(13, code), 'core schema 13 != code 14')

    def test_schema_reader_uses_passed_database_and_contract_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'core.db'
            contracts = Path(tmp) / 'contracts.py'
            with sqlite3.connect(str(db)) as con:
                con.execute('create table schema_meta (key text primary key, value text not null)')
                con.execute("insert into schema_meta values ('sqlite_version', '3.0')")
                con.execute("insert into schema_meta values ('schema_version', '14')")
            contracts.write_text('SCHEMA_VERSION = 14  # parsed from deployed source\n'
                                 'raise RuntimeError("must never import deployed code")\n')

            self.assertIsNone(collect.core_schema_problem(db, contracts))
            contracts.write_text('SCHEMA_VERSION = 15\n')
            self.assertEqual(collect.core_schema_problem(db, contracts), 'core schema 14 != code 15')

    def test_reader_reports_missing_database_without_creating_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'missing.db'
            contracts = Path(tmp) / 'contracts.py'
            contracts.write_text('SCHEMA_VERSION = 15\n')
            problem = collect.core_schema_problem(db, contracts)
            self.assertTrue(problem.startswith('core schema unknown ('), problem)
            self.assertFalse(db.exists())

    def test_reader_reports_unreadable_code_and_missing_or_invalid_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'core.db'
            contracts = Path(tmp) / 'contracts.py'
            with sqlite3.connect(str(db)) as con:
                con.execute('create table schema_meta (key text primary key, value text not null)')
                con.execute("insert into schema_meta values ('schema_version', '15')")
            self.assertEqual(collect.core_schema_problem(db, contracts),
                             'core schema unknown (code version unreadable)')
            contracts.write_text('SCHEMA_VERSION = 15\n')
            with sqlite3.connect(str(db)) as con:
                con.execute("update schema_meta set value='invalid' where key='schema_version'")
            self.assertEqual(collect.core_schema_problem(db, contracts),
                             'core schema unknown (database schema version invalid)')
            with sqlite3.connect(str(db)) as con:
                con.execute("delete from schema_meta where key='schema_version'")
            self.assertEqual(collect.core_schema_problem(db, contracts),
                             'core schema unknown (database schema unreadable)')

    def test_empty_database_error_has_a_reason(self):
        with mock.patch.object(collect.sqlite3, 'connect', side_effect=sqlite3.OperationalError()):
            self.assertEqual(collect.core_schema_problem('unused', 'unused'),
                             'core schema unknown (OperationalError)')

    def test_unreadable_database_or_code_version_is_unknown(self):
        self.assertEqual(collect.schema_problem(None, 'SCHEMA_VERSION = 14'),
                         'core schema unknown (database schema unreadable)')
        self.assertEqual(collect.schema_problem(14, None),
                         'core schema unknown (code version unreadable)')
        self.assertEqual(collect.schema_problem(14, 'CONTRACT_VERSION = "1.0"'),
                         'core schema unknown (SCHEMA_VERSION not found)')


class QuickCheckTests(unittest.TestCase):
    def test_ok_runs_read_only_pragma_and_is_stored(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'core.db'
            state = Path(tmp) / 'quick_check.json'
            with sqlite3.connect(str(db)) as con:
                con.execute('create table sample (value text)')

            problems = collect.quick_check_problems(db_path=db, state_path=state, now=100,
                                                    check_fn=collect.run_quick_check)

            self.assertEqual(problems, [])
            self.assertEqual(json.loads(state.read_text())['result'], 'ok')

    def test_non_ok_result_reports_only_its_first_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            checker = mock.Mock(return_value='database page 1 is malformed\nsecond issue')
            problems = collect.quick_check_problems(db_path='unused', state_path=Path(tmp) / 'state.json',
                                                    now=100, check_fn=checker)
        self.assertEqual(problems, ['core quick_check: database page 1 is malformed'])

    def test_non_ok_result_is_reused_until_hourly_recheck_recovers(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'state.json'
            checker = mock.Mock(side_effect=['page 1 malformed\npage 2 malformed', 'ok'])
            expected = ['core quick_check: page 1 malformed']
            self.assertEqual(collect.quick_check_problems(state_path=state, now=100,
                                                         check_fn=checker), expected)
            self.assertEqual(collect.quick_check_problems(state_path=state, now=3699,
                                                         check_fn=checker), expected)
            self.assertEqual(checker.call_count, 1)
            self.assertEqual(collect.quick_check_problems(state_path=state, now=3700,
                                                         check_fn=checker), [])
            self.assertEqual(checker.call_count, 2)

    def test_successful_result_is_throttled_for_sixty_minutes(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'state.json'
            checker = mock.Mock(return_value='ok')

            collect.quick_check_problems(state_path=state, now=1000, check_fn=checker)
            collect.quick_check_problems(state_path=state, now=4599, check_fn=checker)
            self.assertEqual(checker.call_count, 1)
            collect.quick_check_problems(state_path=state, now=4600, check_fn=checker)

        self.assertEqual(checker.call_count, 2)

    def test_three_consecutive_errors_raise_problem_and_retry_each_minute(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'state.json'
            checker = mock.Mock(side_effect=sqlite3.OperationalError('database is locked'))

            first = collect.quick_check_problems(state_path=state, now=100, check_fn=checker)
            second = collect.quick_check_problems(state_path=state, now=160, check_fn=checker)
            third = collect.quick_check_problems(state_path=state, now=220, check_fn=checker)

        self.assertEqual(first, [])
        self.assertEqual(second, [])
        self.assertEqual(third, ['core quick_check failed: database is locked'])
        self.assertEqual(checker.call_count, 3)

    def test_success_after_errors_clears_alert_and_restarts_hourly_throttle(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'state.json'
            error = sqlite3.OperationalError('database is locked')
            checker = mock.Mock(side_effect=[error, error, error, 'ok'])
            for now in (100, 160, 220):
                collect.quick_check_problems(state_path=state, now=now, check_fn=checker)
            self.assertEqual(collect.quick_check_problems(state_path=state, now=280,
                                                         check_fn=checker), [])
            self.assertEqual(collect.quick_check_problems(state_path=state, now=340,
                                                         check_fn=checker), [])
            self.assertEqual(checker.call_count, 4)
            saved = json.loads(state.read_text())
            self.assertEqual(saved['consecutive_errors'], 0)
            self.assertEqual(saved['last_run'], 280)
            self.assertNotIn('last_error', saved)

    def test_success_breaks_error_streak(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'state.json'
            error = sqlite3.OperationalError('database is locked')
            checker = mock.Mock(side_effect=[error, error, 'ok', error, error, error])
            for now in (100, 160, 220, 3820, 3880):
                self.assertEqual(collect.quick_check_problems(state_path=state, now=now,
                                                             check_fn=checker), [])
            self.assertEqual(collect.quick_check_problems(state_path=state, now=3940,
                                                         check_fn=checker),
                             ['core quick_check failed: database is locked'])

    def test_check_error_preserves_previous_integrity_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'state.json'
            checker = mock.Mock(side_effect=['malformed page', sqlite3.OperationalError('locked')])
            collect.quick_check_problems(state_path=state, now=100, check_fn=checker)
            self.assertEqual(collect.quick_check_problems(state_path=state, now=3700,
                                                         check_fn=checker),
                             ['core quick_check: malformed page'])

    def test_empty_error_message_retries_without_crashing(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / 'state.json'
            checker = mock.Mock(side_effect=sqlite3.OperationalError())
            for now in (100, 160):
                self.assertEqual(collect.quick_check_problems(state_path=state, now=now,
                                                             check_fn=checker), [])
            self.assertEqual(collect.quick_check_problems(state_path=state, now=220,
                                                         check_fn=checker),
                             ['core quick_check failed: OperationalError'])

    def test_read_only_check_does_not_create_missing_database(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'missing.db'
            with self.assertRaises(sqlite3.OperationalError):
                collect.run_quick_check(db)
            self.assertFalse(db.exists())

    def test_readers_use_read_only_uri_and_close_connections(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / 'core #1?.db'
            for reader, rows in ((collect.run_quick_check, [('ok',)]),
                                 (collect.core_schema_problem, ('15',))):
                with self.subTest(reader=reader.__name__):
                    con = mock.Mock()
                    con.execute.return_value.fetchall.return_value = rows
                    con.execute.return_value.fetchone.return_value = rows
                    with mock.patch.object(collect.sqlite3, 'connect', return_value=con) as connect:
                        with mock.patch.object(collect, 'read', return_value='SCHEMA_VERSION = 15'):
                            reader(db)
                    connect.assert_called_once_with(db.resolve().as_uri() + '?mode=ro',
                                                    uri=True, timeout=5)
                    con.close.assert_called_once_with()


class LivePatrolTests(unittest.TestCase):
    def test_all_checks_feed_existing_problems_list_and_recover(self):
        healthy = {'assisthub-core.service': ('active', 'running'),
                   'assisthub-drain.service': ('active', 'running'),
                   'hermes-gateway-new.service': ('active', 'running')}
        inactive = dict(healthy, **{'assisthub-drain.service': ('inactive', 'dead')})
        with mock.patch.object(collect, 'read', return_value='0 0 0'), \
                mock.patch.object(collect, 'run', return_value='Result=success'), \
                mock.patch.object(collect, 'unit_states', side_effect=[inactive, healthy]), \
                mock.patch.object(collect, 'core_health', return_value=[]), \
                mock.patch.object(collect, 'core_schema_problem',
                                  side_effect=['core schema 14 != code 15', None]), \
                mock.patch.object(collect, 'quick_check_problems',
                                  side_effect=[['core quick_check: malformed page'], []]), \
                mock.patch.object(collect, 'singbox_counts', return_value=({}, {})), \
                mock.patch.object(collect, 'cert_expiry', return_value=''):
            files, problems = collect.collect_live()
            _, recovered = collect.collect_live()
        receipt = json.loads(files['live/core-tools.json'])
        self.assertEqual(receipt['live_core']['surface'], 'live_core')
        self.assertEqual(receipt['native_session']['status'], 'unknown')
        self.assertEqual(problems, sorted([
            'unit not active: assisthub-drain.service (inactive)',
            'core schema 14 != code 15',
            'core quick_check: malformed page',
        ]))
        self.assertEqual(recovered, [])


class ProbeConfigTests(unittest.TestCase):
    def test_share_links_become_one_listener_and_route_per_node(self):
        import base64
        links = '\n'.join([
            'vless://11111111-1111-4111-8111-111111111111@1.2.3.4:8445?encryption=none&security=reality'
            '&sni=www.microsoft.com&fp=chrome&pbk=PUBKEY&sid=ab&type=tcp&flow=xtls-rprx-vision#HK-REALITY-V4',
            'hysteria2://pw%2Fx@h.example:443/?sni=h.example#HK-HY2',
            'ss://' + base64.b64encode(b'2022-blake3-aes-256-gcm:KEY').decode() + '@1.2.3.4:8444#KR-AI'])
        cfg, names = nodeprobe.client_config(base64.b64encode(links.encode()).decode())
        self.assertEqual(names, ['HK-REALITY-V4', 'HK-HY2', 'KR-AI'])
        vless, hy2, ss = cfg['outbounds'][:3]
        self.assertEqual(vless['tls']['reality'], {'enabled': True, 'public_key': 'PUBKEY', 'short_id': 'ab'})
        self.assertEqual(hy2['password'], 'pw/x')
        self.assertEqual((ss['method'], ss['password']), ('2022-blake3-aes-256-gcm', 'KEY'))
        self.assertEqual([r['outbound'] for r in cfg['route']['rules']], names)
        self.assertNotIn('obfs', hy2)

    def test_hy2_salamander_obfs_is_passed_to_client(self):
        import base64
        link = 'hysteria2://pw@h.example:443/?sni=h.example&obfs=salamander&obfs-password=OB%2FFS#HK-HY2'
        cfg, _ = nodeprobe.client_config(base64.b64encode(link.encode()).decode())
        self.assertEqual(cfg['outbounds'][0]['obfs'], {'type': 'salamander', 'password': 'OB/FS'})


class ChatMirrorTests(unittest.TestCase):
    def _home(self, tmp):
        import json, sqlite3
        home = Path(tmp)
        con = sqlite3.connect(str(home / 'state.db'))
        con.execute('create table sessions (id text, source text, started_at real, title text, model text)')
        con.execute('create table messages (id integer primary key, session_id text, role text, content text, '
                    'tool_calls text, tool_name text, timestamp real, active integer, compacted integer, display_kind text)')
        con.execute("insert into sessions values ('20260925_230953_428afc', 'feishu', 1790349000, '早安', 'deepseek')")
        calls = json.dumps([{'id': 'c1', 'type': 'function', 'function': {'name': 'calendar', 'arguments': '{"day": "today"}'}}])
        rows = [('user', '早上好', None, None, 1, 0, None),
                ('assistant', '', calls, None, 1, 0, None),
                ('tool', '今天没有安排 pw rawpassword-0123456789', None, 'calendar', 1, 0, None),
                ('assistant', '今天是空的哦', None, None, 1, 0, None),
                ('user', '旧的一句', None, None, 0, 1, None)]
        for i, (role, content, tc, tn, active, compacted, kind) in enumerate(rows):
            con.execute('insert into messages (session_id, role, content, tool_calls, tool_name, timestamp, active, compacted, display_kind) '
                        'values (?,?,?,?,?,?,?,?,?)', ('20260925_230953_428afc', role, content, tc, tn, 1790349000 + i, active, compacted, kind))
        con.commit(); con.close()
        (home / 'memories').mkdir()
        (home / 'memories' / 'USER.md').write_text('润喜欢短回复\n')
        (home / 'memories' / 'USER.md.lock').write_text('')
        (home / 'persona_state').mkdir()
        (home / 'persona_state' / 'abc.json').write_text('{"mood": "calm"}')
        return home

    def test_each_session_becomes_one_readable_file_with_tools_and_secrets_scrubbed(self):
        import tempfile
        guard = redact.SecretGuard()
        guard.add_raw('rawpassword-0123456789')
        with tempfile.TemporaryDirectory() as tmp:
            files = collect.collect_chats({'default': self._home(tmp)}, guard)
        self.assertEqual(sorted(files), ['chats/default/memories/USER.md',
                                         'chats/default/persona_state/abc.json',
                                         'chats/default/sessions/20260925_230953_428afc.md'])
        md = files['chats/default/sessions/20260925_230953_428afc.md']
        for want in ('feishu', '早安', '早上好', 'calendar', '{"day": "today"}', '今天没有安排', '今天是空的哦', '旧的一句', '已压缩'):
            self.assertIn(want, md)
        self.assertLess(md.index('早上好'), md.index('今天是空的哦'))
        self.assertNotIn('rawpassword-0123456789', md)
        self.assertEqual(files['chats/default/memories/USER.md'], '润喜欢短回复\n')

    def test_missing_or_unreadable_database_is_skipped(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(collect.collect_chats({'x': Path(tmp)}, redact.SecretGuard()), {})


class ObservationGapTests(unittest.TestCase):
    """C2: unmanaged files are visible, missing observations never read as ok, no secret values."""

    def test_mcp_env_files_contribute_names_only_and_each_file_is_visible(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, 'core.env').write_text('# c\nASSISTHUB_CORE_SOCKET=/run/x.sock\nexport API_TOKEN=s3cr3t-value-xyz\n')
            Path(tmp, 'unmanaged.env').write_text('OTHER_KEY=hunter2-long-value\n')
            files = collect.env_name_files(tmp + '/*.env')
        self.assertEqual(files['secrets/env-names/%s_core.env.txt' % tmp.strip('/').replace('/', '_')],
                         'ASSISTHUB_CORE_SOCKET\nAPI_TOKEN\n')
        self.assertIn('secrets/env-names/%s_unmanaged.env.txt' % tmp.strip('/').replace('/', '_'), files)
        text = ''.join(files.values())
        for value in ('/run/x.sock', 's3cr3t-value-xyz', 'hunter2-long-value'):
            self.assertNotIn(value, text)

    def test_missing_mcp_env_dir_is_reported_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = collect.env_name_files(tmp + '/nope/*.env')
        self.assertEqual(list(files.values()), ['(missing: no file matches %s/nope/*.env)\n' % tmp])

    def test_runtime_json_keys_only(self):
        text = json.dumps({'gateway': {'token': 'tok-abcdef-123456', 'port': 8080},
                           'courses': [{'code': 'FIT1045', 'enabled': True}], 'mode': 'live'})
        out = collect.key_structure(text)
        self.assertEqual(out, 'courses\ncourses[]\ncourses[].code\ncourses[].enabled\ngateway\ngateway.port\n'
                              'gateway.token\nmode\n')
        for value in ('tok-abcdef-123456', '8080', 'FIT1045', 'live'):
            self.assertNotIn(value, out)
        self.assertEqual(collect.key_structure(None), '(missing)\n')
        self.assertEqual(collect.key_structure('not json'), '(unknown: not valid JSON)\n')

    def test_p34_pointer_target_or_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp, 'releases', 'abc')
            target.mkdir(parents=True)
            link = Path(tmp, 'p34-code')
            link.symlink_to(target)
            self.assertEqual(collect.link_target(str(link)), '%s -> %s' % (link, target))
            self.assertEqual(collect.link_target(str(target)), '%s (not a link)' % target)
            self.assertEqual(collect.link_target(tmp + '/gone'), '%s/gone (missing)' % tmp)

    def test_hermes_patch_markers_are_marker_only_never_ok(self):
        markers = (('assisthub-native-stop-v3', ('gateway/run_inbound.py',)),
                   ('assisthub-canonical-session-profile-v1', ('gateway/run.py',)),
                   ('assisthub-core-readonly-acl-v1', ('hermes_constants.py',)))
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, 'gateway').mkdir()
            # Marker present but the patched code around it is gone: still only marker_only.
            Path(tmp, 'gateway', 'run_inbound.py').write_text('# assisthub-native-stop-v3\n')
            Path(tmp, 'gateway', 'run.py').write_text('def handle():\n    pass\n')
            out = collect.hermes_patch_markers(tmp, markers)
        rows = {tuple(line.split()[:2]): line.split()[2] for line in out.splitlines() if not line.startswith('#')}
        self.assertEqual(rows, {('assisthub-native-stop-v3', 'gateway/run_inbound.py'): 'marker_only',
                                ('assisthub-canonical-session-profile-v1', 'gateway/run.py'): 'absent',
                                ('assisthub-core-readonly-acl-v1', 'hermes_constants.py'): 'unknown'})
        self.assertIn('does not prove', out)
        self.assertNotIn(' ok', out)

    def test_known_markers_cover_every_patch_script(self):
        markers = {m for m, _ in collect.HERMES_PATCH_MARKERS}
        self.assertEqual(markers, {'assisthub-delegation-allowlist-v1', 'assisthub-delegation-lazy-scope-v2',
                                   'assisthub-native-stop-v3', 'assisthub-canonical-session-profile-v1',
                                   'assisthub-core-readonly-acl-v1'})
        repo = Path(__file__).resolve().parents[2] / 'deploy' / 'hermes'
        for marker, _ in collect.HERMES_PATCH_MARKERS:
            self.assertTrue(any(marker in p.read_text() for p in repo.glob('patch_hermes_*.py')), marker)

    def test_declared_and_actual_core_tools_difference_is_detected(self):
        init = ('ALLOWED_TOOLS = frozenset({"get_brief", "get_tasks"})\n'
                'EXPOSED_TOOLS = ("get_brief",)\n')
        declared, why = collect.declared_core_tools(init)
        self.assertEqual((declared, why), ({'get_brief', 'get_tasks'}, None))
        out = collect.tool_surface_report(declared, why, ['get_brief', 'find_ebooks'], None)
        self.assertIn('offline_fixture verdict: DIFFERENT', out)
        self.assertIn('verdict: unknown', out)
        self.assertIn('only code_declared in offline_fixture: get_tasks', out)
        self.assertIn('only offline_fixture: find_ebooks', out)
        same = collect.tool_surface_report({'get_brief'}, None, ['get_brief'], None)
        self.assertIn('offline_fixture verdict: same', same)
        self.assertIn('verdict: unknown', same)

    def test_unobservable_tool_surface_is_unknown(self):
        declared, why = collect.declared_core_tools(None)
        self.assertIsNone(declared)
        declared2, why2 = collect.declared_core_tools('EXPOSED_TOOLS = ("get_brief",)\n')
        self.assertIsNone(declared2)
        out = collect.tool_surface_report(declared2, why2, None, 'tools/list failed')
        self.assertIn('verdict: unknown', out)
        self.assertIn('tools/list failed', out)
        self.assertNotIn('same', out)

    def test_tools_list_reads_the_deployed_server_without_core(self):
        core = Path(__file__).resolve().parents[2] / 'core'
        names, why = collect.core_tools_list(str(core), sys.executable)
        self.assertIsNone(why)
        self.assertIn('get_brief', names)
        names, why = collect.core_tools_list('/nonexistent/core', sys.executable)
        self.assertIsNone(names)
        self.assertTrue(why)

    def test_collect_state_renders_absent_observations_as_missing(self):
        with mock.patch.object(collect, 'run', return_value=''), \
                mock.patch.object(collect, 'MCP_ENV_GLOB', '/nonexistent/assisthub-mcp/*.env'), \
                mock.patch.object(collect, 'SCHOOL_RUNTIME', '/nonexistent/runtime.json'), \
                mock.patch.object(collect, 'P34_CODE', '/nonexistent/p34-code'), \
                mock.patch.object(collect, 'HERMES_AGENT_ROOT', '/nonexistent/hermes-agent'), \
                mock.patch.object(collect, 'CORE_CODE_ROOT', '/nonexistent/core'):
            s = collect.collect_state(b'salt')
        self.assertIn('/nonexistent/p34-code (missing)', s['deploy/releases.txt'])
        self.assertEqual(s['apps/school/runtime-keys.txt'], '(missing)\n')
        self.assertIn('(missing: no file matches', s['secrets/env-names/nonexistent_assisthub-mcp.txt'])
        self.assertIn('verdict: unknown', s['deploy/core-tools.txt'])
        self.assertIn('live/core-tools.json', s['deploy/core-tools.txt'])
        self.assertNotIn('observed_at', s['deploy/core-tools.txt'])
        statuses = {line.split()[2] for line in s['deploy/hermes-patches.txt'].splitlines()
                    if not line.startswith('#')}
        self.assertEqual(statuses, {'unknown'})



class SurfaceProbeTests(unittest.TestCase):
    def test_fixture_surface_is_not_live(self):
        out = collect.tool_surface_report({'get_brief', 'search_moodle'}, None,
                                          ['get_brief'], None)
        self.assertIn('declared (code_declared):', out)
        self.assertIn('actual (offline_fixture):', out)
        self.assertIn('live_core: unknown', out)
        self.assertIn('native_session: unknown', out)
        self.assertIn('verdict: unknown', out)
        self.assertNotIn('only live_core:', out)

    def test_unavailable_live_surface_is_unknown(self):
        core = str(Path(__file__).resolve().parents[2] / 'core')
        absent = collect.live_core_probe(core)
        self.assertEqual(absent['status'], 'unknown')
        self.assertEqual(absent['reason'], 'socket_not_configured')
        self.assertIsNone(absent['tools'])
        failures = [(PermissionError('SECRET'), 'permission_denied'),
                    (subprocess.TimeoutExpired('SECRET', 1), 'timeout'),
                    (OSError('SECRET'), 'probe_failed: OSError')]
        for exc, reason in failures:
            with self.subTest(reason=reason), mock.patch.object(collect.subprocess, 'run', side_effect=exc):
                receipt = collect.live_core_probe(core, '/fixture/socket')
                self.assertEqual(receipt['surface'], 'live_core')
                self.assertEqual(receipt['status'], 'unknown')
                self.assertIsNone(receipt['tools'])
                self.assertEqual(receipt['reason'], reason)
                self.assertNotIn('SECRET', json.dumps(receipt))
                out = collect.tool_surface_report({'get_brief'}, None, ['get_brief'], None,
                                                  live=receipt)
                self.assertIn('verdict: unknown', out)
                self.assertNotIn('only live_core:', out)

    def test_live_probe_environment_and_uid_are_explicit(self):
        result = {'tools': ['get_brief'], 'uid': 123, 'moodle_tools_granted': False}
        completed = subprocess.CompletedProcess([], 0, json.dumps(result), '')
        with mock.patch.dict(os.environ, {'ASSISTHUB_MCP_FIXTURES': '/SECRET', 'ASSISTHUB_MCP_BINDING_REF': 'ambient-secret'}), \
                mock.patch.object(collect.subprocess, 'run', return_value=completed) as runner:
            receipt = collect.live_core_probe('/core', '/socket', user='hermes')
        args, kwargs = runner.call_args
        self.assertEqual(args[0][:4], ['runuser', '-u', 'hermes', '--'])
        self.assertNotIn('ASSISTHUB_MCP_FIXTURES', kwargs['env'])
        self.assertNotIn('ASSISTHUB_MCP_BINDING_REF', kwargs['env'])
        self.assertEqual(kwargs['env']['ASSISTHUB_CORE_SOCKET'], '/socket')
        self.assertEqual(kwargs['stdin'], subprocess.DEVNULL)
        self.assertEqual(receipt['uid'], 123)
        self.assertEqual(receipt['moodle_tools_granted'], False)
        self.assertEqual(receipt['status'], 'ok')
        self.assertIn('observed_at', receipt)

    def test_runuser_resolves_from_trusted_sbin_without_inherited_path(self):
        # Ubuntu installs runuser in /usr/sbin. Model that filesystem while
        # exercising the actual executable lookup against the wrapper's env.
        completed = subprocess.CompletedProcess([], 0, json.dumps({
            'tools': ['get_brief'], 'uid': 123, 'moodle_tools_granted': False}), '')
        def launch(command, **kwargs):
            with mock.patch.object(os.path, 'exists', side_effect=lambda p: p == '/usr/sbin/runuser'), \
                    mock.patch.object(os, 'access', side_effect=lambda p, mode: p == '/usr/sbin/runuser'), \
                    mock.patch.object(os.path, 'isdir', return_value=False):
                executable = shutil.which(command[0], path=kwargs['env']['PATH'])
            if executable is None:
                raise FileNotFoundError(command[0])
            self.assertEqual(executable, '/usr/sbin/runuser')
            self.assertTrue(set(kwargs['env']['PATH'].split(':')) <=
                            {'/usr/bin', '/bin', '/usr/sbin', '/sbin'})
            self.assertNotIn('SECRET_TOKEN', kwargs['env'])
            return completed
        with mock.patch.dict(os.environ, {'PATH': '/untrusted/bin', 'SECRET_TOKEN': 'SECRET'}), \
                mock.patch.object(collect.subprocess, 'run', side_effect=launch):
            receipt = collect.live_core_probe('/core', '/socket', user='hermes')
        self.assertEqual(receipt['status'], 'ok', receipt)
        self.assertEqual(receipt['uid'], 123)

    def test_live_probe_rejects_malformed_and_failed_results(self):
        for completed in (subprocess.CompletedProcess([], 1, '{"tools": []}', 'SECRET'),
                          subprocess.CompletedProcess([], 0, '{}', ''),
                          subprocess.CompletedProcess([], 0, 'not json', ''),
                          subprocess.CompletedProcess([], 0, '{"tools": [], "uid": 1, "moodle_tools_granted": null}', '')):
            with mock.patch.object(collect.subprocess, 'run', return_value=completed):
                receipt = collect.live_core_probe('/core', '/socket')
                self.assertEqual(receipt['status'], 'unknown')
                self.assertIsNone(receipt['tools'])
                self.assertNotIn('SECRET', json.dumps(receipt))

    def test_missing_socket_is_unknown_through_real_subprocess(self):
        core = str(Path(__file__).resolve().parents[2] / 'core')
        with tempfile.TemporaryDirectory() as tmp:
            receipt = collect.live_core_probe(core, str(Path(tmp, 'missing.sock')), python=sys.executable)
        self.assertEqual(receipt['status'], 'unknown')
        self.assertEqual(receipt['reason'], 'socket_unavailable')
        self.assertIsNone(receipt['tools'])
        self.assertEqual(receipt['uid'], os.getuid())

    def test_offline_report_remains_stable_for_configuration_mirror(self):
        first = collect.tool_surface_report({'get_brief'}, None, ['get_brief'], None,
                                            include_receipts=False)
        second = collect.tool_surface_report({'get_brief'}, None, ['get_brief'], None,
                                             include_receipts=False)
        self.assertEqual(first, second)
        self.assertNotIn('observed_at', first)
        self.assertIn('verdict: unknown', first)

    def test_readonly_socket_probe_keeps_dynamic_moodle_gate(self):
        # Dedicated discovery protocol fixture, not production/native-session proof.
        core = str(Path(__file__).resolve().parents[2] / 'core')
        cases = {
            'granted_without_moodle': (['get_brief'], ['get_brief']),
            'granted_with_moodle': (['get_brief', 'search_moodle'], ['search_moodle', 'get_brief']),
            'empty_or_unauthorized': ([], []),
            'unobservable': (None,),
            'unreachable': ('disconnect',),
            'gate_failed': (['get_brief', 'search_moodle'], 'disconnect'),
            'gate_changed': (['get_brief', 'search_moodle'], ['get_brief']),
            'core_error': ('error',),
            'malformed_names': (['get_brief', 1],),
        }
        for case, replies in cases.items():
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp:
                path = str(Path(tmp, 'core.sock'))
                requests, errors = [], []
                server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                server.bind(path)
                server.listen()
                server.settimeout(5)
                def serve():
                    try:
                        for reply in replies:
                            conn, _ = server.accept()
                            with conn, conn.makefile('rb') as stream:
                                req = json.loads(stream.readline())
                                requests.append(req)
                                if reply == 'disconnect':
                                    continue
                                response = {'v': '1', 'id': req['id'], 'ok': reply != 'error',
                                            'result': None if reply == 'error' else reply,
                                            'error': {'code': 'INTERNAL', 'message': 'SECRET'} if reply == 'error' else None}
                                conn.sendall((json.dumps(response) + '\n').encode())
                    except Exception as exc:
                        errors.append(exc)
                    finally:
                        server.close()
                worker = threading.Thread(target=serve)
                worker.start()
                try:
                    receipt = collect.live_core_probe(core, path, python=sys.executable, timeout=5,
                                                      binding_ref='private-fixture-ref')
                finally:
                    worker.join(6)
                self.assertFalse(worker.is_alive())
                self.assertFalse(errors, errors)
                self.assertEqual(len(requests), len(replies))
                self.assertTrue(all(req['op'] == 'tool_discovery' and req['args'] ==
                                    {'binding_ref': 'private-fixture-ref'} for req in requests))
                self.assertNotIn('private-fixture-ref', json.dumps(receipt))
                self.assertNotIn('SECRET', json.dumps(receipt))
                if case.startswith('granted'):
                    self.assertEqual(receipt['status'], 'ok', receipt)
                    self.assertEqual(receipt['uid'], os.getuid())
                    self.assertEqual(set(receipt['tools']), set(replies[0]))
                    self.assertEqual(receipt['moodle_tools_granted'], case == 'granted_with_moodle')
                    self.assertNotIn('moodle_gateway', receipt)  # configuration was not observed
                else:
                    self.assertEqual(receipt['status'], 'unknown', receipt)
                    self.assertIsNone(receipt['tools'])
                    self.assertEqual(receipt['reason'],
                                     'socket_unavailable' if case in ('unreachable', 'gate_failed') else
                                     'core_error' if case == 'core_error' else
                                     'empty_or_unauthorized_catalog' if case == 'empty_or_unauthorized' else
                                     'discovery_unobservable_or_changed')
                    if case == 'empty_or_unauthorized':
                        self.assertNotIn('moodle_tools_granted', receipt)
                        out = collect.tool_surface_report({'get_brief'}, None, ['get_brief'], None,
                                                          live=receipt)
                        self.assertIn('live_core: unknown (empty_or_unauthorized_catalog)', out)
                        self.assertIn('verdict: unknown', out)
                        self.assertNotIn('DIFFERENT', out)
                        self.assertNotIn('only code_declared in live_core:', out)

    def test_current_binding_and_configuration_through_real_core_socket(self):
        core = Path(__file__).resolve().parents[2] / 'core'
        with mock.patch.object(sys, 'path', [str(core), str(core / 'tests')] + sys.path):
            from assisthub_core.server import CoreServer, _RequestHandler
            from authority_fixture import trusted_tools
        with tempfile.TemporaryDirectory() as tmp:
            host = CoreServer(Path(tmp, 'core.db'), Path(tmp, 'blobs'), Path(tmp, 'core.sock'))
            binding = trusted_tools(['get_brief', 'search_moodle'])
            host.tool_authority = binding['authority']
            ref = binding['binding_ref']
            requests = []
            original = _RequestHandler._call_op
            def record(handler, op, args):
                requests.append((op, args))
                return original(handler, op, args)
            host.start()
            try:
                with mock.patch.object(_RequestHandler, '_call_op', record):
                    def probe(reference):
                        return collect.live_core_probe(str(core), host.socket_path, python=sys.executable,
                                                       timeout=5, binding_ref=reference)
                    # Permission alone cannot bypass the unconfigured Moodle gate.
                    disabled = probe(ref)
                    self.assertEqual(disabled['tools'], ['get_brief'], disabled)
                    self.assertFalse(disabled['moodle_tools_granted'])
                    host.moodle_gateway = object()  # configuration presence only; never invoked
                    enabled = probe(ref)
                    self.assertEqual(enabled['tools'], ['get_brief', 'search_moodle'], enabled)
                    self.assertTrue(enabled['moodle_tools_granted'])
                    # Configured does not mean granted, including missing/revoked refs.
                    restricted = trusted_tools(['get_brief'])
                    host.tool_authority = restricted['authority']
                    self.assertEqual(probe(restricted['binding_ref'])['tools'], ['get_brief'])
                    host.tool_authority = binding['authority']
                    missing = probe(None)
                    host.tool_authority.revoke(ref)
                    revoked = probe(ref)
                    for receipt in (missing, revoked):
                        self.assertEqual(receipt['status'], 'unknown', receipt)
                        self.assertIsNone(receipt['tools'])
                        self.assertEqual(receipt['reason'], 'empty_or_unauthorized_catalog')
                        self.assertNotIn('moodle_tools_granted', receipt)
                        out = collect.tool_surface_report({'get_brief', 'search_moodle'}, None,
                                                          ['get_brief', 'search_moodle'], None, live=receipt)
                        self.assertIn('live_core: unknown (empty_or_unauthorized_catalog)', out)
                        self.assertIn('verdict: unknown', out)
                        self.assertNotIn('DIFFERENT', out)
                        self.assertNotIn('only code_declared in live_core:', out)
                self.assertEqual(len(requests), 10)
                self.assertTrue(all(op == 'tool_discovery' and set(args) == {'binding_ref'}
                                    for op, args in requests))
            finally:
                host.moodle_gateway = None
                host.stop()


if __name__ == '__main__':
    unittest.main()
