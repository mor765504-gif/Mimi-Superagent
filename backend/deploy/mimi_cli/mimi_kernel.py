"""Mimi-owned lifecycle wrapper for the pinned native agent and scheduler.

The caller establishes isolated HERMES_HOME and PYTHONPATH before importing
native modules. This object owns only the runtime it starts, never a gateway
installation or a Core Store.
"""
import asyncio
from contextlib import contextmanager
import fcntl
import inspect
import os
from pathlib import Path
import stat
import sys
import tempfile


def web_turn_tool_kwargs(agent_kwargs):
    """Select the owned browser on Mimi's ordinary API surface only.

    Keep the bridge's registered handler/schema and all unrelated selections.
    Subtract the browser toolset at tool-name resolution, since composite
    Hermes bundles can otherwise reintroduce the old browser tools.
    """
    from .native_browser_bridge import TOOLSET
    enabled = list(agent_kwargs['enabled_toolsets'])
    disabled = list(agent_kwargs.get('disabled_toolsets') or ())
    if TOOLSET not in enabled:
        enabled.append(TOOLSET)
    if 'browser' not in disabled:
        disabled.append('browser')
    return dict(enabled_toolsets=enabled, disabled_toolsets=disabled)


def preserve_web_browser_definition(assembled, selected):
    """Keep the existing selected built-in schema direct after Tool Search.

    Selection and registry availability have already run. Never introduce a
    tool that was absent there, or manufacture a schema/handler substitute.
    """
    from .native_browser_bridge import TOOL_NAME
    if any(td['function']['name'] == TOOL_NAME for td in assembled):
        return assembled
    browser = [td for td in selected if td['function']['name'] == TOOL_NAME]
    return [*assembled, *browser] if browser else assembled


_WEB_BROWSER_API_ANCHOR = '        from ui26_native_turn import factory_kwargs  # ui26-native-turn-v1\n'
_WEB_BROWSER_API_INSERTION = (
    '        # mimi-web-browser-v18: ordinary API turns use the owned browser.\n'
    '        if room_dispatch is None:\n'
    '            from deploy.mimi_cli.mimi_kernel import web_turn_tool_kwargs\n'
    '            agent_kwargs.update(web_turn_tool_kwargs(agent_kwargs))\n')


def unpatch_web_turn_browser_api(source):
    """Remove only our exact bytes before the upstream composed-hash check."""
    if 'mimi-web-browser-v18' not in source:
        return source
    if source.count(_WEB_BROWSER_API_INSERTION + _WEB_BROWSER_API_ANCHOR) != 1:
        raise ValueError('changed_native_browser_patch:mimi-web-browser-v18')
    return source.replace(_WEB_BROWSER_API_INSERTION, '', 1)


def patch_web_turn_browser_sources(api_source, model_tools_source):
    """Plan guarded, idempotent edits for an owned disposable kernel copy."""
    edits = (
        (api_source,
         _WEB_BROWSER_API_ANCHOR, _WEB_BROWSER_API_INSERTION,
         'mimi-web-browser-v18'),
        (model_tools_source,
         '            filtered_tools = assembly.tool_defs\n',
         '            # mimi-web-browser-direct-v18: retain the selected built-in schema.\n'
         '            from deploy.mimi_cli.mimi_kernel import preserve_web_browser_definition\n'
         '            assembly.tool_defs = preserve_web_browser_definition(assembly.tool_defs, filtered_tools)\n',
         'mimi-web-browser-direct-v18'),
    )
    result = []
    for source, anchor, insertion, marker in edits:
        if marker in source:
            if source.count(insertion + anchor) != 1 or source.count(marker) != 1:
                raise ValueError('changed_native_browser_patch:' + marker)
        else:
            if source.count(anchor) != 1:
                raise ValueError('missing_native_browser_seam:' + marker)
            source = source.replace(anchor, insertion + anchor, 1)
        result.append(source)
    return tuple(result)


