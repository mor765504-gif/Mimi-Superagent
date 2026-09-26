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

    def send(self, text):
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
    def test_logs_are_limited_to_allowed_units_and_secret_lines_withheld(self):
        ops, runner, _, _ = make()
        out = ops.handle({'op': 'logs', 'args': {'unit': 'sing-box.service', 'minutes': 30}})
        self.assertTrue(out['ok'])
        self.assertNotIn('TOKENVALUE-123456789', json.dumps(out))
        self.assertIn('withheld', out['result'])
        for unit in ('ssh.service', 'networking.service', 'sing-box.service; rm -rf /', '../x'):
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
        for args in ({'action': 'restart_service', 'unit': 'ssh.service'},
                     {'action': 'reboot'}, {'action': 'restart_service'}):
            self.assertFalse(ops.handle({'op': 'request_action', 'args': args})['ok'], args)
        self.assertEqual(notifier.sent, [])
        notifier.send = lambda text: False
        self.assertFalse(ops.handle({'op': 'request_action', 'args': {'action': 'run_healthcheck'}})['ok'])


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
