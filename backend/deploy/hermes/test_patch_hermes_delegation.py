#!/usr/bin/env python3
"""Network-free DGP regression on a temporary copy of the production snapshot.

python3 deploy/hermes/test_patch_hermes_delegation.py [--source-root ROOT]
The partial snapshot has no run_agent/config/registry dependencies. Explicit
in-memory stubs replace those boundaries; patched delegation modules, static
TOOLSETS and original composite/scope tests are imported from the COPY, never
from ~/.hermes. No agent loop, model, MCP process or mailbox is started.
"""
import argparse
import ast
import contextlib
import dataclasses
from contextlib import ExitStack, nullcontext
import importlib
import importlib.util
import json
import logging
import math
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

HERE = Path(__file__).resolve().parent
DEFAULT_SOURCE = HERE.parents[1] / '.private/dgp/vps-hermes'
PATCHER = HERE / 'patch_hermes_delegation.py'
SOURCE_ROOT = DEFAULT_SOURCE
ALLOWLIST = ['mcp-google-workspace-ro', 'mcp-google-workspace-University-ro']


def module(name, **values):
    result = types.ModuleType(name)
    result.__dict__.update(values)
    sys.modules[name] = result
    return result


def copy_snapshot(source, destination):
    """Copy only supplied Hermes source/tests, never a live venv, .git or auth state."""
    paths = [source / 'toolsets.py', source / 'hermes_cli/tools_config.py',
             source / 'hermes_cli/config_defaults.py']
    paths += sorted((source / 'tools').glob('delegate_tool*.py'))
    paths += sorted((source / 'tests/tools').glob('test_delegate*.py'))
    paths += [source / 'agent/tool_executor.py', source / 'tools/tool_search.py']
    for path in paths:
        target = destination / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)


