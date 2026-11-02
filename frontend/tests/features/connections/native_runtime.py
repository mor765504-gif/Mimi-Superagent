"""Narrow execution of immutable upstream lifecycle methods, not a copied adapter.

Surrounding gateway startup services/status/plugin hooks are isolated fixtures.
Real connect/open/handshake/listen/teardown/disconnect code is compiled from the
pinned source AST unchanged, and uses real aiohttp loopback WebSockets.
"""
import ast
import asyncio
import contextlib
import json
import logging
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import uuid

ROOT = Path(__file__).resolve().parent
PIN = ROOT / 'native_c07501ec'


def load_cache_dependencies():
    # Offline local test environment only. C0 can instead provide an installed
    # Python 3.11 environment with aiohttp/httpx; product has stdlib-only IPC.
    needed = {'aiohttp', 'httpx', 'httpcore', 'anyio', 'certifi', 'idna', 'h11',
              'aiohappyeyeballs', 'aiosignal', 'attr', 'attrs', 'frozenlist',
              'multidict', 'propcache', 'typing_extensions.py', 'yarl', 'sniffio'}
    cache = Path.home() / '.cache/uv/archive-v0'
    if cache.is_dir():
        for entry in sorted(cache.iterdir()):
            if any((entry / name).exists() for name in needed):
                sys.path.append(str(entry))


def methods(filename, classname, names, globals_):
    tree = ast.parse((PIN / filename).read_text())
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == classname)
    selected = [n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names]
    assert {n.name for n in selected} == set(names), (classname, names)
    # Keep bodies and decorators unchanged. Postponed annotations avoid importing
    # unrelated message/media APIs solely for annotation evaluation.
    module = ast.Module(body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0)] + selected, type_ignores=[])
    exec(compile(ast.fix_missing_locations(module), str(PIN / filename), 'exec'), globals_)
    return {n.name: globals_[n.name] for n in selected}


def native_adapter(url, bot='bot-test', mode='ok'):
    load_cache_dependencies()
    import aiohttp
    import httpx
    # Imported HTTP client factory is an unrelated SSRF boundary; construction
    # never sends requests. Native WeCom network uses its actual aiohttp client.
    for name in ('gateway', 'gateway.platforms', 'tools'):
        sys.modules.setdefault(name, ModuleType(name))
    base_module = ModuleType('gateway.platforms.base')
    base_module._ssrf_redirect_guard = lambda *args: None
    sys.modules[base_module.__name__] = base_module
    limits_module = ModuleType('gateway.platforms._http_client_limits')
    limits_module.platform_httpx_limits = lambda: httpx.Limits()
    sys.modules[limits_module.__name__] = limits_module
    safety_module = ModuleType('tools.url_safety')
    safety_module.create_ssrf_safe_async_client = lambda **kwargs: httpx.AsyncClient(trust_env=False, **kwargs)
    sys.modules[safety_module.__name__] = safety_module
    g = dict(asyncio=asyncio, json=json, logger=logging.getLogger('native-wecom'),
             uuid=uuid, aiohttp=aiohttp, gateway_trust_env=lambda: False,
             AIOHTTP_AVAILABLE=True, HTTPX_AVAILABLE=True,
             APP_CMD_SUBSCRIBE='aibot_subscribe', APP_CMD_PING='ping',
             CONNECT_TIMEOUT_SECONDS=2.0, HEARTBEAT_INTERVAL_SECONDS=30.0,
             RECONNECT_BACKOFF=[0.05], NON_RESPONSE_COMMANDS={'aibot_msg_callback'})
    names = ['_startup_failure', 'connect', 'disconnect', '_fail_all', '_cleanup_ws',
             '_teardown', '_open_connection', '_wait_for_handshake', '_listen_loop',
             '_read_events', '_heartbeat_loop', '_fail_pending_responses', '_require_ws',
             '_send_json', '_new_req_id', '_payload_req_id', '_parse_json']
    attrs = methods('plugins__platforms__wecom__adapter.py', 'WeComAdapter', names, g)
    base_g = dict(logger=logging.getLogger('native-base'))
    base = methods('gateway__platforms__base.py', 'BasePlatformAdapter',
                   ['is_connected', '_mark_connected', '_mark_disconnected', '_set_fatal_error'], base_g)
    Base = type('NativeBase', (), dict(base, send_path_degraded=False,
        has_fatal_error=property(lambda self: bool(getattr(self, '_fatal_error_code', None))),
        _write_runtime_status_safe=lambda *args, **kwargs: None))
    # Plugin/send/media hooks cannot generate effects in this isolated fixture.
    attrs.update(_wire_plugin_handlers=lambda *args: None, _fail_reply_queues=lambda *args: None,
                 _handle_frame=lambda *args: None)
    adapter = type('WeComAdapter', (Base,), attrs)()
    adapter.name = 'Wecom'
    adapter._bot_id, adapter._secret, adapter._device_id = bot, 'local-fixture-only', 'fixture-device'
    adapter._ws_url, adapter._running = url, False
    for name in ('_ws', '_session', '_http_client', '_listen_task', '_heartbeat_task'):
        setattr(adapter, name, None)
    for name in ('_chat_workers', '_control_workers', '_chat_queues', '_control_queues', '_pending_responses'):
        setattr(adapter, name, {})
    adapter._dedup = set()
    if mode == 'stop-fail':
        # Fault at the external teardown boundary, preserving native disconnect.
        cleanup = adapter._cleanup_ws
        async def failed_cleanup():
            if adapter._ws is not None:
                raise RuntimeError('local-fixture-only secret must never escape')
            await cleanup()
        adapter._cleanup_ws = failed_cleanup
    return adapter


