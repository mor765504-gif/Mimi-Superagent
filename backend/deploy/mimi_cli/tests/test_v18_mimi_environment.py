"""The persisted remote Seam-4 identities never permit local fallback."""
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

_HERMES_PLUGINS = str(Path(__file__).resolve().parents[2] / "hermes" / "plugins")
if _HERMES_PLUGINS not in sys.path:
    sys.path.insert(0, _HERMES_PLUGINS)

from deploy.mimi_cli.mimi_environment import EnvironmentRegistry, SilentHostFallbackError
from deploy.hermes.plugins.mimi_orchestration.gateway import HostPolicy


@pytest.mark.parametrize(("kind", "provider"), [
    ("remote_host", "byo_ssh"), ("cloud_vm", "tencent_cloud"), ("cloud_vm", "other_cloud"),
])
def test_remote_binding_reloads_and_does_not_allow_host_fallback(tmp_path, kind, provider):
    path = tmp_path / "environments.json"
    registry = EnvironmentRegistry(state_path=path)
    values = dict(kind=kind, provider=provider, os_name="linux", arch="x86_64",
                  session_id="task", workspace_root="/work", handoff_dir="/work/downloads",
                  capabilities=("shell", "files"))
    with pytest.raises(ValueError, match="non-local"):
        registry.create(**values)
    binding = registry.create(node_id="node:paired-1", **values)
    registry.ready(binding.environment_id)
    registry.select_environment("task", binding.environment_id)
    reloaded = EnvironmentRegistry(state_path=path)
    selected = reloaded.get_selected_environment("task")
    assert selected.environment_id == binding.environment_id
    assert selected.lease_id == binding.lease_id
    assert selected.provider == provider
    with pytest.raises(SilentHostFallbackError):
        reloaded.assert_tool_binding(scope_id="task", capability="shell", environment_id="env:host:local")


def test_remote_resolution_uses_bound_workspace_without_local_path(monkeypatch):
    policy = HostPolicy(SimpleNamespace(), {})
    policy.parents[("principal", "scope")] = (
        SimpleNamespace(source=object()), SimpleNamespace(session_cwd="/local-only"),
        {"execution_profiles": {"inherit": {"source_profile": "default"}},
         "resource_capacities": {"cpu": 1}}, None,
    )
    monkeypatch.setattr(f"{HostPolicy.__module__}._profile_name", lambda _: "default")
    bind = SimpleNamespace(environment_id="env:remote_host:paired", node_id="node:ssh-paired",
                           lease_id="lease:pinned", workspace_root="/remote/work")
    monkeypatch.setattr(policy, "_remote_target", lambda _: (bind, None, None, None))
    task = dict(principal_ref="principal", scope_ref="scope", execution_profile_ref="inherit",
                environment_ref="paired", remote_admission={"pin": {}}, lease_id=bind.lease_id)
    resolved, reason = policy._resolve_common(task)
    assert reason is None
    assert resolved[6] == "/remote/work"
    assert resolved[7]["node_id"] == "node:ssh-paired"


@pytest.mark.asyncio
async def test_remote_harness_recovers_the_same_run_after_transport_loss(monkeypatch):
    import sqlite3
    from deploy.hermes.plugins.mimi_orchestration.gateway import CloudHarnessBridge
    from deploy.hermes.plugins.mimi_orchestration.native_executor import NativeExecutor, migration_sql

    db = sqlite3.connect(":memory:")
    for sql in migration_sql():
        db.execute(sql)
    events = []
    calls = []
    bridge = CloudHarnessBridge(SimpleNamespace(_remote_target=lambda _: None))

    async def submit(_, payload, receive, *, timeout):
        calls.append(payload["operation"])
        receive({"session_id": "remote-sid", "run_id": "remote-run",
                 "event": {"type": "turn.started"}})
        raise OSError("lost SSH stream after remote admission")

    monkeypatch.setattr(bridge, "_request", submit)
    executor = NativeExecutor(db, bridge, events.append)
    binding = {"goal": "observe remote hostname", "environment_id": "env:remote_host:paired",
               "node_id": "node:ssh-paired"}
    await executor.ensure_started("attempt", {"task_revision": 1}, binding)
    await bridge.jobs["attempt"]
    assert executor._row("attempt")["phase"] == "UNKNOWN"

    restarted = CloudHarnessBridge(bridge.policy)

    async def read(_, payload, receive, *, timeout):
        calls.append(payload["operation"])
        assert payload["session_id"] == "remote-sid"
        assert payload["run_id"] == "remote-run"
        receive({"result": {"session_id": "remote-sid", "run_id": "remote-run",
                            "status": "completed", "plain_text": "remote-machine"}})

    monkeypatch.setattr(restarted, "_request", read)
    recovered = NativeExecutor(db, restarted, events.append)
    result = await recovered.observe("attempt")
    assert result["status"] == "TERMINAL"
    assert calls == ["submit", "read"]
    completed = next(event for event in events if event["kind"] == "execution_finished")
    assert completed["receipt"]["results"][0]["summary"] == "remote-machine"


def test_plan_replay_retains_initial_environment_after_selection_changes():
    import json
    import threading

    pin = {"provider_ref": "first", "environment_id": "env:remote_host:first",
           "node_id": "node:first", "lease_id": "lease:first"}
    decisions = {}
    store = SimpleNamespace(lock=threading.RLock(), get=lambda _table, key: decisions.get(key))
    runner = SimpleNamespace(_mimi_desktop_targets=object())
    policy = HostPolicy(runner, {})
    policy.runtime = SimpleNamespace(store=store)
    ctx = {"scope_ref": "scope", "principal_ref": "principal", "ui26_turn_ref": {}}
    # A real signed reference is required to attach the host selection.
    ctx["ui26_turn_ref"] = {"scope": ["owner", "default"], "operation_id": "turn"}
    request = {"request_id": "request", "nodes": [{"node_key": "task", "environment_ref": "work"}]}
    agent = SimpleNamespace(_mimi_remote_admission={"pin": pin})
    admitted = policy.pin_plan_environments(ctx, request, None, agent)
    from deploy.hermes.plugins.mimi_orchestration.contracts import stable_id
    decisions[stable_id("scope", "principal", "request")] = {
        "body": json.dumps({"payload": {"nodes": admitted["nodes"]}}),
    }
    agent._mimi_remote_admission = None  # The UI was switched back to local.
    replayed = policy.pin_plan_environments(ctx, request, None, agent)
    assert replayed == admitted
    assert replayed["nodes"][0]["lease_id"] == "lease:first"
