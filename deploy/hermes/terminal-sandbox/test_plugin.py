import importlib.util
from pathlib import Path
import tempfile
import unittest

HERE = Path(__file__).parent
spec = importlib.util.spec_from_file_location('mts_plugin', HERE / 'plugin/__init__.py')
plugin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plugin)

class PluginTests(unittest.TestCase):
    def test_input_copy_is_selected_and_rejects_links_and_outside_files(self):
        self.assertTrue(hasattr(plugin, 'stage_documents'), 'safe input importer missing')
        with tempfile.TemporaryDirectory() as d:
            base = Path(d); cache = base / 'documents'; inbox = base / 'inbox'
            cache.mkdir(); inbox.mkdir()
            (cache / 'a.pdf').write_bytes(b'%PDF-public-input')
            (cache / 'unselected.txt').write_text('do not copy')
            (base / 'secret').write_text('outside')
            (cache / 'escape.pdf').symlink_to(base / 'secret')
            (cache / 'sandbox').mkdir(); (cache / 'sandbox' / 'out.zip').write_bytes(b'artifact')
            (cache / 'oversize.pdf').touch()
            with (cache / 'oversize.pdf').open('r+b') as f: f.truncate(65 * 1024 * 1024)
            inputs = ' '.join(str(p) for p in [cache/'a.pdf', cache/'escape.pdf', base/'secret', cache/'sandbox/out.zip', cache/'oversize.pdf'])
            imported = plugin.stage_documents(inputs, cache, inbox)
            self.assertEqual(imported, ['/inbox/a.pdf'])
            self.assertEqual((inbox / 'a.pdf').read_bytes(), b'%PDF-public-input')
            self.assertEqual(sorted(p.name for p in inbox.iterdir()), ['a.pdf'])

    def test_default_only_context_and_no_force_or_background_escape(self):
        original = plugin.default_profile
        try:
            plugin.default_profile = lambda: False
            self.assertIsNone(plugin.pre_llm_call(user_message='attachment'))
            self.assertIsNone(plugin.pre_tool_call(tool_name='terminal', args={'force':True}))
            plugin.default_profile = lambda: True
            result = plugin.pre_tool_call(tool_name='terminal', args={'force':True, 'background':True, 'timeout':999})
            self.assertEqual(result['args'], {'force':False, 'background':False, 'timeout':120})
            self.assertIsNone(plugin.pre_tool_call(tool_name='mcp_core', args={'force':True}))
            self.assertIsNone(plugin.pre_llm_call(user_message=[]))
        finally: plugin.default_profile = original

if __name__ == '__main__': unittest.main()
