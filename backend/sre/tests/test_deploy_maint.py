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
FRAGMENT = SCRIPT.parents[2] / 'deploy' / 'hermes' / 'maint-api_server.snippet.yaml'


def heredoc():
    match = re.search(r"^CONFIG_PROGRAM=\$\(cat <<'PY'\n(.*?)\nPY\n\)",
                      SCRIPT.read_text(), re.S | re.M)
    assert match, 'CONFIG_PROGRAM heredoc not found'
    return match.group(1)


def load_fragment(stream):
    """Parse only the mappings, booleans and bare flow lists used by FRAGMENT."""
    fragment = {}
    stack = [(-1, fragment)]
    for raw in stream:
        line = raw.split('#', 1)[0].rstrip()
        if not line:
            continue
        indent = len(line) - len(line.lstrip())
        key, value = line.strip().split(':', 1)
        value = value.strip()
        while stack[-1][0] >= indent:
            stack.pop()
        if not value:
            parsed = {}
        elif value in ('true', 'false'):
            parsed = value == 'true'
        elif value.startswith('[') and value.endswith(']'):
            parsed = [item.strip() for item in value[1:-1].split(',') if item.strip()]
        else:
            raise ValueError('unsupported fragment YAML: ' + line)
        stack[-1][1][key] = parsed
        if isinstance(parsed, dict):
            stack.append((indent, parsed))
    return fragment


def apply_once(cfg):
    store = {'cfg': copy.deepcopy(cfg)}
    stub = types.ModuleType('yaml')
    stub.safe_load = lambda fh: load_fragment(fh) if fh is sys.stdin else copy.deepcopy(store['cfg'])
    stub.safe_dump = lambda data, fh, **kw: store.__setitem__('cfg', copy.deepcopy(data))
    fragment_text = FRAGMENT.read_text()
    with mock.patch.dict(sys.modules, {'yaml': stub}), \
            mock.patch('builtins.open', lambda *a, **k: io.StringIO()), \
            mock.patch.object(sys, 'stdin', io.StringIO(fragment_text)), \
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

    def test_existing_feishu_platform_and_extra_survive_api_merge(self):
        feishu = {'enabled': True, 'extra': {'app_id': 'FAKE-app',
                  'app_secret': 'FAKE-placeholder-only', 'nested': {'keep': 'unchanged'}}}
        cfg = {'platforms': {'feishu': feishu,
                            'api_server': {'enabled': False, 'extra': {'keep': 'existing'}}}}
        once = apply_once(cfg)
        self.assertEqual(once['platforms']['feishu'], feishu)
        self.assertEqual(once['platforms']['api_server'],
                         {'enabled': True, 'extra': {'keep': 'existing'}})
        self.assertEqual(once['platform_toolsets']['api_server'],
                         ['memory', 'clarify', 'session_search', 'web',
                          'mcp-sre-agent', 'mcp-assisthub-core', 'mcp-github'])
        self.assertEqual(apply_once(once), once)


if __name__ == '__main__':
    unittest.main()