@contextmanager
def owned_web_turn_browser_sources(state_root):
    """Upgrade only the setup-owned copy, before imports, and fence its readers.

    Keep the lease until ProductRuntime closes (native imports may be lazy).
    Both edits are planned/compiled and staged before either atomic replacement.
    A crash between replacements is repaired by the same idempotent planner on
    next entry; no configuration projection or whole-kernel reprepare is needed.
    """
    root = Path(state_root).absolute()

    def owned(path, directory=False):
        info = path.lstat()
        expected = stat.S_ISDIR if directory else stat.S_ISREG
        if (not expected(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o022 or (not directory and info.st_nlink != 1)):
            raise ValueError('owned_browser_kernel_path_required: ' + str(path))
        return info

    owned(root, True)
    kernel = root/'kernel'
    owned(kernel, True)
    # Lock the directory inode, without creating a symlinkable lock path. All
    # ordinary product entries hold this exclusive lease through shutdown.
    fd = os.open(kernel, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    staged = []
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if os.fstat(fd).st_ino != kernel.stat().st_ino:
            raise ValueError('owned_browser_kernel_changed')
        marker = kernel/'.ui26-isolated-native'
        owned(marker)
        if marker.read_bytes() != b'mimi-owned\n':
            raise ValueError('product_owned_browser_kernel_marker_required')
        for directory in (kernel/'gateway', kernel/'gateway/platforms'):
            owned(directory, True)
        targets = (kernel/'gateway/platforms/api_server.py', kernel/'model_tools.py')
        modes = [stat.S_IMODE(owned(path).st_mode) for path in targets]
        before = [path.read_bytes() for path in targets]
        planned = patch_web_turn_browser_sources(*(data.decode('utf-8') for data in before))
        for path, source in zip(targets, planned):
            compile(source, str(path), 'exec')
        changes = [(path, old, source.encode('utf-8'), mode)
                   for path, old, source, mode in zip(targets, before, planned, modes)
                   if old != source.encode('utf-8')]
        if changes:
            for name in ('gateway.platforms.api_server', 'model_tools'):
                module = sys.modules.get(name)
                if module is not None:
                    raise ValueError('browser_kernel_upgrade_requires_fresh_imports: ' + name)
        for path, old, data, mode in changes:
            temp_fd, temp_name = tempfile.mkstemp(prefix='.mimi-browser-', dir=path.parent)
            staged.append((path, Path(temp_name)))
            with os.fdopen(temp_fd, 'wb') as stream:
                os.fchmod(stream.fileno(), mode)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        # Recheck the full pair before publishing. Never overwrite a concurrent
        # operator edit made while staging, even outside our cooperating lease.
        for path, old in zip(targets, before):
            owned(path)
            if path.read_bytes() != old:
                raise ValueError('browser_kernel_source_changed_retry')
        for path, temporary in staged:
            os.replace(temporary, path)
            parent_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(parent_fd)
            finally:
                os.close(parent_fd)
        yield kernel
    finally:
        try:
            for _, temporary in staged:
                temporary.unlink(missing_ok=True)
        finally:
            os.close(fd)


async def _maybe_await(value):
    if inspect.isawaitable(value):
        return await value
    return value


class MimiKernel:
    def __init__(self, *, host, port, api_key, owner, core_socket, lineage_socket, socket_recovery=None,
                 execution_catalog=None, execution_authorize=None, restore_heartbeat=True,
                 privacy_controller=None):
        if host != '127.0.0.1' or type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('kernel_loopback_listener_required')
        if not isinstance(api_key, str) or len(api_key) < 32 or not owner:
            raise ValueError('kernel_owned_identity_required')
        if type(restore_heartbeat) is not bool:
            raise ValueError('kernel_restore_heartbeat_boolean_required')
        self.host, self.port, self.api_key, self.owner = host, port, api_key, owner
        self.core_socket, self.lineage_socket = core_socket, lineage_socket
        self.runner = self.adapter = self.lineage = None
        self.socket_recovery = socket_recovery
        if execution_catalog is not None and not callable(execution_authorize):
            raise ValueError('execution_catalog_requires_current_authorizer')
        self.execution_catalog, self.execution_authorize = execution_catalog, execution_authorize
        self.restore_heartbeat = restore_heartbeat
        self.privacy_controller = privacy_controller
        self._heartbeat_started = False

    def _bind_api_adapter(self):
        if self.runner is None or self.adapter is None:
            return
        import gateway.config as gateway_config
        platform_cls = getattr(gateway_config, 'Platform', None)
        api_platform = getattr(platform_cls, 'API_SERVER', None)
        adapters = getattr(self.runner, 'adapters', None)
        if api_platform is not None and isinstance(adapters, dict):
            adapters.setdefault(api_platform, self.adapter)
            delivery_router = getattr(self.runner, 'delivery_router', None)
            if delivery_router is not None:
                delivery_router.adapters = adapters

    def _unbind_api_adapter(self):
        if self.runner is None or self.adapter is None:
            return
        adapters = getattr(self.runner, 'adapters', None)
        if not isinstance(adapters, dict):
            return
        for key, value in list(adapters.items()):
            if value is self.adapter:
                adapters.pop(key, None)

    async def _start_heartbeat_recovery(self):
        """Restore persisted heartbeat watches and start the native poller once."""
        if self.runner is None or self._heartbeat_started:
            return
        existing_task = getattr(self.runner, '_heartbeat_poller_task', None)
        if existing_task is not None and not existing_task.done():
            self._heartbeat_started = True
            return
        manager = getattr(self.runner, '_heartbeat_manager', None) or getattr(self.runner, 'heartbeat_manager', None)
        start_poller = getattr(self.runner, '_start_heartbeat_poller', None)
        if not callable(start_poller) and manager is not None:
            start_poller = getattr(manager, 'start_poller', None) or getattr(manager, 'start', None)
        if not callable(start_poller):
            raise RuntimeError('kernel_heartbeat_poller_unavailable')
        try:
            from gateway.run_heartbeat_restore import restore_heartbeat_watches
        except ModuleNotFoundError as exc:
            if exc.name != 'gateway.run_heartbeat_restore':
                raise
            restore_on_runner = getattr(self.runner, 'restore_heartbeat_watches', None)
            restore_on_mgr = (
                getattr(manager, 'restore_watches', None) or getattr(manager, 'restore', None)
            ) if manager is not None else None
            if callable(restore_on_runner):
                restore_call = restore_on_runner
            elif callable(restore_on_mgr):
                restore_call = restore_on_mgr
            else:
                raise
        else:
            restore_call = lambda: restore_heartbeat_watches(self.runner)
        # Match native GatewayStartupMixin._start_post_connect_services order:
        # start the poller before restoring watches and never swallow genuine errors.
        self._heartbeat_started = True
        try:
            poller = start_poller()
            # _start_heartbeat_poller() returns the already-scheduled background Task;
            # never await a Future/Task here or startup will block until shutdown.
            if not isinstance(poller, asyncio.Future):
                poller = await _maybe_await(poller)
            if isinstance(poller, asyncio.Future):
                if getattr(self.runner, '_heartbeat_poller_task', None) is None:
                    self.runner._heartbeat_poller_task = poller
                if poller.done() and not poller.cancelled():
                    poller.result()
            await _maybe_await(restore_call())
        except BaseException:
            self._heartbeat_started = False
            raise

    def _collect_runner_tasks(self):
        """Return (worker_tasks, poller_tasks) owned by the runner or its heartbeat manager."""
        runner = self.runner
        if runner is None:
            return [], []
        manager = getattr(runner, '_heartbeat_manager', None) or getattr(runner, 'heartbeat_manager', None)
        worker_tasks, poller_tasks, seen = [], [], set()

        def add_task(bucket, item):
            if item is None or id(item) in seen:
                return
            if hasattr(item, 'done') and callable(item.done) and hasattr(item, 'cancel') and callable(item.cancel):
                seen.add(id(item))
                bucket.append(item)

        for owner in (runner, manager):
            if owner is None:
                continue
            for attr in ('_heartbeat_worker_task', '_worker_task'):
                add_task(worker_tasks, getattr(owner, attr, None))
            for attr in ('_heartbeat_workers', '_worker_tasks', '_active_workers'):
                for item in tuple(getattr(owner, attr, None) or ()):
                    add_task(worker_tasks, item)
            for attr in ('_heartbeat_poller_task', '_heartbeat_task', '_poller_task', '_loop_heartbeat_task', '_task'):
                add_task(poller_tasks, getattr(owner, attr, None))
            for attr in ('_background_tasks', '_tasks'):
                for item in tuple(getattr(owner, attr, None) or ()):
                    add_task(poller_tasks, item)
        return worker_tasks, poller_tasks

    def _collect_runner_threads_and_futures(self):
        """Return (threads, non_asyncio_futures) owned by the runner or its executors."""
        runner = self.runner
        if runner is None:
            return [], []
        manager = getattr(runner, '_heartbeat_manager', None) or getattr(runner, 'heartbeat_manager', None)
        threads, futures, seen_t, seen_f = [], [], set(), set()

        def add_thread(thread):
            if thread is not None and id(thread) not in seen_t and callable(getattr(thread, 'is_alive', None)):
                seen_t.add(id(thread))
                threads.append(thread)

        def add_future(fut):
            if (fut is not None and id(fut) not in seen_f and not isinstance(fut, asyncio.Future)
                    and callable(getattr(fut, 'done', None))):
                seen_f.add(id(fut))
                futures.append(fut)

        for owner in (runner, manager):
            if owner is None:
                continue
            for attr in ('_heartbeat_thread', '_heartbeat_worker_thread', '_worker_thread', '_thread'):
                add_thread(getattr(owner, attr, None))
            for attr in ('_threads', '_heartbeat_threads'):
                for thread in tuple(getattr(owner, attr, None) or ()):
                    add_thread(thread)
            for attr in ('_heartbeat_future', '_heartbeat_worker_future', '_worker_future'):
                add_future(getattr(owner, attr, None))
            deferred = getattr(owner, '_deferred_agent_workers', None)
            if isinstance(deferred, dict):
                for fut in list(deferred):
                    add_future(fut)
            for pool_attr in ('_executor', '_housekeeping_executor'):
                pool = getattr(owner, pool_attr, None)
                if pool is not None:
                    for thread in tuple(getattr(pool, '_threads', None) or ()):
                        add_thread(thread)
        return threads, futures

    def _collect_runner_db_locks(self):
        """Inspect cached SessionDB handles without triggering lazy handle reopening."""
        runner = self.runner
        if runner is None:
            return []
        locks, seen = [], set()

        def add_lock(obj):
            inner = getattr(obj, '_db', obj)
            lock = getattr(inner, '_lock', None)
            if lock is not None and id(lock) not in seen and callable(getattr(lock, 'acquire', None)) and callable(getattr(lock, 'release', None)):
                seen.add(id(lock))
                locks.append(lock)

        runner_dict = getattr(runner, '__dict__', {})
        for attr in ('_session_db', '_session_db_pinned'):
            add_lock(runner_dict.get(attr))
        handles = runner_dict.get('_session_db_handles')
        if isinstance(handles, dict):
            for db in list(handles.values()):
                add_lock(db)
        store = runner_dict.get('session_store')
        if store is not None:
            add_lock(getattr(store, '_db', None))
            store_handles = getattr(store, '_db_handles', None) or getattr(store, '_dbs', None)
            if isinstance(store_handles, dict):
                for db in list(store_handles.values()):
                    add_lock(db)
        return locks

    @staticmethod
    def _is_lock_contended(lock):
        try:
            acquired = lock.acquire(blocking=False)
        except TypeError:
            acquired = lock.acquire(False)
        if acquired:
            lock.release()
            return False
        return True

    @staticmethod
    def _retrieve_task_exceptions(tasks):
        for task in tasks:
            if task.done() and not task.cancelled():
                try:
                    task.exception()
                except Exception:
                    pass

    async def _await_task_group(self, tasks, *, cancel, deadline):
        pending = {task for task in tasks if not task.done()}
        if cancel:
            for task in pending:
                task.cancel()
        while pending:
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                break
            done, pending = await asyncio.wait(pending, timeout=min(0.05, remaining))
            self._retrieve_task_exceptions(done)
        self._retrieve_task_exceptions(tasks)
        return not pending

    def _force_cancel_heartbeat_tasks(self):
        if self.runner is None:
            return
        self.runner._running = False
        self._heartbeat_started = False
        worker_tasks, poller_tasks = self._collect_runner_tasks()
        for task in (*worker_tasks, *poller_tasks):
            if not task.done():
                task.cancel()

    async def _drain_runner_workers(self, *, deadline):
        runner = self.runner
        if runner is None:
            return
        threads, futures = self._collect_runner_threads_and_futures()
        shutdown_exec = getattr(runner, '_shutdown_executor', None)
        if callable(shutdown_exec):
            shutdown_exec(drain_timeout=0.0)
        locks = self._collect_runner_db_locks()
        deferred_count = getattr(runner, '_active_deferred_agent_worker_count', None)
        while True:
            busy_thread = any(thread.is_alive() for thread in threads)
            busy_future = any(not fut.done() for fut in futures)
            busy_deferred = bool(callable(deferred_count) and deferred_count() > 0)
            busy_lock = any(self._is_lock_contended(lock) for lock in locks)
            if not (busy_thread or busy_future or busy_deferred or busy_lock):
                return
            if asyncio.get_running_loop().time() >= deadline:
                raise RuntimeError('kernel_heartbeat_worker_shutdown_timeout')
            await asyncio.sleep(0.01)

    async def _stop_heartbeat_recovery(self, *, deadline):
        runner = self.runner
        if runner is None:
            return
        runner._running = False
        self._heartbeat_started = False
        for attr in ('_heartbeat_stop_event', '_heartbeat_stop'):
            event = getattr(runner, attr, None)
            if event is not None and callable(getattr(event, 'set', None)):
                event.set()
        manager = getattr(runner, '_heartbeat_manager', None) or getattr(runner, 'heartbeat_manager', None)
        stop_poller = getattr(runner, '_stop_heartbeat_poller', None) or getattr(runner, 'stop_heartbeat_poller', None)
        if callable(stop_poller):
            await _maybe_await(stop_poller())
        if manager is not None:
            mgr_stop = getattr(manager, 'stop', None) or getattr(manager, 'close', None)
            if callable(mgr_stop):
                await _maybe_await(mgr_stop())

        worker_tasks, poller_tasks = self._collect_runner_tasks()
        # Drain in-flight worker tasks before cancelling sleeping pollers.
        if worker_tasks:
            if not await self._await_task_group(worker_tasks, cancel=False, deadline=deadline):
                await self._await_task_group(worker_tasks, cancel=True, deadline=asyncio.get_running_loop().time() + 1.0)
        if poller_tasks:
            await self._await_task_group(poller_tasks, cancel=True, deadline=deadline)
            bg = getattr(runner, '_background_tasks', None)
            if isinstance(bg, set):
                bg.clear()
        await self._drain_runner_workers(deadline=deadline)

    async def start(self):
        from gateway.config import GatewayConfig, PlatformConfig
        from gateway.run import GatewayRunner
        from gateway.platforms.api_server import APIServerAdapter
        from mimi_orchestration.schema import migrate
        from mimi_orchestration.gateway import start_gateway
        from deploy.hermes.ui26_native_turn import configure, NativeLineageServer
        from assisthub_core.ui26_native_turn_transport import NativeTurnClient
        if self.runner is not None or self.adapter is not None or self.lineage is not None:
            raise RuntimeError('kernel_already_started')
        try:
            self.runner = GatewayRunner(GatewayConfig(multiplex_profiles=True))
            self.runner._primary_profile_name = 'default'
            self.runner._mimi_execution_catalog = self.execution_catalog
            self.runner._mimi_execution_authorize = self.execution_authorize
            self.runner._mimi_privacy_controller = self.privacy_controller
            if self.runner._session_db is None:
                raise RuntimeError('kernel_session_database_unavailable')
            from .mimi_context_features import session_dbs
            databases = session_dbs(self.runner)
            db = databases['default']
            with db._lock:
                migrate(db._conn)
                db._conn.commit()
            await start_gateway(self.runner)
            if self.runner._mimi_orchestration is None:
                raise RuntimeError('kernel_scheduler_unavailable')
            self.adapter = APIServerAdapter(PlatformConfig(extra={
                'host': self.host, 'port': self.port, 'key': self.api_key}))
            self.adapter.gateway_runner = self.runner
            configure(self.adapter, client=NativeTurnClient(path=self.core_socket,
                core_uid=os.getuid()), owner=self.owner)
            self.lineage = await NativeLineageServer(session_dbs=databases,
                path=self.lineage_socket, core_uid=os.getuid(), socket_recovery=self.socket_recovery).start()
            if not await self.adapter.connect():
                raise RuntimeError('kernel_api_start_failed')
            self._bind_api_adapter()
            self.runner._running = True
            if self.restore_heartbeat:
                await self._start_heartbeat_recovery()
                orchestration = getattr(self.runner, '_mimi_orchestration', None)
                runtime = getattr(orchestration, 'runtime', None)
                if runtime is not None and callable(getattr(runtime, 'recover_stranded', None)):
                    await runtime.recover_stranded()
            return self
        except BaseException:
            try:
                await self.close()
            except Exception:
                pass  # Original startup error remains authoritative; resources stay owned.
            raise

    async def close(self):
        # Try all owned shutdown steps even if one fails; surface the first error,
        # and preserve CancelledError after synchronous cleanup if cancelled mid-recovery/shutdown.
        errors = []
        cancelled = None
        deadline = asyncio.get_running_loop().time() + 10.0
        worker_drained = True
        if self.runner is not None:
            try:
                await self._stop_heartbeat_recovery(deadline=deadline)
            except asyncio.CancelledError as exc:
                cancelled = exc
                self._force_cancel_heartbeat_tasks()
            except Exception as error:
                worker_drained = False
                errors.append(error)
        if self.adapter is not None:
            try:
                await self.adapter.disconnect()
                # The pinned adapter leaves its periodic orphan sweeper alive.
                # Cancel only that owned maintenance task after listener close.
                sweepers = [task for task in tuple(getattr(self.adapter, '_background_tasks', ()) or ())
                            if getattr(task.get_coro(), '__name__', '') == '_sweep_orphaned_runs']
                for task in sweepers:
                    task.cancel()
                if sweepers:
                    await asyncio.gather(*sweepers, return_exceptions=True)
            except asyncio.CancelledError as exc:
                cancelled = cancelled or exc
            except Exception as error:
                errors.append(error)
            else:
                self._unbind_api_adapter()
                self.adapter = None
        if self.lineage is not None:
            try:
                await self.lineage.close()
            except asyncio.CancelledError as exc:
                cancelled = cancelled or exc
            except Exception as error:
                errors.append(error)
            else:
                self.lineage = None
        if self.runner is not None and ((self.lineage is None and self.adapter is None) or cancelled is not None):
            from mimi_orchestration.gateway import stop_gateway
            from .mimi_context_features import close_profile_handles
            try:
                process_bridge = getattr(self.runner, '_mimi_process_bridge', None)
                if process_bridge is not None:
                    await process_bridge.close()
                await stop_gateway(self.runner)
                if worker_drained:
                    await self._drain_runner_workers(deadline=deadline)
            except asyncio.CancelledError as exc:
                cancelled = cancelled or exc
                self._force_cancel_heartbeat_tasks()
                close_profile_handles(self.runner)
                self.runner = None
            except Exception as error:
                errors.append(error)
            else:
                if worker_drained:
                    try:
                        close_profile_handles(self.runner)
                    except Exception as error:
                        errors.append(error)
                    else:
                        self.runner = None
        if cancelled is not None:
            raise cancelled
        if errors:
            raise errors[0]
