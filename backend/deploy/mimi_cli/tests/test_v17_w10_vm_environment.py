"""VNext17 W10 (Seam-4) unit & integration tests for unified VM/sandbox environments.

Covers:
- Seam-4 EnvironmentBinding schema & strict MTS-1 vs full VM separation
- Authoritative lifecycle state machine (create, ready, connect, stop, destroy, reap)
- Single selected environment enforcement across Shell, Files, Browser, and GUI
  with explicit cross-environment switch/transfer and ZERO silent host fallback
- Honest guest capability reporting (headless Linux VM/container reports GUI unsupported)
- Full same-environment Browser -> Shell -> Files -> GUI artifact loop (A13)
- Two concurrent isolated VM environments with zero cross-talk + shared host desktop lock (A14)
- Artifact persistence across VM destroy & clean directory/lease reaping
- Read-only host provider audit & Lima/Colima/Docker CLI argv verification
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest

from deploy.mimi_cli.mimi_environment import (
    CapabilityUnsupportedError,
    CrossEnvironmentTransferError,
    EnvironmentBinding,
    EnvironmentMismatchError,
    EnvironmentRegistry,
    LeaseConflictError,
    LifecycleTransitionError,
    SilentHostFallbackError,
)
from deploy.mimi_cli.mimi_vm_runtime import (
    ColimaVMDriver,
    CommandResult,
    DockerSandboxDriver,
    HostEnvironmentDriver,
    LimaVMDriver,
    MTS1SandboxDriver,
    MimiVMRuntime,
    VMProviderDriver,
    audit_providers,
    probe_guest_capabilities,
)


REPO_ROOT = Path(__file__).resolve().parents[3]
HERMES_SOURCE = Path("/Users/jeonchoi/Dev/vnext15-runtime/hermes-c07501ec")


def _completed(rc: int = 0, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=rc, stdout=stdout, stderr=stderr)


class _SimulatedGuestVMDriver(VMProviderDriver):
    """Deterministic VM driver fixture simulating isolated guest capabilities & shell execution."""

    def __init__(
        self,
        *,
        provider: str = "lima",
        kind: str = "vm",
        guest_os: str = "linux",
        guest_arch: str = "arm64",
        has_browser: bool = False,
        has_gui: bool = False,
    ) -> None:
        self.provider = provider
        self.kind = kind
        self.guest_os = guest_os
        self.guest_arch = guest_arch
        self.has_browser = has_browser
        self.has_gui = has_gui
        self.created: dict[str, dict] = {}
        self.stopped: set[str] = set()
        self.destroyed: set[str] = set()
        self.shell_history: list[tuple[str, str]] = []
        self._lock = threading.Lock()

    def create(self, binding: EnvironmentBinding, *, options=None) -> dict:
        ref = f"sim-{self.provider}-{binding.environment_id.split(':')[-1]}"
        with self._lock:
            self.created[binding.environment_id] = {
                "ref": ref,
                "workspace": binding.workspace_root,
                "handoff": binding.handoff_dir,
            }
        return {"provider_ref": ref}

    def ready_probe(self, binding: EnvironmentBinding):
        def fake_exec(cmd: str) -> CommandResult:
            if "mimi-shell-ok" in cmd:
                return CommandResult(0, "mimi-shell-ok\n")
            if "command -v cog" in cmd or "wpewebkit-webdriver" in cmd or "WPE_OK:" in cmd:
                if self.has_browser:
                    return CommandResult(0, "WPE_OK:/var/lib/mimi-wpe-rootfs/usr/bin/cog|0.18.5 (WPE WebKit 2.54.3)\n")
                return CommandResult(0, "")
            if "DISPLAY_READY" in cmd:
                return CommandResult(0, "DISPLAY_READY\n" if self.has_gui else "NO_DISPLAY\n")
            if "DARWIN_GUI_READY" in cmd:
                return CommandResult(0, "DARWIN_GUI_READY\n" if self.has_gui else "NO_DARWIN_GUI\n")
            return CommandResult(0, "")

        caps, details = probe_guest_capabilities(
            kind=self.kind,
            provider=self.provider,
            os_name=self.guest_os,
            workspace_root=binding.workspace_root,
            handoff_dir=binding.handoff_dir,
            exec_fn=fake_exec,
        )
        return self.guest_os, self.guest_arch, caps, details

    def exec_shell(self, binding: EnvironmentBinding, command: str, *, timeout: float = 60.0, env=None) -> CommandResult:
        with self._lock:
            if binding.environment_id in self.destroyed:
                return CommandResult(1, "", "vm_destroyed")
            self.shell_history.append((binding.environment_id, command))
        # Run strictly inside the environment's isolated workspace_root with env tags.
        merged_env = {
            "PATH": "/usr/bin:/bin",
            "MIMI_ENVIRONMENT_ID": binding.environment_id,
            "MIMI_WORKSPACE_ROOT": binding.workspace_root,
            "MIMI_HANDOFF_DIR": binding.handoff_dir,
        }
        if env:
            merged_env.update(env)
        proc = subprocess.run(
            ["/bin/sh", "-c", command],
            cwd=binding.workspace_root,
            env=merged_env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return CommandResult(proc.returncode, proc.stdout, proc.stderr)

    def stop(self, binding: EnvironmentBinding) -> dict:
        with self._lock:
            self.stopped.add(binding.environment_id)
        return {"stopped": True}

    def destroy(self, binding: EnvironmentBinding) -> dict:
        with self._lock:
            self.destroyed.add(binding.environment_id)
        return {"destroyed": True}


class Seam4ContractAndSeparationTests(unittest.TestCase):
    def test_seam4_binding_schema_and_normalization(self):
        binding = EnvironmentBinding(
            environment_id="env:vm:lima-01",
            node_id="node:local",
            session_id="sess-1",
            lease_id="lease:abc123",
            kind="vm",
            provider="lima",
            os="Linux",
            arch="aarch64",
            capabilities=("files", "shell"),
            lifecycle_state="ready",
            workspace_root="/tmp/env1/workspace",
            handoff_dir="/tmp/env1/handoff",
        )
        seam = binding.to_seam_dict()
        self.assertEqual(
            set(seam.keys()),
            {
                "environment_id",
                "node_id",
                "session_id",
                "lease_id",
                "kind",
                "provider",
                "os",
                "arch",
                "capabilities",
                "lifecycle_state",
                "workspace_root",
                "handoff_dir",
            },
        )
        self.assertEqual(seam["os"], "linux")
        self.assertEqual(seam["arch"], "arm64")
        self.assertEqual(seam["capabilities"], ["shell", "files"])
        rebuilt = EnvironmentBinding.from_dict(binding.to_dict())
        self.assertEqual(rebuilt.to_seam_dict(), seam)

    def test_mts1_strictly_separated_from_full_vm_and_matches_plugin_identity(self):
        # MTS-1 can NEVER claim kind="vm" or browser/gui capabilities.
        with self.assertRaisesRegex(ValueError, "cannot declare kind='vm'"):
            EnvironmentBinding(
                environment_id="env:vm:mts1-fake",
                node_id="node:local",
                session_id="s1",
                lease_id="lease:1",
                kind="vm",
                provider="mts1",
                os="linux",
                arch="x86_64",
                capabilities=("shell", "files"),
                lifecycle_state="ready",
                workspace_root="/workspace",
                handoff_dir="/outbox",
            )
        for bad_cap in (("shell", "files", "gui"), ("shell", "files", "browser")):
            with self.subTest(bad_cap=bad_cap), self.assertRaisesRegex(ValueError, "Historical MTS-1"):
                EnvironmentBinding(
                    environment_id="env:sandbox:mts1-1",
                    node_id="node:local",
                    session_id="s1",
                    lease_id="lease:1",
                    kind="sandbox",
                    provider="mts1",
                    os="linux",
                    arch="x86_64",
                    capabilities=bad_cap,
                    lifecycle_state="ready",
                    workspace_root="/workspace",
                    handoff_dir="/outbox",
                )

        # Load the actual deploy/hermes/terminal-sandbox plugin identity and validate against Seam-4.
        plugin_path = REPO_ROOT / "deploy" / "hermes" / "terminal-sandbox" / "plugin" / "__init__.py"
        spec = importlib.util.spec_from_file_location("mts1_plugin_v17", plugin_path)
        mod = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        ident = mod.environment_identity()
        binding = EnvironmentBinding.from_dict(ident)
        self.assertEqual(binding.kind, "sandbox")
        self.assertEqual(binding.provider, "mts1")
        self.assertEqual(binding.capabilities, ("shell", "files"))
        self.assertFalse(ident["is_full_vm"])

    def test_provider_kind_and_path_invariants_enforced(self):
        with self.assertRaises(ValueError):
            EnvironmentBinding(
                environment_id="env:vm:docker-not-vm",
                node_id="node:local",
                session_id="s1",
                lease_id="lease:1",
                kind="vm",
                provider="docker",
                os="linux",
                arch="arm64",
                capabilities=("shell", "files"),
                lifecycle_state="ready",
                workspace_root="/workspace",
                handoff_dir="/handoff",
            )
        with self.assertRaises(ValueError):
            EnvironmentBinding(
                environment_id="env:vm:bad-path",
                node_id="node:local",
                session_id="s1",
                lease_id="lease:1",
                kind="vm",
                provider="lima",
                os="linux",
                arch="arm64",
                capabilities=("shell",),
                lifecycle_state="ready",
                workspace_root="/tmp/../escape",
                handoff_dir="/tmp/handoff",
            )


class SingleEnvironmentEnforcementAndFallbackTests(unittest.TestCase):
    def test_single_environment_enforced_and_silent_host_fallback_forbidden(self):
        with tempfile.TemporaryDirectory() as d:
            driver = _SimulatedGuestVMDriver(provider="lima", kind="vm", has_browser=True, has_gui=False)
            host_driver = HostEnvironmentDriver(cua_driver_path=None)
            runtime = MimiVMRuntime(
                base_dir=d,
                drivers={"lima": driver, "macos-host": host_driver},
            )
            vm_env = runtime.create_environment(kind="vm", provider="lima", session_id="sess-vm", stable_id="alpha")
            vm_env = runtime.ready_environment(vm_env.environment_id)
            vm_env = runtime.connect_environment(vm_env.environment_id, scope_id="task-1")

            host_env = runtime.create_environment(kind="host", provider="macos-host", session_id="sess-host", stable_id="local")
            host_env = runtime.ready_environment(host_env.environment_id)

            # Shell, Files, Browser all resolve strictly to the selected VM environment.
            dl = runtime.record_browser_download("task-1", "report.txt", b"hello-vm", source_url="https://example.test/report.txt")
            self.assertEqual(dl["binding"]["environment_id"], vm_env.environment_id)

            sh = runtime.execute_shell("task-1", "cat \"$MIMI_HANDOFF_DIR/report.txt\" > out.txt && cat out.txt")
            self.assertEqual(sh["returncode"], 0)
            self.assertEqual(sh["stdout"], "hello-vm")
            self.assertEqual(sh["binding"]["environment_id"], vm_env.environment_id)

            rd = runtime.read_file("task-1", "out.txt", area="workspace")
            self.assertEqual(rd["data"], b"hello-vm")
            self.assertEqual(rd["sha256"], dl["sha256"])

            # Headless Linux VM honestly reports GUI unsupported -> fails explicitly, NEVER falls back to host.
            self.assertNotIn("gui", vm_env.capabilities)
            self.assertFalse(vm_env.capability_details["gui"]["supported"])
            self.assertEqual(vm_env.capability_details["gui"]["reason"], "linux_vm_lacks_gui_desktop")
            with self.assertRaises(CapabilityUnsupportedError) as gui_err:
                runtime.dispatch_gui_action("task-1", {"op": "open", "path": "report.txt"})
            self.assertEqual(gui_err.exception.code, "CAPABILITY_UNSUPPORTED")

            # Attempting silent host fallback via explicit host environment_id OR allow_host_fallback=True is FORBIDDEN.
            for call in (
                lambda: runtime.execute_shell("task-1", "id", environment_id=host_env.environment_id),
                lambda: runtime.execute_shell("task-1", "id", allow_host_fallback=True),
                lambda: runtime.read_file("task-1", "out.txt", environment_id=host_env.environment_id),
                lambda: runtime.record_browser_download("task-1", "x.bin", b"1", environment_id=host_env.environment_id),
                lambda: runtime.dispatch_gui_action("task-1", {"op": "click"}, environment_id=host_env.environment_id),
                lambda: runtime.dispatch_gui_action("task-1", {"op": "click"}, allow_host_fallback=True),
            ):
                with self.assertRaises(SilentHostFallbackError) as err:
                    call()
                self.assertEqual(err.exception.code, "SILENT_HOST_FALLBACK_FORBIDDEN")

            # Implicitly switching scope to host without allow_switch=True also fails with SilentHostFallbackError.
            with self.assertRaises(SilentHostFallbackError):
                runtime.registry.select_environment("task-1", host_env.environment_id, allow_switch=False)

            # Explicit cross-environment artifact transfer is allowed, verified by SHA-256, and audited.
            xfer = runtime.transfer_artifact(
                source_environment_id=vm_env.environment_id,
                target_environment_id=host_env.environment_id,
                relative_path="report.txt",
                source_area="handoff",
                dest_name="from-vm-report.txt",
                reason="deliver_to_host_conversation",
                actor="user:task-1",
            )
            self.assertEqual(xfer.sha256, dl["sha256"])
            self.assertEqual(Path(xfer.target_path).read_bytes(), b"hello-vm")
            self.assertEqual(len(runtime.registry.transfer_history), 1)

            # Explicit switch with allow_switch=True is recorded in audit history.
            switch_receipt = runtime.registry.select_environment(
                "task-1",
                host_env.environment_id,
                allow_switch=True,
                reason="user_approved_host_handoff",
                actor="user:task-1",
            )
            self.assertIsNotNone(switch_receipt)
            assert switch_receipt is not None
            self.assertEqual(switch_receipt.from_environment_id, vm_env.environment_id)
            self.assertEqual(switch_receipt.to_environment_id, host_env.environment_id)
            self.assertEqual(len(runtime.registry.switch_history), 1)

    def test_cross_environment_transfer_rejects_traversal_and_symlinks(self):
        with tempfile.TemporaryDirectory() as d:
            driver = _SimulatedGuestVMDriver(provider="lima", kind="vm")
            runtime = MimiVMRuntime(base_dir=d, drivers={"lima": driver})
            env_a = runtime.ready_environment(
                runtime.create_environment(kind="vm", provider="lima", session_id="s-a", stable_id="a").environment_id
            )
            env_b = runtime.ready_environment(
                runtime.create_environment(kind="vm", provider="lima", session_id="s-b", stable_id="b").environment_id
            )
            secret = Path(d) / "outside-secret.txt"
            secret.write_text("do-not-leak")
            (Path(env_a.handoff_dir) / "escape.txt").symlink_to(secret)

            with self.assertRaises(CrossEnvironmentTransferError):
                runtime.transfer_artifact(
                    source_environment_id=env_a.environment_id,
                    target_environment_id=env_b.environment_id,
                    relative_path="../outside-secret.txt",
                )
            with self.assertRaises(CrossEnvironmentTransferError):
                runtime.transfer_artifact(
                    source_environment_id=env_a.environment_id,
                    target_environment_id=env_b.environment_id,
                    relative_path="escape.txt",
                )

    def test_gui_capable_guest_completes_mixed_browser_shell_files_gui_loop(self):
        """A13 contract: when a guest actually supports GUI + Browser + Shell + Files,
        all four operate on the exact same environment_id and content SHA-256."""
        with tempfile.TemporaryDirectory() as d:
            gui_calls: list[dict] = []

            def fake_gui_exec(ctx, action):
                target = Path(ctx.handoff_dir) / action["filename"]
                raw = target.read_bytes()
                gui_calls.append({"environment_id": ctx.environment_id, "sha256": hashlib.sha256(raw).hexdigest()})
                return {"opened": True, "environment_id": ctx.environment_id, "bytes": len(raw)}

            driver = _SimulatedGuestVMDriver(provider="lima", kind="vm", has_browser=True, has_gui=True)
            runtime = MimiVMRuntime(base_dir=d, drivers={"lima": driver}, gui_executor=fake_gui_exec)
            vm = runtime.create_environment(kind="vm", provider="lima", session_id="s-gui", stable_id="gui-vm")
            vm = runtime.ready_environment(vm.environment_id)
            self.assertEqual(vm.capabilities, ("shell", "files", "browser", "gui"))
            runtime.connect_environment(vm.environment_id, scope_id="task-gui")

            dl = runtime.record_browser_download("task-gui", "invoice.csv", b"id,amt\n1,42\n")
            sh = runtime.execute_shell("task-gui", "wc -l < \"$MIMI_HANDOFF_DIR/invoice.csv\"")
            self.assertEqual(sh["returncode"], 0)
            self.assertEqual(sh["stdout"].strip(), "2")
            rd = runtime.read_file("task-gui", "invoice.csv", area="handoff")
            self.assertEqual(rd["sha256"], dl["sha256"])
            gui = runtime.dispatch_gui_action("task-gui", {"op": "open", "filename": "invoice.csv"})
            self.assertEqual(gui["status"], "ok")
            self.assertEqual(gui["binding"]["environment_id"], vm.environment_id)
            self.assertEqual(gui_calls[0]["environment_id"], vm.environment_id)
            self.assertEqual(gui_calls[0]["sha256"], dl["sha256"])


class ConcurrentIsolationLifecycleAndCleanupTests(unittest.TestCase):
    def test_two_concurrent_isolated_environments_zero_crosstalk_and_independent_teardown(self):
        """A14 contract: 2 concurrent isolated VMs run Shell/Files/Browser/GUI without
        cross-talk; destroying one leaves the other completely unaffected."""
        with tempfile.TemporaryDirectory() as d:
            gui_log: list[tuple[str, str]] = []
            gui_lock = threading.Lock()

            def gui_exec(ctx, action):
                time.sleep(0.02)
                with gui_lock:
                    gui_log.append((ctx.environment_id, action["marker"]))
                return {"marker": action["marker"], "env": ctx.environment_id}

            driver = _SimulatedGuestVMDriver(provider="lima", kind="vm", has_browser=True, has_gui=True)
            runtime = MimiVMRuntime(base_dir=d, drivers={"lima": driver}, gui_executor=gui_exec)

            env_a = runtime.connect_environment(
                runtime.ready_environment(
                    runtime.create_environment(kind="vm", provider="lima", session_id="sess-a", stable_id="iso-a").environment_id
                ).environment_id,
                scope_id="scope-a",
            )
            env_b = runtime.connect_environment(
                runtime.ready_environment(
                    runtime.create_environment(kind="vm", provider="lima", session_id="sess-b", stable_id="iso-b").environment_id
                ).environment_id,
                scope_id="scope-b",
            )

            self.assertNotEqual(env_a.environment_id, env_b.environment_id)
            self.assertNotEqual(env_a.lease_id, env_b.lease_id)
            self.assertNotEqual(env_a.workspace_root, env_b.workspace_root)
            self.assertNotEqual(env_a.handoff_dir, env_b.handoff_dir)
            self.assertNotEqual(
                runtime.browser_profile_dir(env_a.environment_id),
                runtime.browser_profile_dir(env_b.environment_id),
            )

            def run_isolated_worker(scope_id: str, env_id: str, marker: str):
                dl = runtime.record_browser_download(scope_id, "payload.txt", marker.encode())
                sh = runtime.execute_shell(
                    scope_id,
                    f"printf '%s:%s' \"$MIMI_ENVIRONMENT_ID\" \"$(cat \"$MIMI_HANDOFF_DIR/payload.txt\")\" > result.txt",
                )
                rd = runtime.read_file(scope_id, "result.txt", area="workspace")
                gui = runtime.dispatch_gui_action(scope_id, {"op": "verify", "marker": marker})
                return dl, sh, rd, gui

            with ThreadPoolExecutor(max_workers=2) as pool:
                fut_a = pool.submit(run_isolated_worker, "scope-a", env_a.environment_id, "ALPHA-SECRET")
                fut_b = pool.submit(run_isolated_worker, "scope-b", env_b.environment_id, "BETA-SECRET")
                dl_a, sh_a, rd_a, gui_a = fut_a.result()
                dl_b, sh_b, rd_b, gui_b = fut_b.result()

            self.assertEqual(sh_a["returncode"], 0)
            self.assertEqual(sh_b["returncode"], 0)
            self.assertEqual(rd_a["data"].decode(), f"{env_a.environment_id}:ALPHA-SECRET")
            self.assertEqual(rd_b["data"].decode(), f"{env_b.environment_id}:BETA-SECRET")
            self.assertEqual(gui_a["result"]["env"], env_a.environment_id)
            self.assertEqual(gui_b["result"]["env"], env_b.environment_id)

            # Cross-environment tool attempt between concurrent VMs fails explicitly.
            with self.assertRaises(EnvironmentMismatchError):
                runtime.read_file("scope-a", "result.txt", environment_id=env_b.environment_id)

            # Stop and destroy env_a while preserving artifacts -> env_b MUST stay healthy & unaffected.
            stopped_a = runtime.stop_environment(env_a.environment_id)
            self.assertEqual(stopped_a.lifecycle_state, "stopped")
            destroy_receipt = runtime.destroy_environment(env_a.environment_id, preserve_artifacts=True, cleanup_dirs=True)
            self.assertEqual(destroy_receipt["lifecycle_state"], "destroyed")
            self.assertTrue(destroy_receipt["dirs_removed"])
            self.assertFalse(Path(env_a.workspace_root).exists())
            self.assertEqual(len(destroy_receipt["archived_artifacts"]), 1)
            archived_path = Path(destroy_receipt["archived_artifacts"][0]["archived_path"])
            self.assertTrue(archived_path.is_file())
            self.assertEqual(archived_path.read_bytes(), b"ALPHA-SECRET")
            self.assertEqual(destroy_receipt["archived_artifacts"][0]["sha256"], dl_a["sha256"])

            # Verify env_b is completely untouched and still executing cleanly!
            still_b = runtime.read_file("scope-b", "result.txt", area="workspace")
            self.assertEqual(still_b["data"].decode(), f"{env_b.environment_id}:BETA-SECRET")
            sh_b2 = runtime.execute_shell("scope-b", "printf still-alive")
            self.assertEqual(sh_b2["stdout"], "still-alive")
            self.assertEqual(runtime.registry.get(env_b.environment_id).lifecycle_state, "running")

            # Clean destroy without preserving artifacts removes env_b directories cleanly.
            destroy_b = runtime.destroy_environment(env_b.environment_id, preserve_artifacts=False, cleanup_dirs=True)
            self.assertEqual(destroy_b["archived_artifacts"], [])
            self.assertFalse(Path(env_b.workspace_root).exists())

    def test_shared_host_desktop_gui_lock_prevents_concurrent_conflict(self):
        registry = EnvironmentRegistry()
        h1 = registry.create(
            kind="host",
            provider="macos-host",
            os_name="darwin",
            arch="arm64",
            session_id="s1",
            workspace_root="/tmp/h1/ws",
            handoff_dir="/tmp/h1/ho",
            capabilities=("shell", "files", "gui"),
        )
        h2 = registry.create(
            kind="host",
            provider="macos-host",
            os_name="darwin",
            arch="arm64",
            session_id="s2",
            workspace_root="/tmp/h2/ws",
            handoff_dir="/tmp/h2/ho",
            capabilities=("shell", "files", "gui"),
        )
        registry.acquire_surface_lock(h1.environment_id, "gui", owner_id="task-a")
        with self.assertRaises(LeaseConflictError):
            registry.acquire_surface_lock(h2.environment_id, "gui", owner_id="task-b")
        registry.release_surface_lock(h1.environment_id, "gui", owner_id="task-a")
        lock2 = registry.acquire_surface_lock(h2.environment_id, "gui", owner_id="task-b")
        self.assertEqual(lock2["owner_id"], "task-b")

    def test_lifecycle_transitions_reap_and_registry_persistence(self):
        with tempfile.TemporaryDirectory() as d:
            state_file = Path(d) / "registry.json"
            driver = _SimulatedGuestVMDriver(provider="lima", kind="vm")
            rt = MimiVMRuntime(base_dir=d, registry=EnvironmentRegistry(state_path=state_file), drivers={"lima": driver})

            short_env = rt.create_environment(
                kind="vm", provider="lima", session_id="s-short", stable_id="expiring", lease_ttl_seconds=10.0
            )
            # Cannot connect while still creating.
            with self.assertRaises(LifecycleTransitionError):
                rt.connect_environment(short_env.environment_id, scope_id="scope-short")

            rt.ready_environment(short_env.environment_id)
            rt.connect_environment(short_env.environment_id, scope_id="scope-short")

            healthy_env = rt.create_environment(
                kind="vm", provider="lima", session_id="s-long", stable_id="healthy", lease_ttl_seconds=3600.0
            )
            rt.ready_environment(healthy_env.environment_id)
            rt.connect_environment(healthy_env.environment_id, scope_id="scope-long")

            # Reload from persisted JSON and verify identity/selection durability.
            reloaded = EnvironmentRegistry(state_path=state_file)
            self.assertEqual(reloaded.get(healthy_env.environment_id).lifecycle_state, "running")
            self.assertEqual(reloaded.get_selected_environment("scope-long").environment_id, healthy_env.environment_id)

            # Reap after short lease expires -> only short_env reaped, healthy_env survives.
            future_now = time.time() + 60.0
            reaped = rt.reap_environments(now=future_now)
            self.assertEqual([r["environment_id"] for r in reaped], [short_env.environment_id])
            self.assertEqual(reaped[0]["reason"], "lease_expired")
            self.assertEqual(rt.registry.get(short_env.environment_id).lifecycle_state, "destroyed")
            self.assertEqual(rt.registry.get(healthy_env.environment_id).lifecycle_state, "running")

            # Destroyed environment is terminal; cannot transition back to ready.
            with self.assertRaises(LifecycleTransitionError):
                rt.registry.ready(short_env.environment_id)


class ProviderAuditAndDriverArgvTests(unittest.TestCase):
    def test_host_provider_audit_is_honest_and_separates_mts1_from_vms(self):
        report = audit_providers(
            repo_root=REPO_ROOT,
            hermes_source=HERMES_SOURCE if HERMES_SOURCE.exists() else None,
        )
        providers = report["providers"]
        self.assertEqual(providers["mts1"]["kind"], "sandbox")
        self.assertFalse(providers["mts1"]["is_full_vm"])
        self.assertEqual(providers["mts1"]["capabilities"], ["shell", "files"])
        self.assertEqual(providers["mts1"]["unsupported_capabilities"], ["browser", "gui"])
        self.assertEqual(providers["mts1"]["network_policy"], "offline")

        self.assertEqual(providers["lima"]["kind"], "vm")
        self.assertTrue(providers["lima"]["is_full_vm"])
        self.assertFalse(providers["lima"]["default_guest_gui_supported"])

        self.assertEqual(providers["colima"]["kind"], "vm")
        self.assertTrue(providers["colima"]["is_full_vm"])

        self.assertEqual(providers["docker"]["kind"], "sandbox")
        self.assertFalse(providers["docker"]["is_full_vm"])

        self.assertIn("tart", report["other_vm_tools"])
        self.assertIn("lume", report["other_vm_tools"])
        self.assertIn("vfkit", report["other_vm_tools"])

        if HERMES_SOURCE.exists():
            self.assertTrue(report["hermes_backends"]["audited"])
            self.assertFalse(report["hermes_backends"]["has_builtin_lima_or_colima"])
            self.assertIn("docker", report["hermes_backends"]["builtin_terminal_backends"])

    def test_lima_colima_docker_and_mts1_drivers_construct_safe_argv_and_probe_honestly(self):
        seen_argv: list[list[str]] = []

        def fake_runner(argv, **kwargs):
            cmd = list(argv)
            seen_argv.append(cmd)
            joined = " ".join(cmd)
            if "uname -s" in joined:
                return _completed(0, "Linux\naarch64\n")
            if "mimi-shell-ok" in joined:
                return _completed(0, "mimi-shell-ok\n")
            if "command -v ego-browser" in joined:
                return _completed(1, "")
            if "DISPLAY_READY" in joined:
                return _completed(0, "NO_DISPLAY\n")
            return _completed(0, "ok\n")

        with tempfile.TemporaryDirectory() as d:
            rt = MimiVMRuntime(
                base_dir=d,
                drivers={
                    "lima": LimaVMDriver(binary="/usr/local/bin/limactl", runner=fake_runner),
                    "colima": ColimaVMDriver(binary="/usr/local/bin/colima", runner=fake_runner),
                    "docker": DockerSandboxDriver(binary="/usr/local/bin/docker", runner=fake_runner),
                    "mts1": MTS1SandboxDriver(runner=fake_runner),
                },
            )
            # Lima VM
            lima = rt.ready_environment(
                rt.create_environment(kind="vm", provider="lima", session_id="s1", stable_id="l1").environment_id
            )
            self.assertEqual(lima.os, "linux")
            self.assertEqual(lima.arch, "arm64")
            self.assertEqual(lima.capabilities, ("shell", "files"))
            self.assertFalse(lima.capability_details["gui"]["supported"])
            rt.stop_environment(lima.environment_id)
            rt.destroy_environment(lima.environment_id)

            # Colima VM
            colima = rt.ready_environment(
                rt.create_environment(kind="vm", provider="colima", session_id="s2", stable_id="c1").environment_id
            )
            self.assertEqual(colima.capabilities, ("shell", "files"))
            rt.stop_environment(colima.environment_id)
            rt.destroy_environment(colima.environment_id)

            # Docker hardened offline sandbox
            dock = rt.ready_environment(
                rt.create_environment(
                    kind="sandbox", provider="docker", session_id="s3", stable_id="d1", network_policy="offline"
                ).environment_id
            )
            self.assertEqual(dock.kind, "sandbox")
            self.assertEqual(dock.capabilities, ("shell", "files"))
            self.assertFalse(dock.capability_details["gui"]["supported"])
            rt.stop_environment(dock.environment_id)
            rt.destroy_environment(dock.environment_id)

            # MTS-1 sandbox
            mts = rt.ready_environment(
                rt.create_environment(kind="sandbox", provider="mts1", session_id="s4", stable_id="m1").environment_id
            )
            self.assertEqual(mts.kind, "sandbox")
            self.assertEqual(mts.network_policy, "offline")
            self.assertEqual(mts.capabilities, ("shell", "files"))
            self.assertFalse(mts.capability_details["gui"]["supported"])
            self.assertFalse(mts.capability_details["browser"]["supported"])

        docker_runs = [argv for argv in seen_argv if argv[:2] == ["/usr/local/bin/docker", "run"]]
        self.assertEqual(len(docker_runs), 1)
        self.assertIn("--cap-drop=ALL", docker_runs[0])
        self.assertIn("--security-opt=no-new-privileges", docker_runs[0])
        self.assertIn("--network", docker_runs[0])
        self.assertIn("none", docker_runs[0])

        lima_starts = [argv for argv in seen_argv if argv[:2] == ["/usr/local/bin/limactl", "start"]]
        self.assertEqual(len(lima_starts), 1)
        self.assertIn("--tty=false", lima_starts[0])
        self.assertIn("--mount-only", lima_starts[0])
        self.assertNotIn("--mount-writable", lima_starts[0])
        self.assertIn(f"{lima.workspace_root}:w", lima_starts[0])
        self.assertIn(f"{lima.handoff_dir}:w", lima_starts[0])

        colima_starts = [argv for argv in seen_argv if argv[:2] == ["/usr/local/bin/colima", "start"]]
        self.assertEqual(len(colima_starts), 1)
        self.assertIn("--profile", colima_starts[0])


if __name__ == "__main__":
    unittest.main()
