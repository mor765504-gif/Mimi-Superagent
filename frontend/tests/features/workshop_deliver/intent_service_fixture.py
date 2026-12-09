"""JSON stdio harness, actual App routes and existing isolated Core/P1/P3 fixtures.
P6 tree/head and U19 acceptance remain the original labelled fixture. No Git.
"""
from dataclasses import replace
import importlib.util
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[4]
# Same canonical/paired Core marker contract as the existing candidate fixtures.
BACKEND = ROOT if (ROOT / 'core/assisthub_core/server.py').is_file() else ROOT / 'backend'
for required in ('core/assisthub_core/server.py', 'tests/ui26/workshop_deliver/test_delivery.py', 'core/tests/test_ui26_mimi_feed_state.py'):
    if not (BACKEND / required).is_file():
        raise ValueError('Missing paired fixture source: ' + str(BACKEND / required))
sys.path[:0] = [str(BACKEND), str(BACKEND/'core'), str(ROOT/'frontend')]
delivery_spec = importlib.util.spec_from_file_location('delivery_fixture', BACKEND/'tests/ui26/workshop_deliver/test_delivery.py')
delivery_module = importlib.util.module_from_spec(delivery_spec)
delivery_spec.loader.exec_module(delivery_module)
DeliveryTests = delivery_module.DeliveryTests
from engineering.parallel_control.ui26_workshop_deliver import DeliveryService
from engineering.parallel_control.integration import Integration
from assisthub_core.feed_state import FeedStateService
from assisthub_core.store import Store
from server.app import App, Request
from server.features.workshop_deliver.feature import register as register_delivery
from server.features.mimi_feed_state.feature import register as register_feed

spec = importlib.util.spec_from_file_location('feed_fixture', BACKEND/'core/tests/test_ui26_mimi_feed_state.py')
feed_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(feed_module)
feed = feed_module.FeedStateTests()
feed.setUp()
fx = DeliveryTests('test_accepted_is_not_delivered_then_real_effect_and_readback')
fx.setUp()
identity = dict(fx.identity)
app = App(root=ROOT/'frontend', services={'workshop_control': fx.delivery,
    'workshop_deliver_repo_id': 'r', 'mimi_feed_state': feed.service})
app.set_auth_provider(lambda request: identity)
register_delivery(app)
register_feed(app)


def restore_manager():
    # Same restoration seam as DeliveryTests' restart case. No finalizer rebinding
    # on a live Integration that already holds a finalization receipt.
    fx.manager = Integration(fx.root, repo_id='r', controller_epoch=1)
    fx.addCleanup(fx.manager._temp.cleanup)
    fx.manager._runs[fx.run.run_id] = fx.run
    fx.manager._active = fx.run.run_id
    fx.manager._records[fx.run.run_id] = tuple(fx.evidence)
    fx.manager._head = fx.version.read_text
    fx.manager._tree_matches = lambda run: True
    fx.manager._git = lambda *args, **kwargs: fx.fail('Git execution forbidden')


def control(command):
    global app
    op = command['op']
    if op == 'restart':
        feed.store.close()
        feed.store = Store(feed.path/'core.db', feed.path/'blobs')
        feed.service = FeedStateService(feed.store, feed_module.ContentFixture())
        app.services['mimi_feed_state'] = feed.service
        fx.port.close()
        fx.port = fx.make_port()
        restore_manager()
        fx.binding = fx.make_binding()
        fx.delivery = DeliveryService((fx.binding,))
        app = App(root=ROOT/'frontend', services={'workshop_control': fx.delivery,
            'workshop_deliver_repo_id': 'r', 'mimi_feed_state': feed.service})
        app.set_auth_provider(lambda request: identity)
        register_delivery(app)
        register_feed(app)
    elif op == 'next':
        for name in ('deliver', 'executor'):
            grant = fx.auth.grants[name]
            fx.auth.bind_grant(replace(grant, operation_ids=(*grant.operation_ids, 'run2')))
        fx.port.close()
        fx.action = replace(fx.action, argv=tuple(arg.replace("write_text('v2')", "write_text('v3')") for arg in fx.action.argv))
        fx.port = fx.make_port()
        fx.run = replace(fx.run, run_id='run2', base_sha='v2', target_sha='v2', candidate_sha='v3', combined_sha='v3')
        restore_manager()
        fx.evidence = fx.manager.verify_candidate(fx.run)
        fx.binding = fx.make_binding()
        fx.delivery = DeliveryService((fx.binding,))
        app.services['workshop_control'] = fx.delivery
    elif op == 'permission':
        identity['principal'] = 'owner' if command['allowed'] else 'denied'
    elif op == 'readback':
        fx.can_read = command['allowed']
    elif op == 'version':
        fx.version.write_text(command['value'])
    elif op == 'stats':
        count = fx.root/'count'
        return {'launches': count.read_text().splitlines() if count.exists() else [],
                'feed_requests': feed.store.conn.execute('select count(*) from feed_state_requests').fetchone()[0],
                'version': fx.version.read_text()}
    else:
        raise ValueError(op)
    return {'ok': True}


try:
    for line in sys.stdin:
        try:
            command = json.loads(line)
            if 'op' in command:
                result = control(command)
            else:
                path, _, query = command['path'].partition('?')
                from urllib.parse import parse_qs
                status, result = app.handle(Request(command.get('method', 'GET'), path,
                    parse_qs(query), {}, command.get('body')))
                if status >= 400:
                    raise RuntimeError(json.dumps({'status': status, **result['error']}))
            print(json.dumps({'result': result}), flush=True)
        except Exception as exc:
            try:
                error = json.loads(str(exc))
            except (ValueError, TypeError):
                error = {'status': getattr(exc, 'status', 500), 'code': getattr(exc, 'code', type(exc).__name__), 'message': str(exc)}
            print(json.dumps({'error': error}), flush=True)
finally:
    feed.tearDown()
    fx.doCleanups()
