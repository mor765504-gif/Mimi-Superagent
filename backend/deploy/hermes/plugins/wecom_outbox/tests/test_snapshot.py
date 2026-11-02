"""Exercise the frozen adapter's upload implementation against an offline transport."""
import ast
import importlib.util
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from deploy.hermes.plugins.wecom_outbox.tests import test_consumer as baseline

from adapters.notify import WecomOutboxNotifier
from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer

SNAPSHOT = Path.home()/'Documents/Workspace/control-plane/refs/hermes-agent-hk-20261017'


@unittest.skipUnless(SNAPSHOT.exists(), 'optional read-only Hermes snapshot not present')
class SnapshotTests(unittest.IsolatedAsyncioTestCase):
    async def test_frozen_media_upload_and_proactive_markdown(self):
        # Load the unchanged mixin, stubbing only its unrelated base/cache imports.
        spec = importlib.util.spec_from_file_location('wecom_snapshot_media',
                    SNAPSHOT/'plugins/platforms/wecom/media.py')
        media = importlib.util.module_from_spec(spec)
        base = SimpleNamespace(SendResult=object, cache_document_from_bytes_async=None,
                               cache_image_from_bytes_async=None)
        with patch.dict('sys.modules', {'gateway.platforms.base':base}):
            source_path = Path(spec.origin)
            exec(compile(source_path.read_text(), str(source_path), 'exec'), media.__dict__)
        # Bind the exact two markdown methods, without importing an SDK or opening connections.
        source = SNAPSHOT/'plugins/platforms/wecom/adapter.py'
        tree = ast.parse(source.read_text())
        cls = next(node for node in tree.body if isinstance(node,ast.ClassDef) and node.name=='WeComAdapter')
        methods = [node for node in cls.body if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef))
                   and node.name in ('_markdown_body','_send_proactive_markdown')]
        extracted = ast.Module(body=[ast.ImportFrom(module='__future__',names=[ast.alias(name='annotations')],level=0)]+methods,
                               type_ignores=[])
        namespace = {'APP_CMD_SEND':media.APP_CMD_SEND}
        exec(compile(ast.fix_missing_locations(extracted), str(source), 'exec'), namespace)
        class Adapter(media.WeComMediaMixin):
            is_connected = True
            _ws = SimpleNamespace(closed=False)
            MAX_MESSAGE_LENGTH = 4000
            _markdown_body = namespace['_markdown_body']
            _send_proactive_markdown = namespace['_send_proactive_markdown']
            def __init__(self):
                self.calls = []
            def _raise_for_wecom_error(self, response, operation):
                if response.get('errcode'):
                    raise RuntimeError(operation)
            async def _send_request(self, cmd, body):
                self.calls.append((cmd,body))
                response = {'errcode':0, 'headers':{'req_id':'fixture-ack'}}
                if cmd == media.APP_CMD_UPLOAD_MEDIA_INIT:
                    response['body'] = {'upload_id':'upload-id'}
                elif cmd == media.APP_CMD_UPLOAD_MEDIA_FINISH:
                    response['body'] = {'media_id':'media-id'}
                return response
        adapter = Adapter()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db = baseline.provision_offline_store(root)
            writer = WecomOutboxNotifier(root)
            path = root/'tiny.png'
            path.write_bytes(b'bytes')
            writer.send_markdown('proactive', to='chat:target')
            writer.send_file(path, to='chat:target')
            writer.send_image(path, to='chat:target')
            with patch.dict('os.environ', {'ASSISTHUB_DB_PATH':str(db)}, clear=True):
                await OutboxConsumer(root, lambda:adapter).process_once()
            self.assertEqual(len(list((root/'sent').glob('*.receipt.json'))), 3)
        self.assertEqual(adapter.calls[0], ('aibot_send_msg',
                         {'chatid':'target','msgtype':'markdown','markdown':{'content':'proactive'}}))
        uploads = [body for cmd,body in adapter.calls if cmd==media.APP_CMD_UPLOAD_MEDIA_INIT]
        self.assertEqual([body['type'] for body in uploads], ['file','image'])
        self.assertEqual([cmd for cmd,body in adapter.calls].count(media.APP_CMD_UPLOAD_MEDIA_CHUNK), 2)
        self.assertIn(('aibot_send_msg', {'chatid':'target','msgtype':'file','file':{'media_id':'media-id'}}), adapter.calls)
        self.assertIn(('aibot_send_msg', {'chatid':'target','msgtype':'image','image':{'media_id':'media-id'}}), adapter.calls)
