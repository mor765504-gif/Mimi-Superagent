"""Known-engine cleanup at the actual manager seam; no real browser is used."""
import asyncio
import fcntl
import gc
import json
import os
import subprocess
import sys
import weakref
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from adapters.browser_runtime.profiles import AsyncProfileManager, ProfileError


def reference():
    return {'customer_domain': 'customer', 'identity': 'identity', 'profile_ref': 'profile',
            'runtime_instance': 'instance-new', 'generation': 1, 'control_owner': 'identity'}


class Credentials:
    def resolve(self, reference, identity):
        return object()


class Authority:
    async def execute(self, request, effect):
        return {'outcome': 'success'}, await effect()


class Guard:
    def __init__(self, session, actor, directory, lock):
        self.directory, self.lock = directory, lock

    def __enter__(self):
        st = self.directory.stat()
        self.identity = (st.st_dev, st.st_ino)
        return self

    def check(self):
        try:
            directory = self.directory.stat(follow_symlinks=False)
            current = (self.directory / '.lock').stat(follow_symlinks=False)
            held = os.fstat(self.lock.fileno())
        except OSError:
            raise ProfileError('profile guard failed') from None
        if ((directory.st_dev, directory.st_ino) != self.identity or
                (current.st_dev, current.st_ino) != (held.st_dev, held.st_ino)):
            raise ProfileError('profile guard failed')

    def __exit__(self, *_):
        pass


class Engine:
    def __init__(self, lock_path, outcome=None):
        self.lock_path, self.outcome = lock_path, outcome
        self.close_calls = 0
        self.closed = False

    async def navigate(self, *_): pass
    async def screenshot(self, *_): pass
    async def click(self, *_): pass
    async def key(self, *_): pass

    async def close(self):
        self.close_calls += 1
        assert_locked(self.lock_path)
        if self.outcome == 'error':
            raise RuntimeError('sensitive close error')
        if self.outcome == 'unknown':
            return {'outcome': 'unknown'}
        self.closed = True


def assert_locked(path):
    with open(path, 'rb') as probe:
        with pytest.raises(BlockingIOError):
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)


def assert_other_process_locked(path):
    script = ("import fcntl,sys\nf=open(sys.argv[1],'rb')\n"
              "try: fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)\n"
              "except BlockingIOError: sys.exit(23)\nsys.exit(0)")
    result = subprocess.run([sys.executable, '-c', script, str(path)],
                            capture_output=True, timeout=5)
    assert result.returncode == 23


def make_manager(root, launch):
    return AsyncProfileManager(root, Credentials(), launch, None, lambda *_: object(), Authority(),
                               lambda _: None, lambda *_: None, open_context=Guard)


def swap_profile(directory, mode, sentinel):
    if mode == 'directory':
        original = directory.parent / 'original'
        directory.rename(original)
        directory.mkdir()
        (directory / '.profile-state.json').write_text(sentinel)
        return original, original / '.lock'
    (directory / '.lock').rename(directory / '.old-lock')
    (directory / '.lock').touch()
    return directory, directory / '.old-lock'


@pytest.mark.parametrize('mode', ['directory', 'lock'])
def test_postlaunch_replacement_closes_engine_while_original_lock_held(tmp_path, mode):
    engines, originals = [], []
    other = tmp_path / 'other-profile'
    other.write_text('unchanged')
    async def launch(directory, handle, instance):
        await asyncio.sleep(0)
        os.link(other, directory / '.profile-state.tmp')
        original, lock = swap_profile(directory, mode, 'replacement-untouched')
        engine = Engine(lock)
        originals.append(original)
        engines.append(engine)
        return engine
    manager = make_manager(tmp_path, launch)
    async def run():
        with pytest.raises(ProfileError):
            await manager.open(reference(), 'identity', 'synthetic-ref')
    asyncio.run(run())
    assert len(engines) == 1 and engines[0].closed and engines[0].close_calls == 1
    assert json.loads((originals[0] / '.profile-state.json').read_text())['status'] == 'starting'
    assert other.read_text() == 'unchanged'
    if mode == 'directory':
        replacement = next(p for p in tmp_path.iterdir() if p.is_dir() and p != originals[0])
        assert (replacement / '.profile-state.json').read_text() == 'replacement-untouched'


