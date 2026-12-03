import importlib.util
import asyncio
import os
import sys
import importlib
import threading
from copy import deepcopy
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

spec = importlib.util.spec_from_file_location('takeover', Path(__file__).parents[2] / 'adapters/browser_runtime/takeover.py')
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def ref():
    return dict(customer_domain='domain', identity='agent', profile_ref='profile',
                runtime_instance='runtime', generation=1, control_owner='agent')


class Authority:
    def __init__(self):
        self.ref = ref()
        self.lock = threading.Lock()

    def execute(self, request, effect=None):
        with self.lock:
            old = request['session']
            op, actor = request['operation'], request['actor']
            reason = ('stale' if old != self.ref else
                      'not_owner' if op in ('input', 'release') and actor != old['control_owner'] else
                      'already_owner' if op == 'takeover' and actor == old['control_owner'] else None)
            value = None
            if reason is None:
                if effect:
                    value = effect()
                if op in ('takeover', 'release'):
                    self.ref = deepcopy(old)
                    self.ref['generation'] += 1
                    self.ref['control_owner'] = actor if op == 'takeover' else old['identity']
            return {'outcome': 'denial' if reason else 'success', 'reason': reason,
                    'session': deepcopy(self.ref)}, value


class Browser:
    def __init__(self):
        self.calls = []
        self.fail = False

    def capture(self, session):
        self.calls.append(('capture', session))
        return b'frame'

    def input(self, session, event):
        if self.fail:
            raise RuntimeError('input failed')
        self.calls.append((event, session))


def test_on_demand_and_owner_exclusion():
    a, b = Authority(), Browser()
    t = module.Takeover(a, b)
    assert b.calls == []
    assert t.preview('human', ref())[1] == b'frame'
    human = t.takeover('human', ref())['session']
    assert t.input('agent', human, 'click')[0]['reason'] == 'not_owner'
    assert t.input('human', human, 'click')[0]['outcome'] == 'success'
    assert b.calls[-1] == ('click', human)
    agent = t.release('human', human)['session']
    assert agent['control_owner'] == 'agent' and agent['generation'] == 3
    assert t.input('human', human, 'late')[0]['reason'] == 'stale'


def test_disconnect_is_fenced_and_repeat_safe():
    a, b = Authority(), Browser()
    t = module.Takeover(a, b)
    human = t.takeover('human', ref())['session']
    agent = t.disconnect('human', human)['session']
    next_human = t.takeover('other', agent)['session']
    assert t.disconnect('human', human)['reason'] == 'stale'
    assert a.ref == next_human


def test_effect_failure_does_not_change_authority_and_recovers():
    a, b = Authority(), Browser()
    t = module.Takeover(a, b)
    b.fail = True
    with pytest.raises(RuntimeError):
        t.input('agent', ref(), 'click')
    assert a.ref == ref()
    b.fail = False
    assert t.input('agent', ref(), 'click')[0]['outcome'] == 'success'


def test_competing_takeovers_only_one_wins():
    a, b = Authority(), Browser()
    t = module.Takeover(a, b)
    barrier = threading.Barrier(3)
    results = []
    def claim(actor):
        barrier.wait()
        results.append(t.takeover(actor, ref()))
    threads = [threading.Thread(target=claim, args=(actor,)) for actor in ('human1', 'human2')]
    for thread in threads:
        thread.start()
    barrier.wait()
    for thread in threads:
        thread.join()
    assert sorted(r['outcome'] for r in results) == ['denial', 'success']
    assert a.ref['generation'] == 2


