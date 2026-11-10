"""Actual WeCom brief payload bytes and isolated installed consumer."""
import json
from pathlib import Path
import subprocess
import sys
import time
import unittest

from deploy.mimi_cli.payload import payload
from deploy.mimi_cli.tests import test_public_extract as fixtures

REPO = fixtures.REPO


class WecomBriefPayloadTests(unittest.TestCase):
    setUp = fixtures.PublicExtractTests.setUp

    def test_actual_payload_wecom_markdown_bytes_and_isolated_consumer(self):
        root = self.base/'install'
        compiled = payload(root, 'synthetic')
        relative = 'adapters/lark_status/wecom_markdown.py'
        with self.subTest(stage='payload_bytes'):
            self.assertTrue(root/'app'/relative in compiled,
                            'actual payload is missing '+relative)
            self.assertEqual(compiled[root/'app'/relative], (REPO/relative).read_bytes())
        for target, content in compiled.items():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        home = self.base/'isolated-home'
        home.mkdir(mode=0o700)
        child = subprocess.run([sys.executable, '-I', '-B', '-c', '''
import json, sys
from pathlib import Path
app = Path(sys.argv[1])
sys.path[:0] = [str(app/'core'), str(app)]
from adapters.lark_status import cli
card = {
    'header': {'title': {'tag': 'plain_text', 'content': 'Synthetic brief'}},
    'body': {'elements': [{'tag': 'markdown', 'content':
        "**Schedule**\\n<font color='grey'>10:00</font><br/>Discussion"}]},
}
text = cli._card_markdown(card)
from adapters.lark_status import wecom_markdown
print(json.dumps({'text': text, 'origins': [cli.__file__, wecom_markdown.__file__]}))
''', str(root/'app')], cwd=home,
            env=dict(PATH='/usr/bin:/bin', HOME=str(home), HERMES_HOME=str(home),
                     TMPDIR=str(self.base)), stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=30)
        with self.subTest(stage='isolated_consumer'):
            self.assertEqual(child.returncode, 0, child.stdout+child.stderr)
            result = json.loads(child.stdout)
            self.assertEqual(result['text'],
                             '## Synthetic brief\n\n### Schedule\n\n10:00\nDiscussion')
            self.assertEqual([Path(p) for p in result['origins']],
                             [root/'app/adapters/lark_status/cli.py', root/'app'/relative])

    def test_installed_brief_core_socket_host_consumer_terminal_readback(self):
        """Installed producer/reconciler; gateway consumer is a separate host service."""
        root = self.base/'install'
        for target, content in payload(root, 'synthetic').items():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        # The isolated installed host issues the reference. No repository helper
        # or second SQLite writer is loaded into the installed runtime.
        startup = """
import json, sys
from pathlib import Path
app, base = map(Path, sys.argv[1:3])
sys.path[:0] = [str(app/'core'), str(app)]
from assisthub_core.server import CoreServer
from assisthub_core.tools.authority import bind_local_client, HostIdentity, BRIEF_INPUTS
server = CoreServer(base/'core.sqlite3', base/'blobs', 'core.sock')
identity = HostIdentity(server.tool_owner_ref, 'default', 'fixture-account', server.tool_scope, 1)
allowed = frozenset((*BRIEF_INPUTS, 'get_brief'))
client = bind_local_client(server, current=lambda: identity, permits=lambda i,d,o: o in allowed)
server.start()
try:
    (base/'binding.tmp').write_text(json.dumps({'ref': client.binding_ref,
        'authority_origin': sys.modules['assisthub_core.tools.authority'].__file__}))
    (base/'binding.tmp').chmod(0o600)
    (base/'binding.tmp').replace(base/'binding.json')
    sys.stdin.read()
finally:
    server.stop()
"""
        host = subprocess.Popen([sys.executable, '-I', '-B', '-c', startup,
            str(root/'app'), str(self.base)], cwd=self.base,
            env=dict(PATH='/usr/bin:/bin', HOME=str(self.base), TMPDIR=str(self.base)),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        def stop_host():
            stdout, stderr = host.communicate('', timeout=10)
            self.assertEqual(host.returncode, 0, stdout+stderr)
        self.addCleanup(stop_host)
        for _ in range(500):
            if (self.base/'binding.json').exists() or host.poll() is not None:
                break
            time.sleep(.01)
        self.assertIsNone(host.poll(), 'installed Core exited before readiness')
        binding = json.loads((self.base/'binding.json').read_text())
        self.assertEqual(Path(binding['authority_origin']),
                         root/'app/core/assisthub_core/tools/authority.py')
        self.installed_roundtrip(root, use_socket=True)

    def test_installed_brief_fixture_core_host_consumer_terminal_readback(self):
        """No socket privileges required; fixture Core is not a socket claim."""
        from assisthub_core.store import Store
        from assisthub_core.notification_delivery import NotificationFence
        store = Store(self.base/'core.sqlite3', self.base/'blobs')
        with NotificationFence(store.db_path+'.notification-fence').hold():
            pass
        store.close()
        root = self.base/'install'
        for target, content in payload(root, 'synthetic').items():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
        self.installed_roundtrip(root, use_socket=False)

    def installed_roundtrip(self, root, *, use_socket):
        from types import SimpleNamespace
        home = self.base/'home'; home.mkdir(mode=0o700)
        code = '''
import json, sys
from pathlib import Path
from datetime import datetime, timezone
app, base = map(Path, sys.argv[1:3])
sys.path[:0] = [str(app/'core'), str(app)]
from adapters.lark_status.cli import run_brief
from adapters.lark_status.state import StateStore
from adapters.notify import WecomOutboxNotifier
from assisthub_core.core_protocol import CoreClient
class FixtureCore:
    def tool(self, name, args=None):
        return {'status':'unavailable', 'data':{'revision':'a'*64}}
core = (CoreClient('core.sock', binding_ref=json.loads((base/'binding.json').read_text())['ref'])
        if sys.argv[3]=='socket' else FixtureCore())
result = run_brief(core, WecomOutboxNotifier(base/'spool', source='lark_status'),
    StateStore(base/'state.json'), 'owner', datetime(2026,10,23,0,15,tzinfo=timezone.utc))
print(json.dumps({'result':result, 'state':json.loads((base/'state.json').read_text()),
                  'origin':sys.modules['adapters.lark_status.cli'].__file__}))
'''
        def invoke():
            child = subprocess.run([sys.executable, '-I', '-B', '-c', code,
                str(root/'app'), str(self.base), 'socket' if use_socket else 'fixture'],
                cwd=self.base, env=dict(PATH='/usr/bin:/bin', HOME=str(home), TMPDIR=str(self.base)),
                stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
            self.assertEqual(child.returncode, 0, child.stdout+child.stderr)
            return json.loads(child.stdout)
        first = invoke()
        self.assertEqual(first['result']['brief'], 'queued')
        record = next(iter(first['state']['briefs'].values()))
        self.assertIsNone(record['message_id'])
        self.assertNotIn('owner', first['state'].get('brief_last_success', {}))
        self.assertEqual(invoke()['result']['brief'], 'queued')
        self.assertEqual(len(list((self.base/'spool/new').glob('*.json'))), 1)
        consumer_code = '''
import asyncio,inspect,json,sys
from pathlib import Path
from types import SimpleNamespace
app, base = map(Path, sys.argv[1:3])
sys.path[:0] = [str(app/'core'),str(app)]
from deploy.hermes.plugins.wecom_outbox import consumer
class Adapter:
    is_connected = True
    _ws = SimpleNamespace(closed=False)
    def __init__(self): self.calls = []
    async def _send_proactive_markdown(self, chat, content):
        self.calls.append([chat,content])
        return {'errcode':0,'headers':{'req_id':'remote-id'}}
adapter=Adapter()
asyncio.run(consumer.OutboxConsumer(base/'spool',lambda:adapter,
            notification_db_path=base/'core.sqlite3').process_once())
print(json.dumps({'calls':adapter.calls,'origin':inspect.getfile(consumer)}))
'''
        consumed = subprocess.run([sys.executable, '-I', '-B', '-c', consumer_code,
            str(root/'app'), str(self.base)], cwd=self.base,
            env=dict(PATH='/usr/bin:/bin', HOME=str(home), TMPDIR=str(self.base),
                     ASSISTHUB_WECOM_OWNER_USERID='synthetic-owner'),
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30)
        self.assertEqual(consumed.returncode, 0, consumed.stdout+consumed.stderr)
        consume_result = json.loads(consumed.stdout)
        self.assertEqual(Path(consume_result['origin']), root/'app/deploy/hermes/plugins/wecom_outbox/consumer.py')
        adapter = SimpleNamespace(calls=consume_result['calls'])
        delivered = invoke()
        self.assertEqual(delivered['result']['brief'], 'ok')
        success = delivered['state']['brief_last_success']['owner']
        self.assertEqual(success['revision'], record['revision'])
        self.assertEqual(success['message_id'], 'remote-id')
        self.assertEqual(invoke()['result']['brief'], 'already_sent')
        self.assertEqual(len(adapter.calls), 1)
        self.assertEqual(Path(delivered['origin']), root/'app/adapters/lark_status/cli.py')


if __name__ == '__main__':
    unittest.main()
