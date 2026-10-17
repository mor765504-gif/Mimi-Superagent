"""Exercise the installed agent import root without services or credentials."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[2]


class InstallPayloadTests(unittest.TestCase):
    def test_install_and_convergence_ship_both_notification_backends(self):
        for entry in ('install', 'convergence'):
            with self.subTest(entry=entry), tempfile.TemporaryDirectory() as temporary:
                base = Path(temporary).resolve()
                lib = base/'lib'
                if entry == 'install':
                    script = (REPO/'sre/install.sh').read_text().split('[ -f "$KEY" ]')[0]
                    script = script.replace('SRC=$(cd "$(dirname "$0")" && pwd)',
                                            'SRC="$TEST_REPO/sre"')
                    script = script.replace('LIB=/usr/local/lib/sre', 'LIB="$TEST_LIB"')
                    script = script.replace('HOME_DIR=/var/lib/sre-state', 'HOME_DIR="$TEST_HOME"')
                    script = script.replace('/etc/systemd/system/', '"$TEST_UNITS/"')
                    (base/'units').mkdir()
                else:
                    script = (REPO/'deploy/gha/convergence.sh').read_text().split('sec sre collector\n')[1]
                    script = script.split('for f in /usr/local/lib/sre/state/')[0]
                    script = script.replace('/usr/local/lib/sre', '"$TEST_LIB"')
                    script = 'set -eu\nNEW="$TEST_REPO"\n'+script
                    (lib/'state').mkdir(parents=True)
                installed = subprocess.run(['sh', '-s'], input=script, text=True,
                    env=dict(PATH='/usr/bin:/bin', TEST_REPO=str(REPO), TEST_LIB=str(lib),
                             TEST_HOME=str(base/'home'), TEST_UNITS=str(base/'units')),
                    capture_output=True)
                self.assertEqual(installed.returncode, 0, installed.stdout+installed.stderr)
                agent = lib/'agent'
                expected = ['adapters/__init__.py', 'deploy/hermes/wecom_cards.py']
                expected += [str(p.relative_to(REPO)) for area in ('notify', 'lark_status')
                             for p in (REPO/'adapters'/area).glob('*.py')]
                for name in expected:
                    self.assertEqual((agent/name).read_bytes(), (REPO/name).read_bytes())
                child = subprocess.run([sys.executable, '-B', '-c', '''
import json
from adapters.notify.factory import get_notifier, is_wecom
from adapters.notify.receipts import read_receipt
from adapters.notify.webhook import WecomGroupWebhook
from deploy.hermes.wecom_cards import parse_button_key
lark = get_notifier(environ={}, client=object(), chat_id='chat')
wecom = get_notifier(environ={'ASSISTHUB_NOTIFY_BACKEND': 'wecom',
                            'ASSISTHUB_WECOM_OUTBOX': 'outbox'})
assert lark.backend == 'lark' and is_wecom(wecom)
print(json.dumps([lark.backend, 'wecom']))
'''], cwd=base, env=dict(PATH='/usr/bin:/bin', PYTHONPATH=str(agent),
                        PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1'),
                    capture_output=True, text=True)
                self.assertEqual(child.returncode, 0, child.stdout+child.stderr)
                self.assertEqual(json.loads(child.stdout), ['lark', 'wecom'])
