"""Unit tests for MimiKernel purpose-aware cold-start persisted Heartbeat recovery.

Uses clean stub native gateway/hermes_cli modules backed by real temporary SQLite files.
These implementer tests check kernel/runtime wiring only and are not independent acceptance.
"""
import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from enum import Enum
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch

from deploy.mimi_cli.mimi_kernel import MimiKernel


class RealTempSessionDB:
    """Real temporary SQLite SessionDB matching native state_meta & lineage hooks."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self.closed = False
        self.close_calls = 0
        with self._lock:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS state_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, source TEXT, user_id TEXT, profile_name TEXT)"
            )
            self._conn.commit()

    def get_meta(self, key: str):
        with self._lock:
            row = self._conn.execute("SELECT value FROM state_meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else row[0]

    def set_meta(self, key: str, value: str):
        with self._lock:
            self._conn.execute(
                "INSERT INTO state_meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            self._conn.commit()

    def list_meta_prefix(self, prefix: str):
        escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        with self._lock:
            rows = self._conn.execute(
                "SELECT key, value FROM state_meta WHERE key LIKE ? ESCAPE '\\'",
                (escaped + "%",),
            ).fetchall()
        return [(row[0], row[1]) for row in rows]

    def get_session(self, session_id: str):
        with self._lock:
            row = self._conn.execute(
                "SELECT id, source, user_id, profile_name FROM sessions WHERE id = ?",
                (session_id,),
            ).fetchone()
        if row is None:
            return None
        return {"id": row[0], "source": row[1], "user_id": row[2], "profile_name": row[3]}

    def get_compression_chain(self, session_id: str):
        return [session_id]

    def close(self):
        self.close_calls += 1
        with self._lock:
            if not self.closed:
                self.closed = True
                self._conn.close()


class StubHeartbeatManager:
    """Native Heartbeat watch + poller contract (+59s no fire, +60s single fire, idempotent poll)."""

    def __init__(self, runner, clock):
        self.runner = runner
        self.clock = clock
        self.watches = {}
        self.fired = []
        self.poller_start_calls = 0
        self.restore_calls = 0
        self.poller_task = None
        self.worker_task = None
        self.worker_thread = None
        self.stop_calls = 0
        self.delay_on_stop = 0.0
        self.hold_db_lock_in_thread = 0.0
        self.restore_error = None
        self.restore_gate = None

    def restore_from_db(self, db: RealTempSessionDB):
        self.restore_calls += 1
        for key, raw in db.list_meta_prefix("heartbeat:"):
            if not raw:
                continue
            session_id = key.split("heartbeat:", 1)[1]
            payload = json.loads(raw)
            self.watches[session_id] = dict(
                session_id=session_id,
                prompt=payload["prompt"],
                interval_s=int(payload["interval_s"]),
                last_fired_at=float(payload["last_fired_at"]),
            )
        return len(self.watches)

    def poll_once(self):
        now = self.clock["now"]
        db = self.runner._profile_dbs["default"]
        for session_id, watch in sorted(self.watches.items()):
            elapsed = now - watch["last_fired_at"]
            if elapsed >= watch["interval_s"]:
                watch["last_fired_at"] = now
                db.set_meta(f"heartbeat:{session_id}", json.dumps(watch))
                self.fired.append((session_id, watch["prompt"], now))
        return list(self.fired)

    def start_poller(self):
        self.poller_start_calls += 1
        if self.poller_task is not None and not self.poller_task.done():
            return self.poller_task

        async def _poller():
            try:
                while self.runner._running:
                    await asyncio.sleep(0.05)
            except asyncio.CancelledError:
                if self.delay_on_stop > 0:
                    await asyncio.sleep(self.delay_on_stop)
                raise

        task = asyncio.create_task(_poller(), name="heartbeat-poller")
        self.poller_task = task
        self.runner._heartbeat_poller_task = task
        self.runner._background_tasks.add(task)
        task.add_done_callback(self.runner._background_tasks.discard)
        return task


def build_native_stubs(root: Path, *, events: list, clock=None, manager_box=None):
    """Build clean fake native gateway / hermes_cli modules backed by real temporary SQLite files."""
    clock = clock if clock is not None else {"now": 1000.0}
    manager_box = manager_box if manager_box is not None else {}
    active_profile = ContextVar("stub_hermes_profile", default="default")
    profile_homes = {"default": root / "hermes-default", "ai-daily": root / "hermes-ai-daily"}
    for home in profile_homes.values():
        home.mkdir(parents=True, exist_ok=True)
    profile_dbs = {
        name: RealTempSessionDB(home / "state.db") for name, home in profile_homes.items()
    }

    class Platform(Enum):
        API_SERVER = "api_server"

    class GatewayConfig:
        def __init__(self, multiplex_profiles=False):
            self.multiplex_profiles = multiplex_profiles

    class PlatformConfig:
        def __init__(self, extra=None):
            self.extra = dict(extra or {})

    class SessionStore:
        def __init__(self, dbs):
            self._dbs = dbs

        @property
        def _db(self):
            return self._dbs[active_profile.get()]

        def close_all_db_handles(self):
            events.append("store_close_all_db_handles")
            for db in self._dbs.values():
                db.close()

    class GatewayRunner:
        def __init__(self, config):
            self.config = config
            self._running = False
            self.adapters = {}
            self._background_tasks = set()
            self._heartbeat_poller_task = None
            self._profile_dbs = profile_dbs
            self.session_store = SessionStore(profile_dbs)
            self._heartbeat_manager = StubHeartbeatManager(self, clock)
            manager_box["manager"] = self._heartbeat_manager

        @property
        def _session_db(self):
            return self._profile_dbs[active_profile.get()]

        def _start_heartbeat_poller(self):
            events.append("start_heartbeat_poller")
            return self._heartbeat_manager.start_poller()

        def _stop_heartbeat_poller(self):
            self._heartbeat_manager.stop_calls += 1
            events.append("stop_heartbeat_poller")

        def close_all_session_db_handles(self):
            events.append("runner_close_all_session_db_handles")
            for db in self._profile_dbs.values():
                db.close()

    @contextmanager
    def _profile_runtime_scope(home):
        name = next(k for k, v in profile_homes.items() if Path(v) == Path(home))
        token = active_profile.set(name)
        try:
            yield
        finally:
            active_profile.reset(token)

    class APIServerAdapter:
        def __init__(self, config):
            self.config = config
            self.gateway_runner = None
            self.connected = False
            self._background_tasks = set()

            async def _sweep_orphaned_runs():
                await asyncio.sleep(60)

            self._sweep_coro_factory = _sweep_orphaned_runs

        async def connect(self):
            self.connected = True
            events.append("adapter_connect")
            task = asyncio.create_task(self._sweep_coro_factory())
            self._background_tasks.add(task)
            task.add_done_callback(self._background_tasks.discard)
            return True

        async def disconnect(self):
            self.connected = False
            events.append("adapter_disconnect")

    async def restore_heartbeat_watches(runner):
        mgr = runner._heartbeat_manager
        events.append("restore_heartbeat_watches_begin")
        if mgr.restore_gate is not None:
            await mgr.restore_gate.wait()
        if mgr.restore_error is not None:
            raise mgr.restore_error
        count = mgr.restore_from_db(runner._profile_dbs["default"])
        events.append("restore_heartbeat_watches_done")
        return count

    gateway_pkg = types.ModuleType("gateway")
    gateway_pkg.__path__ = []
    gateway_config = types.ModuleType("gateway.config")
    gateway_config.GatewayConfig = GatewayConfig
    gateway_config.PlatformConfig = PlatformConfig
    gateway_config.Platform = Platform

    gateway_run = types.ModuleType("gateway.run")
    gateway_run.GatewayRunner = GatewayRunner
    gateway_run._profile_runtime_scope = _profile_runtime_scope

    gateway_platforms = types.ModuleType("gateway.platforms")
    gateway_platforms.__path__ = []
    gateway_api_server = types.ModuleType("gateway.platforms.api_server")
    gateway_api_server.APIServerAdapter = APIServerAdapter

    gateway_restore = types.ModuleType("gateway.run_heartbeat_restore")
    gateway_restore.restore_heartbeat_watches = restore_heartbeat_watches

    gateway_status = types.ModuleType("gateway.status")
    gateway_status.flush_runtime_status = lambda timeout=5: events.append("flush_runtime_status") or True

    hermes_cli_pkg = types.ModuleType("hermes_cli")
    hermes_cli_pkg.__path__ = []
    hermes_profiles = types.ModuleType("hermes_cli.profiles")
    hermes_profiles.profiles_to_serve = lambda multiplex=True: list(profile_homes.items())
    hermes_config = types.ModuleType("hermes_cli.config")
    hermes_config.load_config_readonly = lambda: {"mimi_orchestration": {"enabled": True, "execution_profiles": {}, "environments": {}, "resource_capacities": {"cpu": 1}}}

    modules = {
        "gateway": gateway_pkg,
        "gateway.config": gateway_config,
        "gateway.run": gateway_run,
        "gateway.platforms": gateway_platforms,
        "gateway.platforms.api_server": gateway_api_server,
        "gateway.run_heartbeat_restore": gateway_restore,
        "gateway.status": gateway_status,
        "hermes_cli": hermes_cli_pkg,
        "hermes_cli.profiles": hermes_profiles,
        "hermes_cli.config": hermes_config,
    }
    return modules, profile_dbs


def make_private_root(tmp: str) -> Path:
    root = Path(tmp).resolve()
    os.chmod(root, 0o700)
    return root


def kernel_kwargs(root: Path, **overrides):
    resolved_root = Path(root).resolve()
    kwargs = dict(
        host="127.0.0.1",
        port=18421,
        api_key="x" * 32,
        owner="owner",
        core_socket=resolved_root / "core.sock",
        lineage_socket=resolved_root / "lineage.sock",
    )
    kwargs.update(overrides)
    return kwargs


class MimiKernelHeartbeatTests(unittest.IsolatedAsyncioTestCase):
    async def test_restore_heartbeat_flag_validation(self):
        with tempfile.TemporaryDirectory(prefix="mkhb-val-", dir="/tmp") as tmp:
            root = make_private_root(tmp)
            for bad in ("true", "false", 1, 0, None):
                with self.assertRaises(ValueError):
                    MimiKernel(**kernel_kwargs(root, restore_heartbeat=bad))

    async def test_long_lived_cold_restart_restores_watch_and_honors_60s_poll_contract(self):
        with tempfile.TemporaryDirectory(prefix="mkhb-cold-", dir="/tmp") as tmp:
            root = make_private_root(tmp)
            t0 = 1000.0
            clock = {"now": t0}
            events = []
            manager_box = {}
            modules, profile_dbs = build_native_stubs(root, events=events, clock=clock, manager_box=manager_box)
            # Persist watch in temporary SQLite BEFORE cold start (simulating prior process).
            persisted = {"prompt": "check pending tasks", "interval_s": 60, "last_fired_at": t0}
            profile_dbs["default"].set_meta("heartbeat:sess-1", json.dumps(persisted))

            with patch.dict(sys.modules, modules):
                kernel = MimiKernel(**kernel_kwargs(root, restore_heartbeat=True))
                await kernel.start()
                try:
                    mgr = manager_box["manager"]
                    self.assertTrue(kernel.runner._running)
                    self.assertIs(kernel.runner.adapters[modules["gateway.config"].Platform.API_SERVER], kernel.adapter)
                    self.assertEqual(mgr.poller_start_calls, 1)
                    self.assertEqual(mgr.restore_calls, 1)
                    self.assertIn("sess-1", mgr.watches)

                    # Idempotent poller registration: re-entering recovery does not duplicate poller.
                    await kernel._start_heartbeat_recovery()
                    self.assertEqual(mgr.poller_start_calls, 1)
                    self.assertEqual(len(kernel.runner._background_tasks), 1)

                    # +59s -> no fire.
                    clock["now"] = t0 + 59.0
                    mgr.poll_once()
                    self.assertEqual(mgr.fired, [])

                    # +60s -> fires once, updates persisted timestamp.
                    clock["now"] = t0 + 60.0
                    mgr.poll_once()
                    self.assertEqual(len(mgr.fired), 1)
                    self.assertEqual(mgr.fired[0], ("sess-1", "check pending tasks", t0 + 60.0))
                    saved = json.loads(profile_dbs["default"].get_meta("heartbeat:sess-1"))
                    self.assertEqual(saved["last_fired_at"], t0 + 60.0)

                    # 5 more polls at the exact same timestamp -> must NOT double-fire.
                    for _ in range(5):
                        mgr.poll_once()
                    self.assertEqual(len(mgr.fired), 1)
                finally:
                    await kernel.close()

            self.assertIsNone(kernel.runner)
            self.assertIsNone(kernel.adapter)
            self.assertIsNone(kernel.lineage)
            self.assertTrue(profile_dbs["default"].closed)
            self.assertTrue(profile_dbs["ai-daily"].closed)
            self.assertLess(events.index("stop_heartbeat_poller"), events.index("runner_close_all_session_db_handles"))

    async def test_short_lived_restore_heartbeat_false_starts_zero_pollers_and_leaves_db_untouched(self):
        with tempfile.TemporaryDirectory(prefix="mkhb-ro-", dir="/tmp") as tmp:
            root = make_private_root(tmp)
            events = []
            manager_box = {}
            modules, profile_dbs = build_native_stubs(root, events=events, manager_box=manager_box)
            raw_watch = json.dumps({"prompt": "keep untouched", "interval_s": 60, "last_fired_at": 1000.0})
            profile_dbs["default"].set_meta("heartbeat:sess-ro", raw_watch)

            with patch.dict(sys.modules, modules):
                kernel = MimiKernel(**kernel_kwargs(root, restore_heartbeat=False))
                await kernel.start()
                try:
                    mgr = manager_box["manager"]
                    self.assertEqual(mgr.poller_start_calls, 0)
                    self.assertEqual(mgr.restore_calls, 0)
                    self.assertIsNone(mgr.poller_task)
                    self.assertEqual(kernel.runner._background_tasks, set())
                    self.assertEqual(mgr.watches, {})
                    self.assertEqual(profile_dbs["default"].get_meta("heartbeat:sess-ro"), raw_watch)
                finally:
                    await kernel.close()

            self.assertNotIn("start_heartbeat_poller", events)
            self.assertNotIn("restore_heartbeat_watches_begin", events)
            self.assertTrue(profile_dbs["default"].closed)

    async def test_startup_error_during_heartbeat_restore_is_not_swallowed_and_cleans_up(self):
        with tempfile.TemporaryDirectory(prefix="mkhb-err-", dir="/tmp") as tmp:
            root = make_private_root(tmp)
            events = []
            manager_box = {}
            modules, profile_dbs = build_native_stubs(root, events=events, manager_box=manager_box)
            modules["gateway.run_heartbeat_restore"].restore_heartbeat_watches = self._raise_corrupt

            with patch.dict(sys.modules, modules):
                kernel = MimiKernel(**kernel_kwargs(root, restore_heartbeat=True))
                with self.assertRaisesRegex(RuntimeError, "corrupt_heartbeat_state"):
                    await kernel.start()

            self.assertIsNone(kernel.runner)
            self.assertIsNone(kernel.adapter)
            self.assertIsNone(kernel.lineage)
            self.assertTrue(profile_dbs["default"].closed)
            self.assertIn("stop_heartbeat_poller", events)

    @staticmethod
    async def _raise_corrupt(_runner):
        raise RuntimeError("corrupt_heartbeat_state")

    async def test_close_waits_for_delayed_heartbeat_worker_and_repeated_close_is_idempotent(self):
        with tempfile.TemporaryDirectory(prefix="mkhb-delay-", dir="/tmp") as tmp:
            root = make_private_root(tmp)
            events = []
            manager_box = {}
            modules, profile_dbs = build_native_stubs(root, events=events, manager_box=manager_box)

            with patch.dict(sys.modules, modules):
                kernel = MimiKernel(**kernel_kwargs(root, restore_heartbeat=True))
                await kernel.start()
                mgr = manager_box["manager"]
                mgr.delay_on_stop = 0.06
                db = profile_dbs["default"]

                # Simulate an active delayed worker thread holding SQLite db._lock during close().
                thread_started = threading.Event()
                worker_error = []

                def delayed_db_worker():
                    with db._lock:
                        thread_started.set()
                        time.sleep(0.08)
                        try:
                            db._conn.execute(
                                "INSERT OR REPLACE INTO state_meta (key, value) VALUES ('heartbeat:worker', 'done')"
                            )
                            db._conn.commit()
                            events.append("delayed_worker_db_write_ok")
                        except BaseException as exc:
                            worker_error.append(exc)

                worker_thread = threading.Thread(target=delayed_db_worker, daemon=True)
                kernel.runner._heartbeat_thread = worker_thread
                worker_thread.start()
                self.assertTrue(thread_started.wait(timeout=2.0))

                await kernel.close()
                self.assertEqual(worker_error, [])
                self.assertIn("delayed_worker_db_write_ok", events)
                self.assertLess(
                    events.index("delayed_worker_db_write_ok"),
                    events.index("runner_close_all_session_db_handles"),
                )
                self.assertTrue(db.closed)
                close_count_after_first = db.close_calls

                # Repeated close() must be safe and idempotent.
                await kernel.close()
                await kernel.close()
                self.assertEqual(db.close_calls, close_count_after_first)

            # Re-open SQLite file to verify the delayed worker's write landed before DB close.
            verify_conn = sqlite3.connect(root / "hermes-default/state.db")
            try:
                row = verify_conn.execute(
                    "SELECT value FROM state_meta WHERE key = 'heartbeat:worker'"
                ).fetchone()
                self.assertEqual(row, ("done",))
            finally:
                verify_conn.close()

    async def test_cancellation_mid_recovery_cleans_sqlite_handles_and_reraises_cancelled(self):
        with tempfile.TemporaryDirectory(prefix="mkhb-cancel-", dir="/tmp") as tmp:
            root = make_private_root(tmp)
            events = []
            manager_box = {}
            modules, profile_dbs = build_native_stubs(root, events=events, manager_box=manager_box)

            started_restore = asyncio.Event()
            release_restore = asyncio.Event()

            async def slow_restore(runner):
                events.append("restore_started")
                started_restore.set()
                await release_restore.wait()

            modules["gateway.run_heartbeat_restore"].restore_heartbeat_watches = slow_restore

            with patch.dict(sys.modules, modules):
                kernel = MimiKernel(**kernel_kwargs(root, restore_heartbeat=True))
                start_task = asyncio.create_task(kernel.start())
                await asyncio.wait_for(started_restore.wait(), timeout=2.0)
                start_task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await start_task

            self.assertIsNone(kernel.runner)
            self.assertIsNone(kernel.adapter)
            self.assertIsNone(kernel.lineage)
            self.assertTrue(profile_dbs["default"].closed)
            self.assertTrue(profile_dbs["ai-daily"].closed)
            self.assertIn("stop_heartbeat_poller", events)
            self.assertIn("runner_close_all_session_db_handles", events)

    async def test_cancellation_during_close_still_closes_sqlite_and_reraises_cancelled(self):
        with tempfile.TemporaryDirectory(prefix="mkhb-close-cancel-", dir="/tmp") as tmp:
            root = make_private_root(tmp)
            events = []
            manager_box = {}
            modules, profile_dbs = build_native_stubs(root, events=events, manager_box=manager_box)

            with patch.dict(sys.modules, modules):
                kernel = MimiKernel(**kernel_kwargs(root, restore_heartbeat=True))
                await kernel.start()
                waiting_in_stop = asyncio.Event()

                async def blocking_stop(_runner):
                    events.append("stop_gateway_wait")
                    waiting_in_stop.set()
                    await asyncio.sleep(10)

                with patch("mimi_orchestration.gateway.stop_gateway", side_effect=blocking_stop):
                    close_task = asyncio.create_task(kernel.close())
                    await asyncio.wait_for(waiting_in_stop.wait(), timeout=2.0)
                    close_task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await close_task

            self.assertIsNone(kernel.runner)
            self.assertTrue(profile_dbs["default"].closed)
            self.assertTrue(profile_dbs["ai-daily"].closed)

    async def test_product_runtime_start_wires_restore_heartbeat_true(self):
        with tempfile.TemporaryDirectory(prefix="mkhb-rt-", dir="/tmp") as tmp:
            base = Path(tmp).resolve()
            state = base / "state"
            frontend = base / "frontend"
            workspace = base / "workspace"
            state.mkdir(mode=0o700)
            frontend.mkdir(mode=0o700)
            workspace.mkdir(mode=0o700)
            (state / "kernel").mkdir(mode=0o700)
            (state / "kernel" / "run_agent.py").write_text("# stub\n")
            (state / "native-tools").mkdir(mode=0o700)
            (state / "native-tools" / "native-prepared.json").write_text("{}")
            auth = state / "authority"
            auth.mkdir(mode=0o700)
            for name in ("native-bearer", "issuer.key", "local-password"):
                path = auth / name
                path.write_text("secret-" + name + "-" + "x" * 32)
                path.chmod(0o600)
            key_file = state / "provider.key"
            key_file.write_text("test-only-key")
            key_file.chmod(0o600)
            from deploy.mimi_cli.native_prepare import COMMIT
            cfg_file = state / "product.json"
            cfg_file.write_text(json.dumps({
                "version": 1,
                "kernel_commit": COMMIT,
                "provider": "openai",
                "model": "test-model",
                "provider_key_file": str(key_file),
                "workspace": str(workspace),
            }))
            cfg_file.chmod(0o600)

            events = []
            manager_box = {}
            modules, profile_dbs = build_native_stubs(base, events=events, manager_box=manager_box)
            captured_kwargs = []

            class RecordingMimiKernel(MimiKernel):
                def __init__(self, **kwargs):
                    captured_kwargs.append(dict(kwargs))
                    super().__init__(**kwargs)

            yaml_mod = types.ModuleType("yaml")
            yaml_mod.safe_load = lambda raw: json.loads(raw) if raw and raw.strip().startswith("{") else {}
            yaml_mod.safe_dump = lambda data, **kw: json.dumps(data)

            tools_pkg = types.ModuleType("tools")
            tools_pkg.__path__ = []
            tools_discovery = types.ModuleType("tools.mcp_tool_discovery")
            tools_discovery.discover_mcp_tools = lambda names: ["mcp__assisthub-core__get_tasks"]
            tools_lifecycle = types.ModuleType("tools.mcp_tool_lifecycle")
            tools_lifecycle.shutdown_mcp_servers = lambda names=None: None

            class FakeAuthority:
                lock = threading.RLock()
                grants = {}
                def register(self, **_kw): return "ref-1"

            class FakeCore:
                def __init__(self, *_a, **_kw):
                    self.tool_authority = FakeAuthority()
                    self.store = types.SimpleNamespace(_lock=threading.RLock())
                    self.services = types.SimpleNamespace(material_authority=FakeAuthority(), store=self.store)
                    self.stopped = False
                def start(self): pass
                def stop(self): self.stopped = True

            core_srv_mod = types.ModuleType("assisthub_core.server")
            core_srv_mod.CoreServer = FakeCore
            core_rec_mod = types.ModuleType("assisthub_core.ui26_owned_socket_recovery")
            core_rec_mod.OwnedSocketRecovery = lambda core, root: None

            onboarding_mod = types.ModuleType("deploy.mimi_cli.mimi_onboarding")
            onboarding_mod.PROVIDER_KEYS = {"openai": "OPENAI_API_KEY"}
            onboarding_mod.OFFICIAL_ENDPOINT = "https://official.invalid"
            onboarding_mod.Onboarding = lambda *_a: types.SimpleNamespace(project_provider=lambda *a: None)

            exec_mod = types.ModuleType("deploy.mimi_cli.mimi_execution")
            exec_mod.load = lambda *_a: types.SimpleNamespace(
                capabilities=frozenset(),
                raw_pairs={},
                processes=(),
                inference_ports=lambda *_a: {},
                project=lambda *a: None,
            )
            exec_mod.authority_gate = lambda *_a: (lambda *a: True)

            inv_mod = types.ModuleType("deploy.mimi_cli.invocation_bootstrap")
            inv_mod.InvocationHost = lambda *_a, **_kw: types.SimpleNamespace(
                reference="inv-ref", native_attachment=lambda: {}, close=lambda: None
            )

            attach_mod = types.ModuleType("deploy.mimi_cli.native_attach")
            attach_mod.attach = lambda *_a, **_kw: types.SimpleNamespace(close=lambda: None)

            ctx_feat_mod = types.ModuleType("deploy.mimi_cli.mimi_context_features")
            from deploy.mimi_cli import mimi_context_features as real_ctx_features
            ctx_feat_mod.prepare_profiles = lambda *a, **kw: None
            ctx_feat_mod.session_dbs = real_ctx_features.session_dbs
            ctx_feat_mod.close_profile_handles = real_ctx_features.close_profile_handles

            skill_mod = types.ModuleType("deploy.mimi_cli.mimi_skill_features")
            skill_mod.SkillRuntime = types.SimpleNamespace(
                load=lambda *a: types.SimpleNamespace(views={}, release_factory=lambda *_: None, bind=lambda *_: None, close=lambda: None)
            )

            ent_mod = types.ModuleType("deploy.mimi_cli.mimi_enterprise")
            ent_mod.MimiEnterprise = lambda *a: types.SimpleNamespace(
                bind_core=lambda *a, **kw: None,
                material_turn_verifier=types.SimpleNamespace(clock=None, key=b"k" * 32),
                application_options=lambda *a: {"services": {}},
                close=lambda: None,
            )

            kernel_mod = types.ModuleType("deploy.mimi_cli.mimi_kernel")
            kernel_mod.MimiKernel = RecordingMimiKernel

            # Stop cleanly right after MimiKernel.start() via HermesClient sentinel
            # so we exercise real ProductRuntime.start() -> MimiKernel(restore_heartbeat=True) -> kernel.start()
            # without spinning up unrelated HTTP/enterprise subsystems.
            class StopAfterKernelProbe(Exception):
                pass

            server_pkg = types.ModuleType("server")
            server_pkg.__path__ = []
            live_factory_mod = types.ModuleType("server.live_factory")
            def stop_after_kernel(*_a, **_kw):
                raise StopAfterKernelProbe()
            live_factory_mod.build = stop_after_kernel
            server_features_pkg = types.ModuleType("server.features")
            server_features_pkg.__path__ = []
            target_role_pkg = types.ModuleType("server.features.target_role")
            target_role_pkg.__path__ = []
            target_role_hermes = types.ModuleType("server.features.target_role.hermes")
            target_role_hermes.HermesClient = stop_after_kernel

            ui26_host_mod = types.ModuleType("deploy.mimi_cli.ui26_host")
            ui26_host_mod.NativeTransport = object
            ui26_routines_mod = types.ModuleType("deploy.hermes.ui26_routines")
            ui26_routines_mod.HermesJobs = object
            ui26_materials_mod = types.ModuleType("adapters.multimodal.ui26_materials")
            ui26_materials_mod.HermesMessageReader = object

            stub_mods = {
                **modules,
                "yaml": yaml_mod,
                "tools": tools_pkg,
                "tools.mcp_tool_discovery": tools_discovery,
                "tools.mcp_tool_lifecycle": tools_lifecycle,
                "assisthub_core.server": core_srv_mod,
                "assisthub_core.ui26_owned_socket_recovery": core_rec_mod,
                "deploy.mimi_cli.mimi_onboarding": onboarding_mod,
                "deploy.mimi_cli.mimi_execution": exec_mod,
                "deploy.mimi_cli.invocation_bootstrap": inv_mod,
                "deploy.mimi_cli.native_attach": attach_mod,
                "deploy.mimi_cli.mimi_context_features": ctx_feat_mod,
                "deploy.mimi_cli.mimi_skill_features": skill_mod,
                "deploy.mimi_cli.mimi_enterprise": ent_mod,
                "deploy.mimi_cli.mimi_kernel": kernel_mod,
                "deploy.mimi_cli.ui26_host": ui26_host_mod,
                "deploy.hermes.ui26_routines": ui26_routines_mod,
                "adapters.multimodal.ui26_materials": ui26_materials_mod,
                "server": server_pkg,
                "server.live_factory": live_factory_mod,
                "server.features": server_features_pkg,
                "server.features.target_role": target_role_pkg,
                "server.features.target_role.hermes": target_role_hermes,
            }
            from deploy.mimi_cli.mimi_product_runtime import ProductRuntime
            with patch.dict(sys.modules, stub_mods):
                runtime = ProductRuntime(state, frontend, cfg_file)
                with self.assertRaises(StopAfterKernelProbe):
                    runtime.start()

            self.assertEqual(len(captured_kwargs), 1)
            self.assertIs(captured_kwargs[0].get("restore_heartbeat"), True)
            self.assertIsNone(runtime.kernel)
            self.assertEqual(manager_box["manager"].poller_start_calls, 1)
            self.assertEqual(manager_box["manager"].restore_calls, 1)
            self.assertIn("stop_heartbeat_poller", events)
            self.assertTrue(profile_dbs["default"].closed)
            self.assertTrue(profile_dbs["ai-daily"].closed)


if __name__ == "__main__":
    unittest.main()