def test_async_engine_and_cb_contract():
    """Exercise the actual BR01 class and C-B fixture with an async fence."""
    engine_path = os.environ.get('BR03_ENGINE_PATH')
    contract_path = os.environ.get('BR03_CB_PATH')
    def load(name, path):
        s = importlib.util.spec_from_file_location(name, path)
        m = importlib.util.module_from_spec(s)
        s.loader.exec_module(m)
        return m
    if engine_path:
        engine_module = load('br01_engine', engine_path)
        assert Path(engine_module.__file__).resolve() == Path(engine_path).resolve()
    else:
        engine_module = importlib.import_module('adapters.browser_runtime.engine')
        assert Path(engine_module.__file__).resolve() == Path(__file__).resolve().parents[2] / 'adapters/browser_runtime/engine.py'
    if contract_path:
        # Load the explicit file even if the main contract was imported earlier.
        cb = load('assisthub_core._br03_contract_override', contract_path)
        assert Path(cb.__file__).resolve() == Path(contract_path).resolve()
    else:
        cb = importlib.import_module('assisthub_core.enterprise_contracts')
        assert Path(cb.__file__).resolve() == Path(__file__).resolve().parents[2] / 'core/assisthub_core/enterprise_contracts.py'
    opaque = lambda n: 'opaque:' + format(n, '032x')
    initial = dict(customer_domain=opaque(1), identity=opaque(2), profile_ref=opaque(3),
                   runtime_instance=opaque(4), generation=1, control_owner=opaque(2))

    async def exercise():
        from adapters.browser_runtime.wpe_driver import InMemoryWPEBackend, WPENativeDriver
        backend = InMemoryWPEBackend()
        backend.screenshot = AsyncMock(return_value=b'png')
        backend.click = AsyncMock(return_value={'clicked': [1, 2]})
        backend.key = AsyncMock(return_value={'key': 'Enter'})
        backend.close = AsyncMock(return_value=None)
        driver = WPENativeDriver(backend=backend)
        await driver.start()
        engine = engine_module.BrowserEngine(driver)
        fence = module.AtomicSessionAuthority(initial, engine, cb.validate_cb_operational_request,
                                              cb.validate_cb_result, cb.CB_VERSION)
        bound = engine_module.BoundBrowserSession(engine, fence, initial,
                                                 cb.validate_cb_operational_request, cb.validate_cb_result)
        t = module.AsyncTakeover(fence, engine, initial['runtime_instance'])
        assert not backend.screenshot.await_count
        assert (await t.preview(opaque(5), initial))[1] == b'png'
        results = await asyncio.gather(t.takeover(opaque(5), initial), t.takeover(opaque(6), initial))
        winner = next(r for r in results if r['outcome'] == 'success')
        assert sorted(r['outcome'] for r in results) == ['failure', 'success']
        human = winner['session']
        actor = human['control_owner']
        assert (await t.click(initial['identity'], human, 1, 2))[0]['reason'] == 'not_owner'
        await t.click(actor, human, 1, 2)
        await t.key(actor, human, 'Enter')
        backend.click.assert_awaited_once_with(1, 2)
        backend.key.assert_awaited_once_with('Enter')
        entered, finish = asyncio.Event(), asyncio.Event()
        async def delayed_key(_key):
            entered.set()
            await finish.wait()
        backend.key.side_effect = delayed_key
        pending_input = asyncio.create_task(bound.key(actor, human, 'B'))
        await entered.wait()
        pending_release = asyncio.create_task(t.disconnect(actor, human))
        await asyncio.sleep(0)
        assert not pending_release.done()
        finish.set()
        await pending_input
        agent = (await pending_release)['session']
        assert (await t.click(actor, human, 3, 4))[0]['reason'] == 'stale'
        assert (await t.disconnect(actor, human))['reason'] == 'stale'
        assert backend.click.await_count == 1
        with pytest.raises(ValueError):
            await t.preview(actor, dict(agent, runtime_instance=opaque(99)))
        result, _ = await t.close(initial['identity'], agent)
        assert result['closed'] and result['session']['generation'] == 4
        backend.close.assert_awaited_once()
        assert (await t.key(initial['identity'], agent, 'A'))[0]['reason'] == 'stale'
        assert backend.key.await_count == 2
        assert (await fence.query())['closed'] is True

        # A cleanup error may follow a partial close: keep the last confirmed
        # reference and reject further work until the host reconciles it.
        broken_backend = InMemoryWPEBackend()
        broken_backend.close = AsyncMock(side_effect=RuntimeError('partial close'))
        broken_driver = WPENativeDriver(backend=broken_backend)
        await broken_driver.start()
        broken_engine = engine_module.BrowserEngine(broken_driver)
        uncertain = module.AtomicSessionAuthority(initial, broken_engine, cb.validate_cb_operational_request,
                                                  cb.validate_cb_result, cb.CB_VERSION)
        u = module.AsyncTakeover(uncertain, broken_engine, initial['runtime_instance'])
        result, _ = await u.close(initial['identity'], initial)
        assert result['outcome'] == 'unknown' and result['reason'] == 'unavailable'
        assert (await uncertain.query()) == dict(session=initial, closed=False, status='unknown')
        assert (await u.close(initial['identity'], initial))[0]['outcome'] == 'unknown'
        assert (await u.key(initial['identity'], initial, 'C'))[0]['outcome'] == 'unknown'
        broken_backend.close.assert_awaited_once()
        with pytest.raises(ValueError):
            module.AsyncTakeover(uncertain, engine, initial['runtime_instance'])

        cancel_backend = InMemoryWPEBackend()
        cancel_backend.key = AsyncMock(side_effect=delayed_key)
        cancel_driver = WPENativeDriver(backend=cancel_backend)
        await cancel_driver.start()
        cancel_engine = engine_module.BrowserEngine(cancel_driver)
        cancel_fence = module.AtomicSessionAuthority(initial, cancel_engine, cb.validate_cb_operational_request,
                                                     cb.validate_cb_result, cb.CB_VERSION)
        cancel_t = module.AsyncTakeover(cancel_fence, cancel_engine, initial['runtime_instance'])
        entered.clear()
        finish.clear()
        task = asyncio.create_task(cancel_t.key(initial['identity'], initial, 'D'))
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert (await cancel_fence.query())['status'] == 'unknown'
        assert (await cancel_t.release(initial['identity'], initial))['outcome'] == 'unknown'

        # Input validation EnvironmentTransportError(400) does NOT latch _unknown.
        valid_backend = InMemoryWPEBackend()
        valid_driver = WPENativeDriver(backend=valid_backend)
        await valid_driver.start()
        valid_engine = engine_module.BrowserEngine(valid_driver)
        valid_fence = module.AtomicSessionAuthority(initial, valid_engine, cb.validate_cb_operational_request,
                                                    cb.validate_cb_result, cb.CB_VERSION)
        valid_t = module.AsyncTakeover(valid_fence, valid_engine, initial['runtime_instance'])
        with pytest.raises(engine_module.EnvironmentTransportError) as unsupported_err:
            await valid_t.key(initial['identity'], initial, 'UnsupportedKeyChord')
        assert unsupported_err.value.status == 400
        assert unsupported_err.value.code == 'WPE_OPERATION_UNSUPPORTED'
        assert (await valid_fence.query())['status'] == 'confirmed'
        assert (await valid_t.key(initial['identity'], initial, 'Enter'))[0]['outcome'] == 'success'

        def reject_result(_result, _request):
            raise ValueError('result validation failed')
        invalid = module.AtomicSessionAuthority(initial, engine, cb.validate_cb_operational_request,
                                                reject_result, cb.CB_VERSION)
        invalid_t = module.AsyncTakeover(invalid, engine, initial['runtime_instance'])
        with pytest.raises(ValueError, match='result validation failed'):
            await invalid_t.preview(initial['identity'], initial)
        assert (await invalid.query())['status'] == 'unknown'
    asyncio.run(exercise())