class OfflineHermes:
    """Load the actual patched modules with inert external boundaries."""
    def __init__(self, root):
        self.root = root
        self.cfg = {}
        self.stack = ExitStack()
        self.stack.enter_context(patch.dict(sys.modules))
        # Deny sockets and subprocesses even if a future imported helper tries one.
        self.stack.enter_context(patch.object(socket.socket, 'connect', side_effect=AssertionError('network forbidden')))
        self.stack.enter_context(patch('subprocess.Popen', side_effect=AssertionError('process forbidden')))
        for name in list(sys.modules):
            if name == 'toolsets' or name.startswith(('tools', 'hermes_cli', 'agent', 'run_agent', 'utils', 'cli', 'hermes_constants')):
                del sys.modules[name]
        self.stack.enter_context(patch.dict(os.environ, {'HERMES_IGNORE_USER_CONFIG': '1'}))
        for name in ('tools', 'hermes_cli', 'agent'):
            package = module(name)
            package.__path__ = [str(root / name)]
        module('cli', CLI_CONFIG={'delegation': self.cfg})
        module('utils', is_truthy_value=lambda v, default=False: default if v is None else str(v).lower() in ('true', '1', 'yes', 'on'),
               base_url_hostname=lambda v: 'offline.invalid')
        module('hermes_cli.fallback_config', get_fallback_chain=lambda cfg: [])
        registry = Mock()
        registry.get_toolset_alias_target.return_value = None
        registry.get_registered_toolset_names.return_value = []
        registry.get_registered_toolset_aliases.return_value = {}
        registry.get_tool_names_for_toolset.return_value = []
        registry.get_all_entries.return_value = []
        registry.current_scope_key.return_value = 'offline'
        registry._generation = 0
        module('tools.registry', registry=registry, tool_error=lambda text: json.dumps({'error': text}))
        # Stub only sibling modules outside this patch's tool/config/validation path.
        source = ast.parse((root / 'tools/delegate_tool.py').read_text())
        stubbed = {'tools.terminal_tool', 'tools.delegate_tool_child_run', 'tools.delegate_tool_dispatch',
                   'tools.delegate_tool_registry', 'tools.delegate_tool_results'}
        for node in source.body:
            if isinstance(node, ast.ImportFrom) and node.module in stubbed:
                stub = module(node.module)
                for alias in node.names:
                    setattr(stub, alias.name, Mock(name=alias.name))
        sys.modules['tools.delegate_tool_registry']._active_subagents = {}
        import threading
        sys.modules['tools.delegate_tool_registry']._active_subagents_lock = threading.Lock()
        sibling = sys.modules['tools.delegate_tool_registry']
        sibling._CONTROL_ACTIONS = {'list', 'steer', 'stop'}
        sibling.is_spawn_paused.return_value = False
        module('tools.delegation_live_log', wrap_progress_callback=lambda cb, writer: cb,
               create_live_transcripts=lambda *a, **kw: (None, [], []))
        module('tools.delegation_output_schema', append_output_contract=lambda context, schema: context,
               coerce_output_schema=lambda schema: (None, None))
        module('agent.delegation_context', delegated_child_context=nullcontext)
        module('agent.oneshot_footprint', is_single_query_session=lambda: False)
        module('agent.runtime_cwd', get_effective_cwd=lambda *a, **kw: None)
        module('model_tools', get_toolset_for_tool=lambda tool: None)
        module('hermes_cli.lifecycle', invoke_hook=lambda *a, **kw: None)
        module('run_agent', AIAgent=Mock(side_effect=AssertionError('real agent construction forbidden')))
        sys.path.insert(0, str(root))
        self.toolsets = importlib.import_module('toolsets')
        # Deterministic tools/list fixture; this does not discover real MCP servers.
        for name, tools in {
            ALLOWLIST[0]: ['gmail_search_ro', 'gmail_get_ro'],
            ALLOWLIST[1]: ['University_gmail_search_ro', 'University_gmail_get_ro'],
            'mcp-google-workspace': ['gmail_send', 'gmail_trash'],
            'mcp-google-workspace-University': ['University_gmail_send'],
            'mcp-binance': ['binance_order'], 'mcp-assisthub-core': ['core_write'],
        }.items():
            self.toolsets.TOOLSETS[name] = {'tools': tools, 'includes': []}
        self.dt = importlib.import_module('tools.delegate_tool')
        self.scope = importlib.import_module('tools.delegate_tool_toolsets')
        self.config = importlib.import_module('tools.delegate_tool_config')
        self.parent = types.SimpleNamespace(enabled_toolsets=ALLOWLIST + [
            'mcp-google-workspace', 'mcp-google-workspace-University', 'mcp-binance', 'mcp-assisthub-core',
            'hermes-feishu', 'delegation'], disabled_toolsets=[], _delegate_depth=0, _session_db=None)
        self.parent.valid_tool_names = {t for ts in self.parent.enabled_toolsets for t in self.toolsets.resolve_toolset(ts)}

    def native_lazy_surface(self):
        """Execute production assembly/scope function bodies, with inert schema inputs.

        AST extraction avoids importing the executor's agent/network dependencies.
        No rewritten assembly, classification, or scope-cache algorithm in this fixture.
        """
        def extract(target, path, names):
            tree = ast.parse((self.root / path).read_text())
            nodes = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name in names]
            assert {n.name for n in nodes} == set(names)
            future = ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0)
            exec(compile(ast.fix_missing_locations(ast.Module(body=[future, *nodes], type_ignores=[])),
                         str(self.root / path), 'exec'), target.__dict__)
        bridge = frozenset(('tool_search', 'tool_describe', 'tool_call'))
        ts = module('tools.tool_search', BRIDGE_TOOL_NAMES=bridge, CHARS_PER_TOKEN=4,
                    TOOL_SEARCH_NAME='tool_search', TOOL_DESCRIBE_NAME='tool_describe', TOOL_CALL_NAME='tool_call',
                    dataclass=dataclasses.dataclass, json=json, math=math, logger=logging.getLogger('offline'),
                    _fn=lambda td: td['function'], _core_tool_names=lambda: frozenset(('delegate_task',)),
                    _DIRECT_SURFACE_TOOLSETS=frozenset(), _registry_toolset=lambda name: next(
                        (t for t in self.toolsets.TOOLSETS if name in self.toolsets.resolve_toolset(t)), None),
                    connections_in_scope=lambda defs: False)
        config = types.SimpleNamespace(enabled='on', effective_defer_tools=frozenset(), listing='off',
                                       threshold_pct=5, listing_max_tokens=4000)
        ts.load_config_readonly = lambda: config
        extract(ts, 'tools/tool_search.py', (
            'AssemblyResult', 'assemble_tool_defs', 'classify_tools', 'is_deferrable_tool_name',
            '_tool_def_names', 'estimate_tokens_from_schemas', 'should_activate', 'listing_token_budget',
            '_bridge_schema', '_search_description', 'bridge_tool_schemas', 'scoped_deferrable_names'))
        executor = module('agent.tool_executor', contextlib=contextlib)
        extract(executor, 'agent/tool_executor.py', ('_tool_search_scoped_names',))
        mt = sys.modules['model_tools']
        mt._last_resolved_tool_names = ['parent-sentinel']
        def definitions(**kw):
            # Explicit schema fixture, not global authority: respect BOTH session selectors.
            self.assert_scope_args(kw)
            names = {n for t in kw['enabled_toolsets'] for n in self.toolsets.resolve_toolset(t)}
            names -= {n for t in (kw['disabled_toolsets'] or []) for n in self.toolsets.resolve_toolset(t)}
            mt._last_resolved_tool_names = sorted(names)
            return [{'function': {'name': n, 'parameters': {'type': 'object'}}} for n in sorted(names)]
        mt.get_tool_definitions = Mock(side_effect=definitions)
        def surface(agent, lazy=True):
            full = definitions(enabled_toolsets=agent.enabled_toolsets, disabled_toolsets=agent.disabled_toolsets,
                               quiet_mode=True, skip_tool_search_assembly=True)
            config.enabled = 'on' if lazy else 'off'
            agent.tools = ts.assemble_tool_defs(full, config=config).tool_defs
            agent.valid_tool_names = {t['function']['name'] for t in agent.tools}
            return agent
        return surface

    @staticmethod
    def assert_scope_args(kw):
        assert kw['enabled_toolsets'] is not None, 'global all-tools lookup forbidden'
        assert kw['skip_tool_search_assembly'] is True
        assert kw['quiet_mode'] is True

    def close(self):
        sys.path.remove(str(self.root))
        self.stack.close()


class PatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='dgp-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'hermes'
        copy_snapshot(SOURCE_ROOT, self.root)

    def run_patch(self):
        return subprocess.run([sys.executable, str(PATCHER), str(self.root)], capture_output=True, text=True,
                              env={**os.environ, 'PYTHONDONTWRITEBYTECODE': '1'})

    def snapshots(self):
        return {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

    def patched_runtime(self):
        result = self.run_patch()
        self.assertEqual(result.returncode, 0, result.stderr)
        runtime = OfflineHermes(self.root)
        self.addCleanup(runtime.close)
        return runtime

    def test_idempotent(self):
        self.assertEqual(self.run_patch().returncode, 0)
        before = self.snapshots()
        result = self.run_patch()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('already patched', result.stdout)
        self.assertEqual(before, self.snapshots())

    def test_fresh_install_and_exact_v1_upgrade_converge(self):
        spec = importlib.util.spec_from_file_location('dgp_patcher', PATCHER)
        patcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(patcher)
        self.assertEqual(self.run_patch().returncode, 0)
        v2 = self.snapshots()
        # Reconstruct the exact deployed v1, then a pristine upstream snapshot.
        scope = self.root / 'tools/delegate_tool_toolsets.py'
        scope.write_text(scope.read_text().replace(patcher.POLICY_HELPERS, patcher.POLICY_HELPERS_V1))
        v1 = self.snapshots()
        self.assertEqual(self.run_patch().returncode, 0)
        self.assertEqual(v2, self.snapshots())
        for rel, edits in patcher.EDITS.items():
            source = v1[Path(rel)].decode()
            for old, new in reversed(edits):
                new = new.replace(patcher.POLICY_HELPERS, patcher.POLICY_HELPERS_V1)
                self.assertEqual(source.count(new), 1)
                source = source.replace(new, old, 1)
            (self.root / rel).write_text(source)
        self.assertEqual(self.run_patch().returncode, 0)
        self.assertEqual(v2, self.snapshots())

    def test_missing_late_anchor_changes_nothing(self):
        path = self.root / 'tools/delegate_tool.py'
        path.write_text(path.read_text().replace('    children = []\n', '    children = list()\n'))
        before = self.snapshots()
        result = self.run_patch()
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue('anchor' in result.stderr or 'incomplete or changed patch' in result.stderr, result.stderr)
        self.assertEqual(before, self.snapshots())

    def test_marker_cannot_hide_partial_patch(self):
        self.assertEqual(self.run_patch().returncode, 0)
        path = self.root / 'tools/delegate_tool_toolsets.py'
        path.write_text(path.read_text().replace('inherit_mcp and _get_inherit_mcp_toolsets()', '_get_inherit_mcp_toolsets()'))
        before = self.snapshots()
        self.assertNotEqual(self.run_patch().returncode, 0)
        self.assertEqual(before, self.snapshots())

    def test_allowlist_even_with_mcp_inheritance_and_orchestrator(self):
        r = self.patched_runtime()
        r.cfg.update(child_toolsets=ALLOWLIST, inherit_mcp_toolsets=True, max_spawn_depth=3)
        for role in ('leaf', 'orchestrator'):
            enabled, _ = r.scope._resolve_child_toolsets(r.parent, None, role)
            self.assertEqual(enabled, ALLOWLIST)
        r.parent.enabled_toolsets.remove(ALLOWLIST[1])
        self.assertEqual(r.scope._resolve_child_toolsets(r.parent, None, 'leaf')[0], ALLOWLIST[:1])

    def test_native_lazy_and_full_parent_child_tables(self):
        r = self.patched_runtime()
        surface = r.native_lazy_surface()
        r.cfg.update(child_toolsets=ALLOWLIST)
        for parent_lazy in (False, True):
            surface(r.parent, parent_lazy)
            with self.subTest(parent_lazy=parent_lazy):
                self.assertEqual(r.scope._resolve_child_toolsets(r.parent, None, 'leaf')[0], ALLOWLIST)
                for child_lazy in (False, True):
                    child = surface(types.SimpleNamespace(enabled_toolsets=ALLOWLIST, disabled_toolsets=[]), child_lazy)
                    r.scope._assert_child_tool_scope(child, r.parent, ALLOWLIST)

    def test_lazy_scope_never_uses_global_authority_and_preserves_parent_table(self):
        r = self.patched_runtime()
        surface = r.native_lazy_surface()
        r.cfg.update(child_toolsets=ALLOWLIST)
        surface(r.parent)
        mt = sys.modules['model_tools']
        mt._last_resolved_tool_names = ['parent-sentinel']
        r.scope._resolve_child_toolsets(r.parent, None, 'leaf')
        self.assertEqual(mt._last_resolved_tool_names, ['parent-sentinel'])
        self.assertEqual(mt.get_tool_definitions.call_args.kwargs['enabled_toolsets'], r.parent.enabled_toolsets)
        # Global registry still has both -ro sets, but parent explicitly lost authority.
        for enabled, disabled, valid in (([], [], {'tool_call', 'tool_search', 'tool_describe'}),
                                         (None, [], {'tool_call', 'tool_search', 'tool_describe'}),
                                         (ALLOWLIST, ALLOWLIST, {'tool_call', 'tool_search', 'tool_describe'}),
                                         (ALLOWLIST, [], set())):
            r.parent.enabled_toolsets, r.parent.disabled_toolsets, r.parent.valid_tool_names = enabled, disabled, valid
            with self.subTest(enabled=enabled, disabled=disabled, valid=valid), self.assertRaises(ValueError):
                r.scope._resolve_child_toolsets(r.parent, None, 'leaf')

    def test_lazy_child_rejects_forbidden_deferred_and_disabled_tools(self):
        r = self.patched_runtime()
        surface = r.native_lazy_surface()
        surface(r.parent)
        for forbidden in ('gmail_send', 'binance_order', 'core_write', 'delegate_task'):
            child = surface(types.SimpleNamespace(enabled_toolsets=ALLOWLIST, disabled_toolsets=[]))
            # Same bridge surface but native runtime reports an extra reachable tool.
            with patch('agent.tool_executor._tool_search_scoped_names', return_value=frozenset({'gmail_get_ro', forbidden})):
                with self.assertRaisesRegex(ValueError, 'exceeds allowlist'):
                    r.scope._assert_child_tool_scope(child, r.parent, ALLOWLIST)
        r.parent.disabled_toolsets = [ALLOWLIST[1]]
        child = surface(types.SimpleNamespace(enabled_toolsets=ALLOWLIST, disabled_toolsets=[]))
        with self.assertRaisesRegex(ValueError, "parent's available tools"):
            r.scope._assert_child_tool_scope(child, r.parent, ALLOWLIST)

    def test_lazy_scope_errors_fail_closed_and_do_not_broaden_full_table(self):
        r = self.patched_runtime()
        surface = r.native_lazy_surface()
        r.cfg.update(child_toolsets=ALLOWLIST)
        surface(r.parent)
        mt = sys.modules['model_tools']
        mt.get_tool_definitions.side_effect = RuntimeError('offline schema lookup failure')
        with self.assertRaisesRegex(ValueError, 'empty native deferred session scope'):
            r.scope._resolve_child_toolsets(r.parent, None, 'leaf')
        # Direct tables remain authoritative; the registry cannot restore a missing name.
        r.parent.valid_tool_names = {'gmail_search_ro'}
        child = types.SimpleNamespace(enabled_toolsets=ALLOWLIST, valid_tool_names={'gmail_get_ro'},
                                      tools=[{'function': {'name': 'gmail_get_ro'}}])
        with self.assertRaisesRegex(ValueError, "parent's available tools"):
            r.scope._assert_child_tool_scope(child, r.parent, ALLOWLIST)

    def test_unconfigured_matches_original(self):
        r = self.patched_runtime()
        original_path = SOURCE_ROOT / 'tools/delegate_tool_toolsets.py'
        spec = importlib.util.spec_from_file_location('original_scope', original_path)
        original = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(original)
        original_resolver = getattr(original, '_resolve_child_toolsets_legacy', original._resolve_child_toolsets)
        for inherit in (False, True):
            r.cfg.update(inherit_mcp_toolsets=inherit)
            for parent in (r.parent, types.SimpleNamespace(enabled_toolsets=None, valid_tool_names=[]), None):
                for requested in (None, [], ['web'], ALLOWLIST):
                    for role in ('leaf', 'orchestrator'):
                        self.assertEqual(r.scope._resolve_child_toolsets(parent, requested, role),
                                         original_resolver(parent, requested, role))

    def test_empty_intersection_and_bad_config_fail_closed(self):
        r = self.patched_runtime()
        for value in ([], None, 'mcp-google-workspace-ro', [False], [''], [' web'], ['missing']):
            r.cfg.update(child_toolsets=value)
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'child creation refused'):
                r.scope._resolve_child_toolsets(r.parent, None, 'leaf')
        r.cfg.update(child_toolsets=ALLOWLIST)
        with patch.object(r.scope, '_expand_parent_toolsets', side_effect=RuntimeError('resolution broken')):
            with self.assertRaisesRegex(ValueError, 'child creation refused'):
                r.scope._resolve_child_toolsets(r.parent, None, 'leaf')
        with self.assertRaisesRegex(ValueError, 'child creation refused'):
            r.scope._resolve_child_toolsets(r.parent, [], 'leaf')
        r.parent.enabled_toolsets = ['mcp-binance']
        with self.assertRaisesRegex(ValueError, 'empty allowlist intersection'):
            r.scope._resolve_child_toolsets(r.parent, None, 'leaf')

    def test_parent_all_tools_and_composite_intersection(self):
        r = self.patched_runtime()
        r.cfg.update(child_toolsets=ALLOWLIST)
        r.parent.enabled_toolsets = None
        module('model_tools', get_toolset_for_tool=lambda tool: ALLOWLIST[0] if tool in ('gmail_get_ro', 'gmail_search_ro') else None)
        self.assertEqual(r.scope._resolve_child_toolsets(r.parent, None, 'leaf')[0], ALLOWLIST[:1])
        r.cfg.update(child_toolsets=['web', 'terminal', 'browser'], inherit_mcp_toolsets=True)
        r.parent.enabled_toolsets = ['debugging']
        self.assertEqual(r.scope._resolve_child_toolsets(r.parent, None, 'leaf')[0], ['web', 'terminal'])

    def test_model_batch_passes_policy_and_rejects_before_constructor(self):
        r = self.patched_runtime()
        creds = dict.fromkeys(('provider', 'base_url', 'api_key', 'api_mode', 'model'))
        def build():
            return r.dt._build_children([{'goal': 'Search the mailbox'}], [None], creds, top_role='leaf',
                                       max_iterations=6, parent_agent=r.parent, routing_cfg={},
                                       live_deleg_id=None, live_writers=[])
        builder = r.dt._build_child_preserving_parent_tools
        builder.return_value = types.SimpleNamespace()
        r.cfg.update(child_toolsets=ALLOWLIST)
        children, err = build()
        self.assertIsNone(err)
        self.assertEqual(len(children), 1)
        self.assertEqual(builder.call_args.kwargs['toolsets'], ALLOWLIST)
        builder.reset_mock()
        r.parent.valid_tool_names = set()
        self.assertIn('empty intersection', build()[1])
        builder.assert_not_called()
        r.parent.valid_tool_names = {n for ts in r.parent.enabled_toolsets for n in r.toolsets.resolve_toolset(ts)}
        r.cfg.clear()
        self.assertIsNone(build()[1])
        self.assertIsNone(builder.call_args.kwargs['toolsets'])
        builder.reset_mock()
        r.cfg.update(child_toolsets=['missing'])
        self.assertIn('child creation refused', build()[1])
        builder.assert_not_called()
        with patch.object(r.dt, '_load_config', side_effect=ValueError('config parsing failed; child creation refused')):
            self.assertIn('child creation refused', build()[1])
            result = json.loads(r.dt.delegate_task(goal='Search the mailbox', parent_agent=r.parent))
            self.assertIn('child creation refused', result['error'])

    def test_constructed_table_rejects_native_mcp_and_parent_excess(self):
        r = self.patched_runtime()
        names = ['gmail_search_ro', 'gmail_get_ro', 'University_gmail_search_ro']
        def child(extra=None):
            actual = names + ([extra] if extra else [])
            return types.SimpleNamespace(enabled_toolsets=ALLOWLIST.copy(), valid_tool_names=set(actual),
                                         tools=[{'function': {'name': n}} for n in actual], close=Mock())
        r.scope._assert_child_tool_scope(child(), r.parent, ALLOWLIST)
        for extra in ('feishu_doc_read', 'gmail_send', 'binance_order', 'core_write', 'delegate_task'):
            with self.subTest(extra=extra), self.assertRaisesRegex(ValueError, 'constructed tool table rejected'):
                r.scope._assert_child_tool_scope(child(extra), r.parent, ALLOWLIST)
        c = child()
        c.enabled_toolsets.append('feishu_doc')
        with self.assertRaises(ValueError):
            r.scope._assert_child_tool_scope(c, r.parent, ALLOWLIST)
        r.parent.valid_tool_names.remove('gmail_get_ro')
        with self.assertRaisesRegex(ValueError, "parent's available tools"):
            r.scope._assert_child_tool_scope(child(), r.parent, ALLOWLIST)

    def test_constructor_rejection_closes_child_without_running(self):
        r = self.patched_runtime()
        r.cfg.update(child_toolsets=ALLOWLIST)
        c = types.SimpleNamespace(enabled_toolsets=ALLOWLIST, valid_tool_names={'feishu_doc_read'},
                                  tools=[{'function': {'name': 'feishu_doc_read'}}], close=Mock(), run=Mock())
        factory = sys.modules['run_agent'].AIAgent
        factory.side_effect = None
        factory.return_value = c
        with patch.object(r.dt, '_resolve_child_runtime', return_value={'provider': 'offline', 'base_url': None}), \
             patch.object(r.dt, '_build_child_system_prompt', return_value='offline'), \
             patch.object(r.dt, '_build_child_progress_callback', return_value=None), \
             patch.object(r.dt, '_resolve_workspace_hint', return_value=None):
            with self.assertRaisesRegex(ValueError, 'constructed tool table rejected'):
                r.dt._build_child_agent(0, 'Read mail', None, None, None, 6, 1, r.parent)
        self.assertEqual(factory.call_args.kwargs['enabled_toolsets'], ALLOWLIST)
        self.assertEqual(factory.call_args.kwargs['platform'], 'subagent')
        c.close.assert_called_once()
        c.run.assert_not_called()

    def test_model_handler_constructs_only_allowlisted_tools(self):
        r = self.patched_runtime()
        surface = r.native_lazy_surface()
        r.cfg.update(child_toolsets=ALLOWLIST, inherit_mcp_toolsets=True, max_iterations=6)
        factory = sys.modules['run_agent'].AIAgent
        factory.side_effect = lambda **kw: types.SimpleNamespace(
            enabled_toolsets=kw['enabled_toolsets'],
            valid_tool_names={n for ts in kw['enabled_toolsets'] for n in r.toolsets.resolve_toolset(ts)},
            tools=[{'function': {'name': n}} for ts in kw['enabled_toolsets'] for n in r.toolsets.resolve_toolset(ts)],
            close=Mock(), run=Mock())
        creds = dict.fromkeys(('provider', 'base_url', 'api_key', 'api_mode', 'model'))
        r.dt._build_child_preserving_parent_tools.side_effect = r.dt._build_child_agent
        with ExitStack() as stack:
            for name, value in {
                '_resolve_delegation_credentials': creds,
                '_resolve_child_runtime': {'provider': 'offline', 'base_url': None},
                '_build_child_system_prompt': 'offline', '_build_child_progress_callback': None,
                '_resolve_workspace_hint': None, '_apply_child_compression_cap': None,
                '_resolve_child_credential_pool': None, '_capture_origin': ('', '', None, None, False),
                '_run_batch': '{"offline": true}',
            }.items():
                stack.enter_context(patch.object(r.dt, name, return_value=value))
            # Actual registry handler is the normal model-facing fallback path.
            handler = sys.modules['tools.registry'].registry.register.call_args.kwargs['handler']
            for lazy in (False, True):
                surface(r.parent, lazy)
                factory.side_effect = lambda **kw: surface(types.SimpleNamespace(
                    enabled_toolsets=kw['enabled_toolsets'], disabled_toolsets=kw['disabled_toolsets'],
                    close=Mock(), run=Mock()), lazy)
                self.assertEqual(json.loads(handler({'tasks': [{'goal': 'Search the mailbox'}]}, parent_agent=r.parent)),
                                 {'offline': True})
                self.assertTrue(r.dt._run_batch.call_args.args[1])
        self.assertEqual(factory.call_args.kwargs['enabled_toolsets'], ALLOWLIST)
        self.assertEqual(factory.call_args.kwargs['max_iterations'], 6)
        child = r.dt._Batch.call_args.args[1][0][2]
        self.assertEqual(r.scope._effective_session_tool_names(child), {
            'gmail_search_ro', 'gmail_get_ro', 'University_gmail_search_ro', 'University_gmail_get_ro'})
        child.run.assert_not_called()
        print('Offline fixture child toolsets:', child.enabled_toolsets)
        print('Offline fixture child tool table:', sorted(child.valid_tool_names))

    def test_strict_loader_rejects_invalid_yaml_and_stale_fallback(self):
        r = self.patched_runtime()
        self.assertEqual(r.config._load_config(strict=True), {})
        # A tiny YAML adapter lets stdlib-only installations test loader control
        # flow. If PyYAML is installed its actual parser is used instead.
        try:
            import yaml
        except ImportError:
            yaml = module('yaml', safe_load=json.loads)
        home = Path(self.tmp.name) / 'profile'
        home.mkdir()
        module('hermes_constants', get_hermes_home=lambda: home)
        readonly = Mock(return_value={'delegation': {'child_toolsets': ALLOWLIST}})
        module('hermes_cli.config', load_config_readonly=readonly)
        path = home / 'config.yaml'
        with patch.dict(os.environ, {'HERMES_IGNORE_USER_CONFIG': '0'}):
            path.write_text(json.dumps({'delegation': {'child_toolsets': ALLOWLIST}}))
            self.assertEqual(r.config._load_config(strict=True)['child_toolsets'], ALLOWLIST)
            readonly.return_value = {'delegation': {}}
            with self.assertRaisesRegex(ValueError, 'config parsing failed'):
                r.config._load_config(strict=True)
            path.write_text(json.dumps({'delegation': {'child_toolsets': None}}))
            with self.assertRaisesRegex(ValueError, 'config parsing failed'):
                r.config._load_config(strict=True)
            path.write_text('{invalid yaml')
            with self.assertRaisesRegex(ValueError, 'config parsing failed'):
                r.config._load_config(strict=True)
            path.write_text(json.dumps({'delegation': []}))
            with self.assertRaises(ValueError):
                r.config._load_config(strict=True)
            readonly.side_effect = RuntimeError('read failed')
            path.write_text('{}')
            with self.assertRaises(ValueError):
                r.config._load_config(strict=True)

    def test_original_composite_and_scope_unittest_cases(self):
        r = self.patched_runtime()
        suite = unittest.TestSuite()
        for name in ('test_delegate_composite_toolsets', 'test_delegate_toolset_scope'):
            spec = importlib.util.spec_from_file_location(name, self.root / f'tests/tools/{name}.py')
            original = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(original)
            suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(original))
        # The two scope classes are plain classes (pytest style); run their
        # actual methods with stdlib fixtures, alongside 3 original unittest cases.
        original.TestToolsetIntersection().test_strip_blocked_removes_delegation()
        class Capture:
            @staticmethod
            def readouterr():
                return types.SimpleNamespace(out='', err='')
        import io
        from contextlib import redirect_stdout, redirect_stderr
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            original.TestEmitParentConsole().test_routes_through_parent_safe_print_when_available(Capture())
        self.assertEqual(stdout.getvalue(), '')
        self.assertEqual(stderr.getvalue(), '')
        result = unittest.TestResult()
        suite.run(result)
        self.assertEqual(result.testsRun, 3)
        self.assertTrue(result.wasSuccessful(), result.errors + result.failures)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', type=Path, default=DEFAULT_SOURCE)
    args, unittest_args = parser.parse_known_args()
    SOURCE_ROOT = args.source_root.resolve()
    if not (SOURCE_ROOT / 'tools/delegate_tool.py').is_file():
        sys.exit(f'production snapshot missing: {SOURCE_ROOT}')
    print('Offline source:', SOURCE_ROOT, flush=True)
    print('pytest available:', importlib.util.find_spec('pytest') is not None, flush=True)
    unittest.main(argv=[sys.argv[0], *unittest_args])