def native_runner(adapter, patched_startup, patched_shutdown):
    # Execute the actual patched startup and stop methods. All unrelated gateway
    # services are port fixtures; _start_impl itself and injected calls are real.
    import dataclasses
    g = dict(asyncio=asyncio, dataclasses=dataclasses, contextlib=contextlib,
             logger=logging.getLogger('native-runner'))
    auth = methods('gateway__authz_mixin.py', 'GatewayAuthorizationMixin',
        ['_primary_adapters', '_profile_adapters_map', '_authorization_adapter', '_adapters_for_profile',
         '_is_shared_bot_satellite'], g)
    def from_source(source, classname, names):
        tree = ast.parse(source)
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == classname)
        nodes = [n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name in names]
        assert len(nodes) == len(names)
        module = ast.Module(body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')], level=0)] + nodes, type_ignores=[])
        exec(compile(ast.fix_missing_locations(module), '<patched-native-' + classname + '>', 'exec'), g)
        return {n.name: g[n.name] for n in nodes}
    attrs = dict(auth)
    attrs.update(from_source(patched_startup, 'GatewayStartupMixin', ['start', '_start_impl']))
    attrs.update(from_source(patched_shutdown, 'GatewayShutdownMixin', ['stop']))
    Runner = type('GatewayRunner', (), attrs)
    module = ModuleType('gateway.run')
    module.GatewayRunner = Runner
    sys.modules['gateway.run'] = module
    runner = Runner()
    runner.adapters = {'wecom': adapter}
    runner._primary_profile_name, runner._profile_adapters = 'private', {}
    runner.config = SimpleNamespace(multiplex_profiles=False)
    runner._stop_task, runner._running = None, False
    runner.delivery_router = SimpleNamespace(adapters={})
    def no(*args): pass
    async def ano(*args): pass
    async def false(*args): return False
    for name in ('_start_install_faulthandler', '_start_startup_warmup', '_wire_teams_pipeline_runtime',
                 '_install_plugin_message_injector', '_update_runtime_status', '_start_spawn_background_watchers'):
        setattr(runner, name, no)
    for name in ('_start_log_startup_environment', '_start_recover_previous_run', '_run_free_tier_bootstrap',
                 '_start_finish_wiring', '_start_flush_runtime_status'):
        setattr(runner, name, ano)
    runner._abort_startup_if_shutdown_requested = false
    runner._start_check_access_policy = lambda: False
    async def prefilter(): return False, 1, set(), []
    async def connect_pending(*args): return []
    async def aggregate(*args): return 1
    async def secondary(*args): return False, 1
    runner._start_prefilter_platforms, runner._start_connect_pending = prefilter, connect_pending
    runner._start_aggregate_connect_results, runner._start_secondary_profiles = aggregate, secondary
    runner._start_handle_no_connections = lambda *args: False
    runner._serving_state = lambda: 'running'
    async def stop_impl(self):
        for group in [self.adapters] + list(self._profile_adapters.values()):
            for owned in group.values():
                await owned.disconnect()
        self._running = False
    Runner._stop_impl = stop_impl
    return runner


async def gateway_process(directory, mode, ready):
    directory = Path(directory)
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / '.local/backend'))
    from deploy.hermes.ui26_connections_bridge import install
    install(directory)
    # Import the helper as the exact native patched module path.
    import importlib.util
    spec = importlib.util.spec_from_file_location('gateway.ui26_connections_bridge', directory / 'gateway/ui26_connections_bridge.py')
    bridge = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = bridge
    spec.loader.exec_module(bridge)
    load_cache_dependencies()
    from aiohttp import web
    provider_counts = {'auth': 0, 'closed': 0}
    async def websocket(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        async for msg in ws:
            body = json.loads(msg.data)
            assert body['cmd'] in ('aibot_subscribe', 'ping'), 'real sends forbidden'
            if body['cmd'] == 'aibot_subscribe':
                provider_counts['auth'] += 1
                valid = body['body']['bot_id'] in ('bot-test', 'bot-office') and body['body']['secret'] == 'local-fixture-only'
                await ws.send_json(dict(headers=body['headers'], errcode=0 if valid and mode != 'reject' else 40001))
        provider_counts['closed'] += 1
        return ws
    app = web.Application()
    app.router.add_get('/ws', websocket)
    provider = web.AppRunner(app, access_log=None)
    await provider.setup()
    site = web.TCPSite(provider, '127.0.0.1', 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    adapter = native_adapter('http://127.0.0.1:%s/ws' % port, mode=mode)
    if mode == 'missing-credentials': adapter._secret = ''
    runner = native_runner(adapter, (directory / 'gateway/run_startup.py').read_text(),
                           (directory / 'gateway/run_shutdown.py').read_text())
    config_module = ModuleType('gateway.config')
    config_module.Platform = SimpleNamespace(WECOM='wecom')
    sys.modules['gateway.config'] = config_module
    if mode == 'two-profiles':
        office = native_adapter('http://127.0.0.1:%s/ws' % port, bot='bot-office')
        runner._profile_adapters = {'office': {'wecom': office}}
    if mode == 'missing-profile': runner.adapters = {}
    if mode == 'wrong-bot': adapter._bot_id = 'other-bot'
    await runner.start()
    ready.send({'pid': __import__('os').getpid(), 'provider_port': port})
    try:
        while not ready.poll():
            await asyncio.sleep(0.02)
        command = ready.recv()
        if command == 'stop':
            try:
                await runner.stop()
            except RuntimeError:
                if mode != 'stop-fail': raise
            ready.send(dict(provider_counts, bridge_closed=not (directory / 'bridge.sock').exists()))
    finally:
        # Deterministic fixture cleanup even when a negative native teardown fails.
        if adapter._ws and not adapter._ws.closed: await adapter._ws.close()
        if adapter._session and not adapter._session.closed: await adapter._session.close()
        if adapter._http_client: await adapter._http_client.aclose()
        await provider.cleanup()


def child_main(directory, mode, ready):
    import os
    # No real credentials or home configuration read by fixture setup.
    os.environ['UI26_CONNECTIONS_BRIDGE_CONFIG'] = str(Path(directory) / 'bridge.json')
    try:
        asyncio.run(gateway_process(directory, mode, ready))
    except Exception as exc:
        import traceback
        traceback.print_exc()
        ready.send({'startup_error': type(exc).__name__, 'code': getattr(exc, 'code', None)})
