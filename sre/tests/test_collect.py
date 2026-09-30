import sys
import json
import sqlite3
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
            _, problems = collect.collect_live()
            _, recovered = collect.collect_live()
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


if __name__ == '__main__':
    unittest.main()
