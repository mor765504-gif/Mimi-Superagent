"""Smoke-test the real tar selections used by partial release builders."""
import io
from pathlib import Path
import shlex
import subprocess
import sys
import tarfile
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[3]


class NotificationPayloadTests(unittest.TestCase):
    def test_partial_releases_import_notifications_and_cards_without_checkout(self):
        scripts = ('agy-probe.sh', 'agy-switch-public-research.sh',
                   'mimi-wire-multimodal.sh', 'mimi-wire-multimodal-r4.sh',
                   'mimi-wire-multimodal-filetrans.sh')
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            archive = base/'source.tgz'
            with tarfile.open(archive, 'w:gz') as bundle:
                for area in ('notify', 'lark_status'):
                    for source in (REPO/'adapters'/area).glob('*.py'):
                        bundle.add(source, arcname=str(source.relative_to(REPO)))
                bundle.add(REPO/'deploy/hermes/wecom_cards.py', arcname='deploy/hermes/wecom_cards.py')
                for name in ('core/fixture', 'adapters/intelligence/fixture', 'adapters/agy_gateway/fixture'):
                    entry = tarfile.TarInfo(name)
                    bundle.addfile(entry, io.BytesIO(b''))
            for script in scripts:
                with self.subTest(script=script):
                    source = (REPO/'deploy/gha'/script).read_text().replace('\\\n', ' ')
                    line = next(line for line in source.splitlines() if 'tar -xzf "$SRC_TGZ"' in line)
                    argv = shlex.split(line)
                    selections = argv[argv.index('-C')+2:]
                    stage = base/script
                    stage.mkdir()
                    extracted = subprocess.run(['tar', '-xzf', str(archive), '-C', str(stage), *selections],
                        capture_output=True, text=True)
                    self.assertEqual(extracted.returncode, 0, extracted.stderr)
                    child = subprocess.run([sys.executable, '-B', '-c', '''
from adapters.notify.factory import get_notifier, is_wecom
from adapters.notify.receipts import read_receipt
from adapters.notify.webhook import WecomGroupWebhook
from deploy.hermes.wecom_cards import parse_button_key
assert get_notifier(environ={}, client=object(), chat_id='chat').backend == 'lark'
assert is_wecom(get_notifier(environ={'ASSISTHUB_NOTIFY_BACKEND': 'wecom',
                                    'ASSISTHUB_WECOM_OUTBOX': 'outbox'}))
'''], cwd=stage, env=dict(PATH='/usr/bin:/bin', PYTHONPATH=str(stage),
                            PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1'),
                        capture_output=True, text=True)
                    self.assertEqual(child.returncode, 0, child.stdout+child.stderr)
