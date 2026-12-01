import json
import multiprocessing
from pathlib import Path

import pytest

from adapters.browser_runtime.profiles import ProfileError, ProfileManager


class Credentials:
    def resolve(self, reference, identity):
        if reference == 'revoked':
            raise ValueError('sensitive provider error')
        return object()


class Engine:
    def __init__(self):
        self.recovered = []
        self.fail_stop = False
        self.fail_start = False

    def start(self, directory, handle):
        if self.fail_start:
            raise RuntimeError('uncertain')
        return 'opaque-instance'

    def stop(self, instance):
        if self.fail_stop:
            raise RuntimeError('uncertain')

    def recover(self, instance):
        self.recovered.append(instance)


def attempt(root, queue):
    try:
        ProfileManager(Path(root), Credentials(), Engine()).open('profile', 'alice', 'ref')
    except ProfileError as e:
        queue.put(str(e))
    else:
        queue.put('unexpected acquisition')


def test_process_lock_and_restart(tmp_path):
    engine = Engine()
    manager = ProfileManager(tmp_path, Credentials(), engine)
    lease = manager.open('profile', 'alice', 'ref')
    ctx = multiprocessing.get_context('spawn')
    queue = ctx.Queue()
    process = ctx.Process(target=attempt, args=(str(tmp_path), queue))
    process.start()
    process.join(10)
    assert process.exitcode == 0
    assert queue.get(timeout=2) == 'profile busy'
    lease.close()
    lease.close()
    manager.open('profile', 'alice', 'ref').close()


def test_identity_and_revoked_reference(tmp_path):
    manager = ProfileManager(tmp_path, Credentials(), Engine())
    manager.open('profile', 'alice', 'ref').close()
    with pytest.raises(ProfileError, match='another identity'):
        manager.open('profile', 'bob', 'ref')
    with pytest.raises(ProfileError, match='credential reference unavailable') as exc:
        manager.open('other', 'alice', 'revoked')
    assert 'sensitive' not in str(exc.value)
    manager.open('other', 'alice', 'ref').close()


def test_failed_stop_recovered_before_restart(tmp_path):
    engine = Engine()
    manager = ProfileManager(tmp_path, Credentials(), engine)
    lease = manager.open('profile', 'alice', 'ref')
    engine.fail_stop = True
    with pytest.raises(ProfileError, match='recovery required'):
        lease.close()
    engine.fail_stop = False
    manager.open('profile', 'alice', 'ref').close()
    assert engine.recovered == ['opaque-instance']


def test_uncertain_start_fails_closed(tmp_path):
    engine = Engine()
    engine.fail_start = True
    manager = ProfileManager(tmp_path, Credentials(), engine)
    with pytest.raises(ProfileError, match='outcome unknown'):
        manager.open('profile', 'alice', 'ref')
    engine.fail_start = False
    with pytest.raises(ProfileError, match='interrupted start'):
        manager.open('profile', 'alice', 'ref')
    state = next(tmp_path.glob('*/.profile-state.json'))
    assert json.loads(state.read_text())['status'] == 'starting'


def crash_with_lease(root, queue):
    import os
    manager = ProfileManager(Path(root), Credentials(), Engine())
    manager.open('profile', 'alice', 'ref')
    queue.put('active')
    queue.close()
    queue.join_thread()
    os._exit(23)


def test_crash_releases_lock_and_recovers_instance(tmp_path):
    ctx = multiprocessing.get_context('spawn')
    queue = ctx.Queue()
    process = ctx.Process(target=crash_with_lease, args=(str(tmp_path), queue))
    process.start()
    assert queue.get(timeout=10) == 'active'
    process.join(10)
    assert process.exitcode == 23
    engine = Engine()
    ProfileManager(tmp_path, Credentials(), engine).open('profile', 'alice', 'ref').close()
    assert engine.recovered == ['opaque-instance']

# Use repository modules by default; explicit snapshot overrides remain available.
import asyncio
import hashlib
import importlib
import importlib.util
import os
import sys
import types
from copy import deepcopy
from unittest.mock import AsyncMock, Mock

