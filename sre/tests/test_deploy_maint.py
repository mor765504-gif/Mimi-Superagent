"""deploy_maint.sh config edit must be idempotent.

Shell-free: runs the Python heredoc embedded in the script against an in-memory config, with a
stub ``yaml`` module (PyYAML is not a test dependency), so nothing touches /home/hermes.
"""
import copy
import io
import re
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / 'persona' / 'deploy_maint.sh'


def heredoc():
    match = re.search(r"<<'PY'\n(.*?)\nPY\n", SCRIPT.read_text(), re.S)
    assert match, 'heredoc not found'
    return match.group(1)


def apply_once(cfg):
    store = {'cfg': copy.deepcopy(cfg)}
    stub = types.ModuleType('yaml')
    stub.safe_load = lambda fh: copy.deepcopy(store['cfg'])
    stub.safe_dump = lambda data, fh, **kw: store.__setitem__('cfg', copy.deepcopy(data))
    with mock.patch.dict(sys.modules, {'yaml': stub}), \
            mock.patch('builtins.open', lambda *a, **k: io.StringIO()), \
            mock.patch.object(sys, 'argv', ['-', 'config.yaml']), \
            mock.patch('sys.stdout', io.StringIO()):
        exec(compile(heredoc(), str(SCRIPT), 'exec'), {'__name__': '__main__'})
    return store['cfg']


class MaintConfigEditTests(unittest.TestCase):
    def test_cron_toolset_gets_sre_agent_once_across_reruns(self):
        cfg = {'platform_toolsets': {'cron': ['memory', 'mcp-share-intake', 'mcp-assisthub-core']}}
        once = apply_once(cfg)
        twice = apply_once(once)
        self.assertEqual(once['platform_toolsets']['cron'], ['memory', 'mcp-assisthub-core', 'mcp-sre-agent'])
        self.assertEqual(twice, once)

    def test_existing_duplicates_collapse_to_one(self):
        cfg = {'platform_toolsets': {'cron': ['memory', 'mcp-sre-agent', 'mcp-sre-agent', 'mcp-sre-agent']}}
        self.assertEqual(apply_once(cfg)['platform_toolsets']['cron'], ['memory', 'mcp-sre-agent'])

    def test_no_cron_list_is_not_created(self):
        self.assertNotIn('cron', apply_once({})['platform_toolsets'])


if __name__ == '__main__':
    unittest.main()
