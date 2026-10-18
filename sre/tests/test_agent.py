import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'agent'))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'state'))
import daemon  # noqa: E402
import redact  # noqa: E402


class FakeRunner:
    def __init__(self):
        self.calls = []

    def __call__(self, cmd, timeout=60):
        self.calls.append(cmd)
        if cmd[:2] == ['journalctl', '-u']:
            return 0, 'ok line\nleak TOKENVALUE-123456789 here\nanother line\n'
        return 0, 'done'


class FakeNotifier:
    def __init__(self):
        self.sent = []

    def send_markdown(self, text, **kwargs):
        self.sent.append(text)
        return True


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make():
    guard = redact.SecretGuard()
    guard.add_raw('TOKENVALUE-123456789')
    runner, notifier, clock = FakeRunner(), FakeNotifier(), Clock()
    ops = daemon.Ops(runner=runner, notifier=notifier, guard=lambda: guard, clock=clock,
                     state_repo=Path('/nonexistent'))
    return ops, runner, notifier, clock


class AgentOpsTests(unittest.TestCase):
    def test_logs_cover_any_unit_and_secrets_are_masked_inline(self):
        ops, runner, _, _ = make()
        out = ops.handle({'op': 'logs', 'args': {'unit': 'ssh.service', 'minutes': 30}})
        self.assertTrue(out['ok'])
        self.assertNotIn('TOKENVALUE-123456789', json.dumps(out))
        self.assertIn('leak <secret> here', out['result'])
        for unit in ('sing-box.service; rm -rf /', '../x', 'caddy'):
            refused = ops.handle({'op': 'logs', 'args': {'unit': unit}})
            self.assertFalse(refused['ok'], unit)

    def test_unknown_operation_refused(self):
        ops, runner, _, _ = make()
        self.assertFalse(ops.handle({'op': 'shell', 'args': {'cmd': 'id'}})['ok'])
        self.assertFalse(ops.handle({'op': 'restart_service', 'args': {'unit': 'caddy.service'}})['ok'],
                         'write operations only through request_action/confirm_action')
        self.assertEqual(runner.calls, [])

    def test_netlog_report_is_a_bounded_read(self):
        ops, runner, _, _ = make()
        self.assertTrue(ops.handle({'op': 'netlog', 'args': {}})['ok'])
        ops.handle({'op': 'netlog', 'args': {'hours': 9999}})
        ops.handle({'op': 'netlog', 'args': {'hours': 0}})
        self.assertEqual(runner.calls, [['/usr/local/bin/runcaihub-netlog', 'report', '24'],
                                        ['/usr/local/bin/runcaihub-netlog', 'report', '168'],
                                        ['/usr/local/bin/runcaihub-netlog', 'report', '1']])
        self.assertFalse(ops.handle({'op': 'netlog', 'args': {'hours': '24; id'}})['ok'])

    def test_write_needs_the_code_sent_to_the_user_and_the_code_never_reaches_the_agent(self):
        ops, runner, notifier, _ = make()
        req = ops.handle({'op': 'request_action', 'args': {'action': 'restart_service', 'unit': 'caddy.service'}})
        self.assertTrue(req['ok'])
        self.assertEqual(len(notifier.sent), 1)
        code = [w for w in notifier.sent[0].split() if w.isdigit() and len(w) == 6][0]
        self.assertNotIn(code, json.dumps(req))
        pid = req['result']['pending_id']
        wrong = ops.handle({'op': 'confirm_action', 'args': {'pending_id': pid, 'code': '000000' if code != '000000' else '111111'}})
        self.assertFalse(wrong['ok'])
        self.assertEqual(runner.calls, [])
        ok = ops.handle({'op': 'confirm_action', 'args': {'pending_id': pid, 'code': code}})
        self.assertTrue(ok['ok'])
        self.assertIn(['systemctl', 'restart', 'caddy.service'], runner.calls)
        again = ops.handle({'op': 'confirm_action', 'args': {'pending_id': pid, 'code': code}})
        self.assertFalse(again['ok'], 'a code works once')

    def test_codes_expire_and_wrong_guesses_burn_the_request(self):
        ops, runner, notifier, clock = make()
        req = ops.handle({'op': 'request_action', 'args': {'action': 'run_healthcheck'}})
        code = [w for w in notifier.sent[0].split() if w.isdigit() and len(w) == 6][0]
        clock.t += daemon.APPROVAL_SECONDS + 1
        self.assertFalse(ops.handle({'op': 'confirm_action', 'args': {'pending_id': req['result']['pending_id'], 'code': code}})['ok'])
        req = ops.handle({'op': 'request_action', 'args': {'action': 'run_healthcheck'}})
        code = [w for w in notifier.sent[-1].split() if w.isdigit() and len(w) == 6][0]
        pid = req['result']['pending_id']
        for _ in range(daemon.MAX_TRIES):
            ops.handle({'op': 'confirm_action', 'args': {'pending_id': pid, 'code': 'x'}})
        self.assertFalse(ops.handle({'op': 'confirm_action', 'args': {'pending_id': pid, 'code': code}})['ok'])
        self.assertEqual(runner.calls, [])

    def test_request_refuses_unlisted_actions_and_units_and_needs_a_channel(self):
        ops, _, notifier, _ = make()
        for args in ({'action': 'restart_service', 'unit': 'ssh; reboot'}, {'action': 'reboot'},
                     {'action': 'restart_service'}, {'action': 'run_command', 'command': ' '},
                     {'action': 'write_file', 'path': 'rel/x', 'content': 'a'}):
            self.assertFalse(ops.handle({'op': 'request_action', 'args': args})['ok'], args)
        self.assertEqual(notifier.sent, [])
        notifier.send_markdown = lambda text, **kwargs: False
        self.assertFalse(ops.handle({'op': 'request_action', 'args': {'action': 'run_healthcheck'}})['ok'])

    def _approve(self, ops, notifier, args):
        req = ops.handle({'op': 'request_action', 'args': args})
        self.assertTrue(req['ok'], req)
        code = [w for w in notifier.sent[-1].split() if w.isdigit() and len(w) == 6][-1]
        return ops.handle({'op': 'confirm_action', 'args': {'pending_id': req['result']['pending_id'], 'code': code}})

    def test_read_file_reads_anything_and_masks_secrets(self):
        import tempfile
        ops, _, _, _ = make()
        with tempfile.NamedTemporaryFile('w', suffix='.conf', delete=False) as f:
            f.write('a=1\nkey=TOKENVALUE-123456789\nc=3\n')
        out = ops.handle({'op': 'read_file', 'args': {'path': f.name, 'start_line': 2, 'lines': 1}})
        self.assertTrue(out['ok'])
        self.assertIn('key=<secret>', out['result'])
        self.assertNotIn('a=1', out['result'])
        self.assertFalse(ops.handle({'op': 'read_file', 'args': {'path': 'relative'}})['ok'])
        self.assertFalse(ops.handle({'op': 'read_file', 'args': {'path': '/nonexistent/x'}})['ok'])

    def test_inspect_runs_read_only_argv_and_refuses_changes(self):
        ops, runner, _, _ = make()
        for argv in (['ss', '-lntup'], ['systemctl', 'cat', 'ssh.service'], ['ip', 'route'],
                     ['git', '-C', '/srv/x', 'log'], ['find', '/etc', '-name', '*.conf'], ['hostname', '-f']):
            self.assertTrue(ops.handle({'op': 'inspect', 'args': {'argv': argv}})['ok'], argv)
        for argv in (['rm', '-rf', '/'], ['bash', '-c', 'id'], ['systemctl', 'restart', 'caddy.service'],
                     ['ip', 'route', 'del', 'default'], ['find', '/', '-delete'], ['iptables', '-F'],
                     ['journalctl', '--vacuum-size=1M'], ['tail', '-f', '/var/log/syslog'], ['hostname', 'evil'],
                     ['nft', 'flush', 'ruleset'], ['git', '-c', 'core.pager=sh', 'log'], ['crontab', '-r'], 'ls', []):
            self.assertFalse(ops.handle({'op': 'inspect', 'args': {'argv': argv}})['ok'], argv)
        self.assertEqual(len(runner.calls), 6)

    def test_run_command_shows_the_command_with_the_code_and_runs_as_bash(self):
        ops, runner, notifier, _ = make()
        out = self._approve(ops, notifier, {'action': 'run_command', 'command': 'systemctl daemon-reload', 'timeout': 5000})
        self.assertTrue(out['ok'])
        self.assertIn('systemctl daemon-reload', notifier.sent[-1])
        self.assertEqual(runner.calls, [['bash', '-lc', 'systemctl daemon-reload']])

    def test_write_file_sends_a_diff_and_keeps_a_backup(self):
        import tempfile
        ops, _, notifier, _ = make()
        d = Path(tempfile.mkdtemp())
        target = d / 'unit.conf'
        target.write_text('A=1\n')
        daemon.BACKUPS = d / 'backups'
        out = self._approve(ops, notifier, {'action': 'write_file', 'path': str(target), 'content': 'A=2\n'})
        self.assertTrue(out['ok'], out)
        self.assertIn('-A=1', notifier.sent[-1])
        self.assertIn('+A=2', notifier.sent[-1])
        self.assertEqual(target.read_text(), 'A=2\n')
        self.assertEqual([p.read_text() for p in (d / 'backups').iterdir()], ['A=1\n'])


class McpTests(unittest.TestCase):
    def test_tools_forward_to_daemon_and_errors_are_marked(self):
        import mcp_server
        listed = mcp_server.handle_message({'id': 1, 'method': 'tools/list'})['result']['tools']
        self.assertIn('ops_request_action', [t['name'] for t in listed])
        seen = []
        def caller(op, args):
            seen.append((op, args))
            return {'ok': op != 'logs', 'result': 'fine', 'error': 'unit not allowed'}
        ok = mcp_server.handle_message({'id': 2, 'method': 'tools/call', 'params': {'name': 'ops_overview'}}, caller)
        self.assertFalse(ok['result']['isError'])
        bad = mcp_server.handle_message({'id': 3, 'method': 'tools/call',
                                         'params': {'name': 'ops_logs', 'arguments': {'unit': 'x'}}}, caller)
        self.assertTrue(bad['result']['isError'])
        self.assertEqual(seen, [('overview', {}), ('logs', {'unit': 'x'})])
        self.assertIn('error', mcp_server.handle_message({'id': 4, 'method': 'tools/call', 'params': {'name': 'shell'}}))


if __name__ == '__main__':
    unittest.main()
