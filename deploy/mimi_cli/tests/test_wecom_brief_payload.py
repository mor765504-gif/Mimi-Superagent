"""Actual WeCom brief payload bytes and isolated installed consumer."""
import json
from pathlib import Path
import subprocess
import sys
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


if __name__ == '__main__':
    unittest.main()