@pytest.mark.parametrize('outcome', ['error', 'unknown'])
def test_unconfirmed_close_survives_gc_and_requires_exact_reconciliation(tmp_path, outcome):
    engines, originals = [], []
    async def launch(directory, handle, instance):
        original, lock = swap_profile(directory, 'directory', 'replacement-untouched')
        engine = Engine(lock, outcome)
        originals.append(original)
        engines.append(engine)
        return engine
    manager = make_manager(tmp_path, launch)
    async def fail_open(manager):
        with pytest.raises(ProfileError) as exc:
            await manager.open(reference(), 'identity', 'synthetic-ref')
        assert 'sensitive close error' not in str(exc.value) and str(tmp_path) not in str(exc.value)
    asyncio.run(fail_open(manager))
    saved = weakref.ref(manager)
    del manager
    gc.collect()
    assert saved() is not None
    manager = saved()
    pending = manager.pending_recovery(reference()['profile_ref'])
    assert pending is not None and engines[0].close_calls == 1
    assert_locked(engines[0].lock_path)
    assert_other_process_locked(engines[0].lock_path)
    async def reconcile():
        with pytest.raises(ProfileError, match='busy'):
            await manager.open(reference(), 'identity', 'synthetic-ref')
        other_manager = make_manager(tmp_path, launch)
        with pytest.raises(ProfileError, match='busy'):
            await other_manager.open(reference(), 'identity', 'synthetic-ref')
        positive = AsyncMock(return_value=True)
        with pytest.raises(ProfileError, match='scope mismatch'):
            await pending.reconcile(dict(reference(), runtime_instance='wrong'), positive)
        with pytest.raises(ProfileError, match='scope mismatch'):
            await pending.reconcile(dict(reference(), generation=True), positive)
        positive.assert_not_awaited()
        for invalid in (False, None, 1):
            with pytest.raises(ProfileError):
                await pending.reconcile(reference(), AsyncMock(return_value=invalid))
            assert_locked(engines[0].lock_path)
        with pytest.raises(ProfileError):
            await pending.reconcile(reference(), AsyncMock(side_effect=RuntimeError('unverifiable')))
        assert_locked(engines[0].lock_path)
        async def verified(session, engine):
            assert session == reference() and engine is engines[0]
            return True
        await pending.reconcile(reference(), verified)
        assert manager.pending_recovery(reference()['profile_ref']) is None
        with open(engines[0].lock_path, 'rb') as probe:
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
    asyncio.run(reconcile())
    assert json.loads((originals[0] / '.profile-state.json').read_text())['status'] == 'starting'
    replacement = next(p for p in tmp_path.iterdir() if p.is_dir() and p != originals[0])
    assert (replacement / '.profile-state.json').read_text() == 'replacement-untouched'


def test_repeated_cancel_keeps_lock_until_same_instance_proof(tmp_path):
    engines, originals = [], []
    async def run():
        entered = asyncio.Event()
        class CancelEngine(Engine):
            async def close(self):
                self.close_calls += 1
                assert_locked(self.lock_path)
                entered.set()
                await asyncio.Event().wait()
        async def launch(directory, handle, instance):
            original, lock = swap_profile(directory, 'directory', 'replacement-untouched')
            engine = CancelEngine(lock)
            originals.append(original)
            engines.append(engine)
            return engine
        manager = make_manager(tmp_path, launch)
        task = asyncio.create_task(manager.open(reference(), 'identity', 'synthetic-ref'))
        try:
            await asyncio.wait_for(entered.wait(), timeout=2)
        except asyncio.TimeoutError:
            await asyncio.gather(task, return_exceptions=True)
            raise
        task.cancel()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        pending = manager.pending_recovery(reference()['profile_ref'])
        assert pending is not None
        assert_locked(engines[0].lock_path)
        assert_other_process_locked(engines[0].lock_path)
        with pytest.raises(ProfileError, match='busy'):
            await manager.open(reference(), 'identity', 'synthetic-ref')
        saved = weakref.ref(manager)
        del task, pending, manager
        gc.collect()
        assert saved() is not None
        manager = saved()
        pending = manager.pending_recovery(reference()['profile_ref'])
        assert pending is not None
        assert_locked(engines[0].lock_path)
        with pytest.raises(asyncio.CancelledError):
            await pending.reconcile(reference(), AsyncMock(side_effect=asyncio.CancelledError()))
        assert_locked(engines[0].lock_path)
        await pending.reconcile(reference(), AsyncMock(return_value=True))
        assert manager.pending_recovery(reference()['profile_ref']) is None
    asyncio.run(run())
    assert json.loads((originals[0] / '.profile-state.json').read_text())['status'] == 'starting'
    replacement = next(p for p in tmp_path.iterdir() if p.is_dir() and p != originals[0])
    assert (replacement / '.profile-state.json').read_text() == 'replacement-untouched'


def test_postlaunch_context_invalidation_closes_known_engine_under_lock(tmp_path):
    engines = []
    invalidated = False
    class Context(Guard):
        def check(self):
            super().check()
            if invalidated:
                raise ProfileError('context invalidated')
    async def launch(directory, handle, instance):
        nonlocal invalidated
        engine = Engine(directory / '.lock')
        engines.append(engine)
        invalidated = True
        return engine
    manager = make_manager(tmp_path, launch)
    manager.open_context = Context
    async def run():
        with pytest.raises(ProfileError):
            await manager.open(reference(), 'identity', 'synthetic-ref')
    asyncio.run(run())
    assert len(engines) == 1 and engines[0].closed and engines[0].close_calls == 1
    assert json.loads((engines[0].lock_path.parent / '.profile-state.json').read_text())['status'] == 'starting'