from adapters.browser_runtime.profiles import AsyncProfileManager


def _dependencies():
    if 'BR01_ENGINE_SNAPSHOT' in os.environ:
        engine_path = os.environ['BR01_ENGINE_SNAPSHOT']
        spec = importlib.util.spec_from_file_location('br01_frozen_engine', engine_path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    else:
        from adapters.browser_runtime import engine as module
    if 'CB_CORE_SNAPSHOT' in os.environ:
        package_dir = Path(os.environ['CB_CORE_SNAPSHOT']) / 'assisthub_core'
        if not (package_dir / 'enterprise_contracts.py').is_file() or not (package_dir / 'contracts.py').is_file():
            raise FileNotFoundError('C-B snapshot package unavailable')
        package_name = '_br02_cb_' + hashlib.sha256(str(package_dir.resolve()).encode()).hexdigest()
        if package_name not in sys.modules:
            package = types.ModuleType(package_name)
            package.__path__ = [str(package_dir)]
            package.__package__ = package_name
            sys.modules[package_name] = package
        cb = importlib.import_module(package_name + '.enterprise_contracts')
    else:
        from core.assisthub_core import enterprise_contracts as cb
    return module, cb


def token(n):
    return 'opaque:' + format(n, '032x')


def reference():
    return dict(customer_domain=token(1), identity=token(2), profile_ref=token(3),
                runtime_instance=token(4), generation=1, control_owner=token(2))


class FixtureAuthority:
    def __init__(self, cb, ref):
        self.cb, self.ref, self.closed = cb, deepcopy(ref), False
        self.lock = asyncio.Lock()

    async def execute(self, request, effect=None):
        async with self.lock:
            class State:
                def __init__(self, ref, closed):
                    self.ref, self.closed = deepcopy(ref), closed
                def current(self): return deepcopy(self.ref), self.closed
                def apply(self, ref, closed): self.ref, self.closed = deepcopy(ref), closed
            pending = State(self.ref, self.closed)
            result = self.cb.cb_fixture_operation(pending, request)
            value = await effect() if result['outcome'] == 'success' and effect else None
            self.ref, self.closed = pending.ref, pending.closed
            return result, value


def make_async_manager(root, ref, recover=None):
    br, cb = _dependencies()
    from adapters.browser_runtime.wpe_driver import InMemoryWPEBackend, WPENativeDriver
    backend = InMemoryWPEBackend()
    backend.screenshot = AsyncMock(return_value=b'png')
    backend.click = AsyncMock(return_value={'clicked': [1, 2]})
    backend.key = AsyncMock(return_value={'key': 'Enter'})
    backend.close = AsyncMock(return_value=None)
    authority = FixtureAuthority(cb, ref)
    launched = []
    async def launch(directory, handle, instance):
        launched.append((directory, handle, instance))
        driver = WPENativeDriver(backend=backend, profile_dir=directory)
        return br.BrowserEngine(driver)
    manager = AsyncProfileManager(root, Credentials(), launch, recover, br.BoundBrowserSession,
                                  authority, cb.validate_cb_operational_request, cb.validate_cb_result)
    return manager, authority, launched, backend, cb


def test_async_real_engine_lock_and_cb_fence(tmp_path):
    async def run():
        ref = reference()
        manager, authority, launched, backend, cb = make_async_manager(tmp_path, ref)
        lease = await manager.open(ref, token(2), 'ref')
        assert launched[0][0].parent == tmp_path
        assert launched[0][2] == ref['runtime_instance']
        ctx = multiprocessing.get_context('spawn')
        queue = ctx.Queue()
        # The synchronous worker hashes the same profile reference for its real flock.
        process = ctx.Process(target=attempt_ref, args=(str(tmp_path), ref['profile_ref'], queue))
        process.start()
        process.join(10)
        assert process.exitcode == 0 and queue.get(timeout=2) == 'profile busy'
        result, data = await lease.screenshot(token(2), ref)
        assert result['outcome'] == 'success' and data == b'png'
        denied, _ = await lease.click(token(5), ref, 1, 2)
        assert denied['reason'] == 'not_owner'
        backend.click.assert_not_awaited()
        next_ref = dict(ref, generation=2)
        authority.ref = next_ref
        with pytest.raises(cb.ContractError, match='stale'):
            await lease.key(token(2), ref, 'Enter')
        backend.key.assert_not_awaited()
        await lease.key(token(2), next_ref, 'Enter')
        backend.key.assert_awaited_once_with('Enter')
        result = await lease.close(token(2), next_ref)
        assert result['closed'] is True
        backend.close.assert_awaited_once()
        with pytest.raises(ProfileError, match='lease closed'):
            await lease.screenshot(token(2), result['session'])
        closed_request = dict(operation='input', actor=token(2),
                              session=result['session'], closed=True)
        class ClosedState:
            def current(self): return deepcopy(result['session']), True
            def apply(self, *_): raise AssertionError('closed session changed')
        closed_result = cb.cb_fixture_operation(ClosedState(), closed_request)
        cb.validate_cb_result(closed_result, closed_request)
        assert closed_result['reason'] == 'closed'
        with pytest.raises(cb.ContractError, match='stale'):
            await manager.open(result['session'], token(2), 'ref')
        assert len(launched) == 1
    asyncio.run(run())


def attempt_ref(root, profile, queue):
    try:
        ProfileManager(Path(root), Credentials(), Engine()).open(profile, 'alice', 'ref')
    except ProfileError as exc:
        queue.put(str(exc))
    else:
        queue.put('unexpected acquisition')


def test_async_crash_unknown_never_relaunches(tmp_path):
    async def run():
        ref = reference()
        manager, _, launched, _, _ = make_async_manager(tmp_path, ref)
        ctx = multiprocessing.get_context('spawn')
        queue = ctx.Queue()
        process = ctx.Process(target=async_crash_with_lease, args=(str(tmp_path), queue))
        process.start()
        assert queue.get(timeout=10) == 'active'
        process.join(10)
        assert process.exitcode == 23
        with pytest.raises(ProfileError, match='recovery outcome unknown'):
            await manager.open(ref, token(2), 'ref')
        assert not launched
        assert json.loads(next(tmp_path.glob('*/.profile-state.json')).read_text())['status'] == 'active'
    asyncio.run(run())


def async_crash_with_lease(root, queue):
    async def run():
        ref = reference()
        manager, _, _, _, _ = make_async_manager(Path(root), ref)
        lease = await manager.open(ref, token(2), 'ref')
        queue.put('active')
        queue.close()
        queue.join_thread()
        assert lease._lock is not None
        os._exit(23)
    asyncio.run(run())


def test_async_denied_or_stale_open_never_launches(tmp_path):
    async def run():
        ref = reference()
        manager, authority, launched, _, cb = make_async_manager(tmp_path, ref)
        with pytest.raises(ProfileError, match='not authorized'):
            await manager.open(ref, token(5), 'ref')
        authority.ref = dict(ref, generation=2)
        with pytest.raises(cb.ContractError, match='stale'):
            await manager.open(ref, token(2), 'ref')
        assert not launched
    asyncio.run(run())


def test_async_uncertain_start_does_not_retry(tmp_path):
    async def run():
        ref = reference()
        manager, _, _, _, _ = make_async_manager(tmp_path, ref)
        calls = []
        async def launch(directory, handle, instance):
            calls.append(instance)
            raise RuntimeError('unknown effect')
        manager.launch = launch
        with pytest.raises(ProfileError, match='start outcome unknown'):
            await manager.open(ref, token(2), 'ref')
        with pytest.raises(ProfileError, match='recovery outcome unknown'):
            await manager.open(ref, token(2), 'ref')
        assert calls == [ref['runtime_instance']]
        assert json.loads(next(tmp_path.glob('*/.profile-state.json')).read_text())['status'] == 'starting'
    asyncio.run(run())


def test_async_failed_close_requires_confirmed_recovery(tmp_path):
    async def run():
        ref = reference()
        calls = []
        async def recover(instance): calls.append(instance)
        manager, authority, launched, backend, _ = make_async_manager(tmp_path, ref, recover)
        lease = await manager.open(ref, token(2), 'ref')
        backend.close.side_effect = RuntimeError('partial')
        with pytest.raises(RuntimeError, match='partial'):
            await lease.close(token(2), ref)
        assert json.loads(next(tmp_path.glob('*/.profile-state.json')).read_text())['status'] == 'active'
        async def reconcile(instance):
            assert instance == ref['runtime_instance']
            return True
        await lease.recover_unknown(reconcile)
        new_ref = dict(ref, runtime_instance=token(6))
        authority.ref = deepcopy(new_ref)
        backend.close.side_effect = None
        lease2 = await manager.open(new_ref, token(2), 'ref')
        assert calls == [ref['runtime_instance']] and len(launched) == 2
        await lease2.close(token(2), new_ref)
    asyncio.run(run())


def make_atomic_manager(root, ref, recover=None):
    br, cb = _dependencies()
    from adapters.browser_runtime.wpe_driver import InMemoryWPEBackend, WPENativeDriver
    if 'BR03_AUTHORITY_SNAPSHOT' in os.environ:
        path = os.environ['BR03_AUTHORITY_SNAPSHOT']
        spec = importlib.util.spec_from_file_location('br03_frozen_authority', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    else:
        from adapters.browser_runtime import takeover as module
    backend = InMemoryWPEBackend()
    backend.close = AsyncMock(return_value=None)
    driver = WPENativeDriver(backend=backend)
    engine = br.BrowserEngine(driver)
    authority = module.AtomicSessionAuthority(ref, engine, cb.validate_cb_operational_request,
                                              cb.validate_cb_result, cb.CB_VERSION)
    launched = []
    async def launch(directory, handle, instance):
        launched.append(instance)
        return engine
    manager = AsyncProfileManager(root, Credentials(), launch, recover, br.BoundBrowserSession,
                                  authority, cb.validate_cb_operational_request, cb.validate_cb_result)
    return manager, authority, launched, backend


def assert_other_process_busy(root, profile):
    ctx = multiprocessing.get_context('spawn')
    queue = ctx.Queue()
    process = ctx.Process(target=attempt_ref, args=(str(root), profile, queue))
    process.start()
    process.join(10)
    assert process.exitcode == 0
    assert queue.get(timeout=2) == 'profile busy'
    queue.close()
    queue.join_thread()


def test_atomic_close_cancelled_waiter_preserves_owner_lock(tmp_path):
    async def run():
        ref = reference()
        manager, authority, _, backend = make_atomic_manager(tmp_path, ref)
        entered, proceed = asyncio.Event(), asyncio.Event()
        async def slow_close():
            entered.set()
            await proceed.wait()
        backend.close.side_effect = slow_close
        lease = await manager.open(ref, token(2), 'ref')
        owner = asyncio.create_task(lease.close(token(2), ref))
        await entered.wait()
        waiter = asyncio.create_task(lease.close(token(2), ref))
        await asyncio.sleep(0)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        assert_other_process_busy(tmp_path, ref['profile_ref'])
        assert json.loads(lease._path.read_text())['status'] == 'active'
        proceed.set()
        assert (await owner)['outcome'] == 'success'
        assert (await authority.query())['closed'] is True
        assert json.loads(lease._path.read_text())['status'] == 'closed'
        backend.close.assert_awaited_once()
    asyncio.run(run())


def test_atomic_unknown_close_requires_same_instance_host_proof(tmp_path):
    async def run():
        ref = reference()
        manager, authority, launched, backend = make_atomic_manager(tmp_path, ref)
        backend.close.side_effect = RuntimeError('partial close')
        lease = await manager.open(ref, token(2), 'ref')
        result = await lease.close(token(2), ref)
        assert result['outcome'] == 'unknown'
        assert (await authority.query())['status'] == 'unknown'
        backend.close.assert_awaited_once()
        assert_other_process_busy(tmp_path, ref['profile_ref'])
        with pytest.raises(ProfileError, match='recovery required'):
            await lease.close(token(2), ref)
        calls = []
        async def no_proof(instance):
            calls.append(instance)
            return False
        with pytest.raises(ProfileError, match='recovery outcome unknown'):
            await lease.recover_unknown(no_proof)
        assert calls == [ref['runtime_instance']]
        assert_other_process_busy(tmp_path, ref['profile_ref'])
        async def cancelled(instance):
            raise asyncio.CancelledError()
        with pytest.raises(asyncio.CancelledError):
            await lease.recover_unknown(cancelled)
        assert_other_process_busy(tmp_path, ref['profile_ref'])
        async def proof(instance):
            assert instance == ref['runtime_instance']
            return True
        state = json.loads(lease._path.read_text())
        lease._path.write_text(json.dumps(dict(state, instance=token(7))))
        with pytest.raises(ProfileError, match='state mismatch'):
            await lease.recover_unknown(proof)
        assert_other_process_busy(tmp_path, ref['profile_ref'])
        lease._path.write_text(json.dumps(state))
        await lease.recover_unknown(proof)
        assert json.loads(lease._path.read_text())['status'] == 'active'
        with pytest.raises(ProfileError, match='session not authorized'):
            await manager.open(ref, token(2), 'ref')
        assert launched == [ref['runtime_instance']]
        assert (await authority.query())['status'] == 'unknown'
        async def recover_old(instance):
            assert instance == ref['runtime_instance']
        same_manager, _, same_launches, _ = make_atomic_manager(tmp_path, ref, recover_old)
        with pytest.raises(ProfileError, match='session not authorized'):
            await same_manager.open(ref, token(2), 'ref')
        assert not same_launches
        assert json.loads(lease._path.read_text())['status'] == 'active'
        new_ref = dict(ref, runtime_instance=token(6))
        new_manager, _, new_launches, _ = make_atomic_manager(tmp_path, new_ref)
        with pytest.raises(ProfileError, match='session not authorized'):
            await new_manager.open(new_ref, token(2), 'ref')
        assert new_launches == []
        recovered = []
        async def recover(instance):
            recovered.append(instance)
        new_manager, _, new_launches, _ = make_atomic_manager(tmp_path, new_ref, recover)
        new_lease = await new_manager.open(new_ref, token(2), 'ref')
        assert recovered == [ref['runtime_instance']]
        assert len(new_launches) == 1
        assert (await new_lease.close(token(2), new_ref))['outcome'] == 'success'
    asyncio.run(run())


def test_atomic_close_commit_error_still_recoverable(tmp_path, monkeypatch):
    import adapters.browser_runtime.profiles as profiles
    async def run():
        ref = reference()
        manager, _, _, _ = make_atomic_manager(tmp_path, ref)
        lease = await manager.open(ref, token(2), 'ref')
        real_write = profiles._write
        def fail_after_replace(path, value):
            real_write(path, value)
            raise OSError('post-replace failure')
        monkeypatch.setattr(profiles, '_write', fail_after_replace)
        with pytest.raises(OSError, match='post-replace failure'):
            await lease.close(token(2), ref)
        assert_other_process_busy(tmp_path, ref['profile_ref'])
        assert json.loads(lease._path.read_text())['status'] == 'closed'
        monkeypatch.setattr(profiles, '_write', real_write)
        async def proof(instance):
            assert instance == ref['runtime_instance']
            return True
        await lease.recover_unknown(proof)
        assert json.loads(lease._path.read_text())['status'] == 'active'
    asyncio.run(run())


def test_atomic_cancel_close_owner_needs_recovery(tmp_path):
    async def run():
        ref = reference()
        manager, authority, _, backend = make_atomic_manager(tmp_path, ref)
        entered = asyncio.Event()
        async def interrupted():
            entered.set()
            await asyncio.Event().wait()
        backend.close.side_effect = interrupted
        lease = await manager.open(ref, token(2), 'ref')
        owner = asyncio.create_task(lease.close(token(2), ref))
        await entered.wait()
        owner.cancel()
        with pytest.raises(asyncio.CancelledError):
            await owner
        assert (await authority.query())['status'] == 'unknown'
        assert_other_process_busy(tmp_path, ref['profile_ref'])
        async def proof(instance):
            assert instance == ref['runtime_instance']
            return True
        await lease.recover_unknown(proof)
        assert json.loads(lease._path.read_text())['status'] == 'active'
    asyncio.run(run())


def test_async_open_context_receives_locked_actual_profile_and_unwinds(tmp_path):
    import fcntl
    async def run():
        ref = reference()
        manager, _, launched, _, _ = make_async_manager(tmp_path, ref)
        calls = []
        class Guard:
            def __init__(self, snapshot, actor, directory, lock):
                self.snapshot, self.actor, self.directory, self.lock = snapshot, actor, directory, lock
            def __enter__(self):
                assert self.snapshot == ref and self.snapshot is not ref and self.actor == token(2)
                self.snapshot['identity'] = token(99)
                calls.append('enter')
                return self
            def check(self):
                assert os.fstat(self.lock.fileno()).st_ino == (self.directory / '.lock').stat().st_ino
                with open(self.directory / '.lock', 'rb') as probe:
                    with pytest.raises(BlockingIOError):
                        fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                calls.append('check')
            def __exit__(self, *_): calls.append('exit')
        manager.open_context = lambda snapshot, actor, directory, lock: Guard(snapshot, actor, directory, lock)
        lease = await manager.open(ref, token(2), 'ref')
        assert ref['identity'] == token(2) and launched[0][0] == lease._path.parent
        assert calls[0] == 'enter' and calls[-1] == 'exit' and calls.count('check') >= 2
        await lease.close(token(2), ref)
    asyncio.run(run())


def test_async_known_engine_cleanup_after_atomic_authority_unknown(tmp_path):
    async def run():
        ref = reference()
        manager, authority, _, backend = make_atomic_manager(tmp_path, ref)
        original_launch = manager.launch
        returned = False
        class Guard:
            def __enter__(self): return self
            def __exit__(self, *_): pass
            def check(self):
                if returned:
                    raise ProfileError('guard failed after launch')
        async def launch(*args):
            nonlocal returned
            engine = await original_launch(*args)
            returned = True
            return engine
        manager.launch = launch
        manager.open_context = lambda *_: Guard()
        with pytest.raises(ProfileError, match='profile launch failed'):
            await manager.open(ref, token(2), 'ref')
        assert (await authority.query())['status'] == 'unknown'
        backend.close.assert_awaited_once()
        assert manager.pending_recovery(ref['profile_ref']) is None
        assert json.loads(next(tmp_path.glob('*/.profile-state.json')).read_text())['status'] == 'starting'
    asyncio.run(run())


def test_verify_pid_matches_user_data_dir_uses_profile_dir_flag(tmp_path, monkeypatch):
    import subprocess
    from adapters.browser_runtime import profiles
    user_data_dir = tmp_path / 'user_data'
    user_data_dir.mkdir()
    resolved = str(user_data_dir.resolve())
    monkeypatch.setattr(profiles, '_pid_alive', lambda _pid: True)
    monkeypatch.setattr(
        subprocess,
        'run',
        lambda *_a, **_kw: subprocess.CompletedProcess([], 0, stdout=f'/usr/bin/MiniBrowser --profile-dir={resolved}\n', stderr=''),
    )
    assert profiles._verify_pid_matches_user_data_dir(12345, user_data_dir) is True
    monkeypatch.setattr(
        subprocess,
        'run',
        lambda *_a, **_kw: subprocess.CompletedProcess([], 0, stdout=f'/usr/bin/chromium --user-data-dir={resolved}\n', stderr=''),
    )
    assert profiles._verify_pid_matches_user_data_dir(12345, user_data_dir) is False
