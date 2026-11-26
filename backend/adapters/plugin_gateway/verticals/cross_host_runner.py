"""Cross-Host Ordinary User Task Runner (V17P-W11 / Gate P18).

Coordinates ONE ordinary Mimi user task across TWO distinct real execution hosts:
- **Host A**: Real `CanonicalMcpManager` (`W05`) + `HostAuthorityAdapter` (`W07`) calling the real
  stdio Blueprint MCP plugin (`blueprint_mcp_server.py`), producing a typed scoped intermediate
  `capability/v1` `EvidencePack` JSON artifact.
- **Host B**: Real isolated DSH Cordis host (`runtime/plugin-host/cordis-host/host.mjs` running
  under macOS `sandbox-exec` via `v17p-ipc/1` authenticated 0600 UDS) executing a verified scoped
  Cordis plugin (`cordis_evidence_verifier_plugin.mjs` or pinned MIT `dsh-test-autofix@0.1.3`)
  consuming ONLY the scoped intermediate artifact (never ambient secrets or full filesystem!).

Guarantees:
- Durable boundary checkpoint between Host A -> Host B stored strictly under
  `PluginStoreLayout.domain_dir_for("mimi.vertical.cross_host")` (zero shadow SQLite DB,
  zero second global scheduler).
- Crash / interrupt at boundary + restart resume WITHOUT re-invoking already-committed Host A
  external side effects (`host_a_effect_count == 1` across resume!).
- Strict pre-transport `HostAuthorityAdapter` + `RevocationFence` check BEFORE Host B executes
  (revoked Host B grant fails closed with `E_GRANT_REVOKED`, `host_b_effect_count == 0`).
- Truthful unified status readable identically by BOTH UI (`capability/v1` `PluginInvocationResult`
  + `mimi-ui/1` `PluginUiEvent` frames) and CLI (`cli_view`).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
from typing import Any

from adapters.capability_contracts.models import (
    EvidenceItem,
    EvidencePack,
    MaterialRef,
)
from adapters.plugin_gateway.contracts import (
    CONTRACT_VERSION,
    CapabilityGrant,
    HostIdentityRef,
    IPC_PROTOCOL_VERSION,
    IpcRequest,
    IpcResponse,
    MIMI_UI_CONTRACT,
    PluginCapabilityBinding,
    PluginContractError,
    PluginInvocationResult,
    PluginUiEvent,
    compute_handshake_mac,
    decode_ipc_frame,
    encode_ipc_frame,
    validate_error_envelope,
)
from adapters.plugin_gateway.mcp import CanonicalMcpManager
from adapters.plugin_gateway.security import HostAuthorityAdapter

from .blueprint_workflow import (
    BLUEPRINT_PLUGIN_ID,
    BLUEPRINT_PROVIDER_ID,
    BLUEPRINT_SERVER_ID,
    BLUEPRINT_VERSION,
    mount_blueprint_mcp_session,
)
from .storage import DomainStateStore, sha256_bytes, utc_now_iso, validate_safe_key

CROSS_HOST_PLUGIN_ID = "mimi.vertical.cross_host"
CROSS_HOST_VERSION = "1.0.0"

CORDIS_HOST_BRIDGE_SCRIPT = Path(__file__).resolve().with_name("cordis_host_bridge.mjs")
CORDIS_VERIFIER_PLUGIN_PATH = Path(__file__).resolve().with_name("cordis_evidence_verifier_plugin.mjs")
CORDIS_VERIFIER_PLUGIN_ID = "mimi.cordis.evidence-verifier"
CORDIS_VERIFIER_VERSION = "1.0.0"
CORDIS_PROVIDER_ID = "cordis-host"
CORDIS_SERVER_ID = "mimi.cordis.evidence-verifier"
CORDIS_TOOL_NAME = "verify_evidence_pack"


def _resolve_node_binary(explicit: str | None = None) -> str:
    if explicit:
        return explicit
    for candidate in (
        shutil.which("node"),
        os.path.expanduser("~/.local/bin/node"),
        "/opt/homebrew/bin/node",
        "/usr/local/bin/node",
    ):
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return candidate
    raise PluginContractError("E_UNSUPPORTED", "Node.js binary is required to run isolated W04 Cordis host")


class CordisHostClient:
    """Real Python supervisor + `v17p-ipc/1` authenticated 0600 UDS client for W04 `CordisHost`."""

    def __init__(
        self,
        *,
        plugin_roots: Sequence[str | Path],
        allowed_read_paths: Sequence[str | Path],
        allowed_write_paths: Sequence[str | Path] = (),
        grants: Mapping[str, Any] | None = None,
        require_os_isolation: bool = True,
        node_exec: str | None = None,
        peer_id: str = "mimi-w11-cross-host",
    ) -> None:
        self._plugin_roots = [str(Path(os.path.realpath(str(p)))) for p in plugin_roots]
        self._allowed_read_paths = [str(Path(os.path.realpath(str(p)))) for p in allowed_read_paths]
        self._allowed_write_paths = [str(Path(os.path.realpath(str(p)))) for p in allowed_write_paths]
        self._grants = dict(grants) if grants is not None else {
            "subprocess": False,
            "allowedCwds": [],
            "network": False,
        }
        self._require_os_isolation = bool(require_os_isolation)
        self._node_exec = _resolve_node_binary(node_exec)
        self._peer_id = peer_id
        self._session_token = secrets.token_hex(32)
        self._sock_dir: str | None = None
        self._socket_path: str | None = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._sock: socket.socket | None = None
        self._sock_reader = None
        self._req_counter = 0
        self.isolation_info: dict[str, Any] | None = None
        self.worker_pid: int | None = None

    def start(self, *, startup_timeout_s: float = 15.0) -> dict[str, Any]:
        # Keep UDS path short under /tmp so macOS AF_UNIX 104-byte sun_path limit is never exceeded.
        self._sock_dir = tempfile.mkdtemp(prefix="v17p-ch-", dir="/tmp")
        self._socket_path = os.path.join(self._sock_dir, "cordis.sock")

        self._proc = subprocess.Popen(
            [self._node_exec, str(CORDIS_HOST_BRIDGE_SCRIPT)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        assert self._proc.stdin is not None and self._proc.stdout is not None

        cfg_line = json.dumps(
            {
                "socketPath": self._socket_path,
                "sessionToken": self._session_token,
                "pluginRoots": self._plugin_roots,
                "allowedReadPaths": self._allowed_read_paths,
                "allowedWritePaths": self._allowed_write_paths,
                "grants": self._grants,
                "requireOsIsolation": self._require_os_isolation,
            },
            separators=(",", ":"),
        ).encode("utf-8") + b"\n"
        self._proc.stdin.write(cfg_line)
        self._proc.stdin.flush()

        # Read readiness line with bounded timeout
        ready_line = self._read_proc_stdout_line(timeout_s=startup_timeout_s)
        if not ready_line:
            stderr_text = ""
            if self._proc.stderr is not None:
                try:
                    stderr_text = self._proc.stderr.read().decode("utf-8", errors="replace")[:512]
                except Exception:
                    pass
            self.close()
            raise PluginContractError(
                "E_TRANSPORT_FAILURE",
                f"Isolated W04 Cordis bridge exited before ready: {stderr_text}",
            )
        ready_obj = json.loads(ready_line.decode("utf-8"))
        if not ready_obj.get("ready"):
            err_code = ready_obj.get("error_code", "E_TRANSPORT_FAILURE")
            err_msg = ready_obj.get("message", "Cordis bridge startup failed")
            self.close()
            raise PluginContractError(err_code, err_msg)

        self.isolation_info = dict(ready_obj.get("isolation") or {})
        self.worker_pid = ready_obj.get("pid")

        # Connect over 0600 AF_UNIX socket and perform authenticated v17p-ipc/1 HMAC handshake
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(startup_timeout_s)
        sock.connect(self._socket_path)
        self._sock = sock
        self._sock_reader = sock.makefile("rb")

        nonce = secrets.token_hex(16)
        ts_ms = int(time.time() * 1000)
        mac = compute_handshake_mac(
            self._session_token,
            protocol_version=IPC_PROTOCOL_VERSION,
            peer_id=self._peer_id,
            nonce=nonce,
            timestamp_ms=ts_ms,
        )
        hs = self.request(
            "ipc/handshake",
            {
                "peer_id": self._peer_id,
                "nonce": nonce,
                "timestamp_ms": ts_ms,
                "mac": mac,
            },
            deadline_ms=5000,
        )
        if not hs.get("authenticated"):
            self.close()
            raise PluginContractError("E_AUTH_REQUIRED", "Cordis IPC handshake did not authenticate")
        return {
            "pid": self.worker_pid,
            "isolation": self.isolation_info,
            "socket_path": self._socket_path,
            "handshake": hs,
        }

    def _read_proc_stdout_line(self, *, timeout_s: float) -> bytes:
        assert self._proc is not None and self._proc.stdout is not None
        import selectors

        deadline = time.monotonic() + timeout_s
        buf = bytearray()
        fd = self._proc.stdout.fileno()
        with selectors.DefaultSelector() as sel:
            sel.register(fd, selectors.EVENT_READ)
            while time.monotonic() < deadline:
                remaining = max(0.05, deadline - time.monotonic())
                events = sel.select(timeout=min(remaining, 0.2))
                if not events:
                    if self._proc.poll() is not None:
                        break
                    continue
                chunk = os.read(fd, 4096)
                if not chunk:
                    break
                buf.extend(chunk)
                nl = buf.find(b"\n")
                if nl != -1:
                    return bytes(buf[:nl])
        return bytes(buf).strip()

    def request(self, method: str, params: Mapping[str, Any] | None = None, *, deadline_ms: int = 15_000) -> dict[str, Any]:
        if self._sock is None or self._sock_reader is None:
            raise PluginContractError("E_TRANSPORT_FAILURE", "Cordis IPC client is not connected")
        self._req_counter += 1
        req_id = f"ch-{self._req_counter}-{secrets.token_hex(4)}"
        req = IpcRequest(
            jsonrpc="2.0",
            protocol_version=IPC_PROTOCOL_VERSION,
            id=req_id,
            method=method,
            deadline_ms=deadline_ms,
            params=dict(params) if params is not None else {},
        )
        frame = encode_ipc_frame(req)
        self._sock.settimeout((deadline_ms / 1000.0) + 2.0)
        self._sock.sendall(frame)

        raw_line = self._sock_reader.readline()
        if not raw_line:
            raise PluginContractError("E_TRANSPORT_FAILURE", "Cordis IPC socket closed before response")
        resp = decode_ipc_frame(raw_line)
        if not isinstance(resp, IpcResponse):
            raise PluginContractError("E_BAD_MANIFEST", "Expected IPC response frame")
        if resp.error is not None:
            err_data = resp.error.get("data") or {}
            code = str(err_data.get("error_code") or "E_TRANSPORT_FAILURE")
            raise PluginContractError(code, str(resp.error.get("message") or "Cordis IPC error"))
        return dict(resp.result) if isinstance(resp.result, Mapping) else {"result": resp.result}

    def close(self) -> None:
        if self._sock_reader is not None:
            try:
                self._sock_reader.close()
            except Exception:
                pass
            self._sock_reader = None
        if self._sock is not None:
            try:
                self._sock.close()
            except Exception:
                pass
            self._sock = None
        if self._proc is not None:
            proc = self._proc
            self._proc = None
            try:
                if proc.stdin and not proc.stdin.closed:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                try:
                    proc.terminate()
                    proc.wait(timeout=2.0)
                except Exception:
                    try:
                        proc.kill()
                        proc.wait(timeout=1.0)
                    except Exception:
                        pass
            for stream in (proc.stdout, proc.stderr):
                if stream is not None and not stream.closed:
                    try:
                        stream.close()
                    except Exception:
                        pass
        if self._sock_dir is not None:
            shutil.rmtree(self._sock_dir, ignore_errors=True)
            self._sock_dir = None
            self._socket_path = None


def build_scoped_evidence_pack(
    *,
    task_id: str,
    blueprint_payload: Mapping[str, Any],
) -> EvidencePack:
    """Build a strictly validated `capability/v1` `EvidencePack` from Host A Blueprint output.

    Contains ONLY scoped repository/gap/requirement evidence — zero ambient secrets,
    zero host filesystem credentials, and zero unreferenced host files.
    """
    now = utc_now_iso()
    spec = blueprint_payload.get("blueprint_spec") or {}
    gaps = blueprint_payload.get("target_gap_spec") or {}
    reqs = blueprint_payload.get("acceptance_requirements") or []
    src_commit = str((spec.get("source_repo") or {}).get("commit") or "")
    tgt_commit = str((spec.get("target_repo") or {}).get("commit") or "")

    items: list[EvidenceItem] = []

    for idx, mf in enumerate(gaps.get("missing_files_in_target") or [], start=1):
        mat = MaterialRef(
            source_ref={
                "kind": "git_commit_file",
                "file_path": mf["path"],
                "source_commit": src_commit,
                "target_commit": tgt_commit,
            },
            revision=src_commit or None,
            sha256=str(mf["source_sha256"]),
            mime="text/plain",
            original_name=Path(mf["path"]).name,
            blob_ref=f"git://{src_commit[:12]}/{mf['path']}",
            fetched_at=now,
            locators=(),
            kind="original",
        )
        items.append(
            EvidenceItem(
                evidence_id=f"ev-gap-file-{idx}",
                material_ref=mat,
                locator=None,
                excerpt=f"Missing file {mf['path']} with symbols: {', '.join(mf.get('source_symbols') or [])}",
                evidence_kind="derived",
                language="en",
                scope="blueprint.gap",
                published_at=None,
                effective_at=None,
                retrieved_at=now,
                derivation_refs=(f"blueprint_job:{blueprint_payload.get('job_id')}",),
            )
        )

    for idx, mod in enumerate(gaps.get("modified_files") or [], start=1):
        mat = MaterialRef(
            source_ref={
                "kind": "git_commit_file",
                "file_path": mod["path"],
                "source_commit": src_commit,
                "target_commit": tgt_commit,
            },
            revision=src_commit or None,
            sha256=str(mod["source_sha256"]),
            mime="text/plain",
            original_name=Path(mod["path"]).name,
            blob_ref=f"git://{src_commit[:12]}/{mod['path']}",
            fetched_at=now,
            locators=(),
            kind="original",
        )
        items.append(
            EvidenceItem(
                evidence_id=f"ev-gap-mod-{idx}",
                material_ref=mat,
                locator=None,
                excerpt=(
                    f"Modified file {mod['path']} missing symbols: "
                    f"{', '.join(mod.get('missing_in_target_symbols') or []) or 'none'}"
                ),
                evidence_kind="derived",
                language="en",
                scope="blueprint.gap",
                published_at=None,
                effective_at=None,
                retrieved_at=now,
                derivation_refs=(f"blueprint_job:{blueprint_payload.get('job_id')}",),
            )
        )

    for idx, req in enumerate(reqs, start=1):
        req_bytes = json.dumps(req, sort_keys=True, separators=(",", ":")).encode("utf-8")
        src_ev = req.get("source_evidence") or {}
        mat = MaterialRef(
            source_ref={
                "kind": "blueprint_acceptance_requirement",
                "req_id": req["req_id"],
                "file_path": src_ev.get("file_path") or "blueprint_spec",
                "source_commit": src_commit,
                "target_commit": tgt_commit,
            },
            revision=src_commit or None,
            sha256=sha256_bytes(req_bytes),
            mime="application/json",
            original_name=f"{req['req_id']}.json",
            blob_ref=f"blueprint://{blueprint_payload.get('job_id')}/{req['req_id']}",
            fetched_at=now,
            locators=(),
            kind="original",
        )
        items.append(
            EvidenceItem(
                evidence_id=f"ev-req-{idx}",
                material_ref=mat,
                locator=None,
                excerpt=str(req.get("title") or req["req_id"]),
                evidence_kind="summary",
                language="en",
                scope="blueprint.acceptance_requirement",
                published_at=None,
                effective_at=None,
                retrieved_at=now,
                derivation_refs=(f"blueprint_job:{blueprint_payload.get('job_id')}",),
            )
        )

    pack = EvidencePack(
        task_ref=f"task:{task_id}",
        items=tuple(items),
        conflicts=(),
        missing_items=(),
        coverage={"status": "complete", "scope": "blueprint_repo_diff_to_cordis_verifier"},
        as_of=now,
    )
    return pack


@dataclass
class HostBGrantBundle:
    """Authorized Host B (Cordis) installation and grant bundle registered with W07."""

    installation_id: str
    plugin_id: str
    version: str
    generation: int
    grant: CapabilityGrant
    grant_ref: str
    host_identity: HostIdentityRef


def register_host_b_cordis_grant(
    *,
    authority: HostAuthorityAdapter,
    host_ref: str,
    installation_id: str = "inst-cordis-verifier-1",
    plugin_id: str = CORDIS_VERIFIER_PLUGIN_ID,
    version: str = CORDIS_VERIFIER_VERSION,
    raw_server_id: str = CORDIS_SERVER_ID,
    raw_tool_name: str = CORDIS_TOOL_NAME,
) -> HostBGrantBundle:
    """Register, enable, and issue a scoped W07 grant for Host B (isolated Cordis plugin)."""
    existing = authority.get_installation(installation_id)
    if existing is None:
        authority.register_installation(
            installation_id=installation_id,
            plugin_id=plugin_id,
            version=version,
            generation=1,
            enabled=False,
        )
        inst = authority.enable_plugin(host_ref, installation_id=installation_id, grant_approved=True)
    elif not existing.enabled:
        inst = authority.enable_plugin(host_ref, installation_id=installation_id, grant_approved=True)
    else:
        inst = existing

    grant, grant_ref = authority.issue_grant(
        host_ref,
        installation_id=inst.installation_id,
        raw_provider_id=CORDIS_PROVIDER_ID,
        raw_server_id=raw_server_id,
        raw_tool_name=raw_tool_name,
        scopes=("tool.invoke", "fs.read"),
        grant_approved=True,
    )
    return HostBGrantBundle(
        installation_id=inst.installation_id,
        plugin_id=inst.plugin_id,
        version=inst.version,
        generation=inst.generation,
        grant=grant,
        grant_ref=grant_ref,
        host_identity=grant.host_identity,
    )


class CrossHostTaskRunner:
    """Coordinates one ordinary Mimi user task across Host A (MCP stdio) and Host B (W04 Cordis sandbox)."""

    def __init__(
        self,
        *,
        state_root: str | Path,
        authority: HostAuthorityAdapter,
        host_ref: str,
        allowed_repo_roots: Sequence[str | Path],
        node_exec: str | None = None,
        python_executable: str | None = None,
        session_id: str = "sess-cross-host",
        run_id: str = "run-cross-host",
    ) -> None:
        self.state_root = Path(os.path.realpath(str(state_root)))
        self.store = DomainStateStore(self.state_root, CROSS_HOST_PLUGIN_ID)
        self.authority = authority
        self.host_ref = host_ref
        self.allowed_repo_roots = tuple(Path(os.path.realpath(str(p))) for p in allowed_repo_roots)
        self.node_exec = node_exec
        self.python_executable = python_executable
        self.session_id = session_id
        self.run_id = run_id

    def _task_segments(self, task_id: str) -> tuple[str, str]:
        safe_id = validate_safe_key(task_id, "$.task_id")
        return ("tasks", f"{safe_id}.json")

    def _handoff_segments(self, task_id: str) -> tuple[str, str, str]:
        safe_id = validate_safe_key(task_id, "$.task_id")
        return ("handoff", safe_id, "evidence_pack.json")

    def load_task(self, task_id: str) -> dict[str, Any] | None:
        return self.store.read_json(*self._task_segments(task_id))

    def _save_task(self, task: dict[str, Any]) -> tuple[Path, str]:
        task["updated_at"] = utc_now_iso()
        return self.store.write_json(task, *self._task_segments(task["task_id"]))

    def _append_ui_event(
        self,
        task: dict[str, Any],
        *,
        event_type: str,
        plugin_id: str,
        version: str,
        tool_name: str,
        generation: int,
        status: str,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        seq = len(task["ui_events"]) + 1
        evt = PluginUiEvent(
            contract=MIMI_UI_CONTRACT,
            type=event_type,
            session_id=self.session_id,
            run_id=self.run_id,
            activity_id=f"act-{task['task_id']}-{seq}",
            plugin_id=plugin_id,
            version=version,
            tool_name=tool_name,
            generation=generation,
            status=status,
            payload=dict(payload),
            seq=seq,
        )
        frame = evt.to_mimi_ui_frame()
        task["ui_events"].append(frame)
        return frame

    def run_task(
        self,
        *,
        task_id: str,
        source_repo: str | Path,
        source_ref: str,
        target_repo: str | Path,
        target_ref: str,
        host_b_grant: HostBGrantBundle,
        interrupt_after_host_a: bool = False,
        probe_forbidden_path: str | None = None,
    ) -> dict[str, Any]:
        """Execute or resume one ordinary cross-host user task (Host A -> scoped EvidencePack -> Host B)."""
        safe_id = validate_safe_key(task_id, "$.task_id")
        task = self.load_task(safe_id)
        if task is None:
            now = utc_now_iso()
            task = {
                "schema_version": "v17p-cross-host-task/1",
                "task_id": safe_id,
                "status": "running",
                "checkpoint_state": "initialized",
                "created_at": now,
                "updated_at": now,
                "inputs": {
                    "source_repo": str(Path(os.path.realpath(str(source_repo)))),
                    "source_ref": str(source_ref),
                    "target_repo": str(Path(os.path.realpath(str(target_repo)))),
                    "target_ref": str(target_ref),
                },
                "host_a": {
                    "host_kind": "mcp_stdio",
                    "provider_id": BLUEPRINT_PROVIDER_ID,
                    "server_id": BLUEPRINT_SERVER_ID,
                    "plugin_id": BLUEPRINT_PLUGIN_ID,
                    "committed": False,
                    "effect_count": 0,
                    "status": "pending",
                    "job_id": f"bp-{safe_id}",
                    "result_summary": None,
                },
                "handoff": {
                    "artifact_path": None,
                    "artifact_sha256": None,
                    "handoff_dir": None,
                    "evidence_item_count": 0,
                },
                "host_b": {
                    "host_kind": "dsh_cordis_sandbox",
                    "provider_id": CORDIS_PROVIDER_ID,
                    "server_id": CORDIS_SERVER_ID,
                    "plugin_id": host_b_grant.plugin_id,
                    "committed": False,
                    "effect_count": 0,
                    "status": "pending",
                    "isolation": None,
                    "result": None,
                    "error": None,
                },
                "ui_events": [],
            }
            self._save_task(task)

        # ------------------------------------------------------------------
        # Stage A: Real MCP Stdio Host (W05 CanonicalMcpManager + W07 Authority)
        # Skipped completely on resume if already committed!
        # ------------------------------------------------------------------
        if not task["host_a"]["committed"]:
            manager = CanonicalMcpManager()
            try:
                bp_session = mount_blueprint_mcp_session(
                    manager=manager,
                    authority=self.authority,
                    host_ref=self.host_ref,
                    state_root=self.state_root,
                    allowed_roots=self.allowed_repo_roots,
                    installation_id=f"inst-bp-{safe_id}",
                    scope_key=f"scope-ch-{safe_id}",
                    connection_key=f"conn-bp-{safe_id}",
                    python_executable=self.python_executable,
                    session_id=self.session_id,
                    run_id=self.run_id,
                )
                bp_payload, _bp_inv_res, _bp_evt = bp_session.call_tool(
                    "blueprint_resume_job",
                    {
                        "job_id": task["host_a"]["job_id"],
                        "source_repo": task["inputs"]["source_repo"],
                        "source_ref": task["inputs"]["source_ref"],
                        "target_repo": task["inputs"]["target_repo"],
                        "target_ref": task["inputs"]["target_ref"],
                    },
                )
            finally:
                manager.dispose()

            # Produce typed scoped capability/v1 EvidencePack JSON artifact
            pack = build_scoped_evidence_pack(task_id=safe_id, blueprint_payload=bp_payload)
            artifact_path, artifact_digest = self.store.write_json(
                pack.to_dict(),
                *self._handoff_segments(safe_id),
            )
            artifact_sha256 = artifact_digest.removeprefix("sha256:")

            task["host_a"]["committed"] = True
            task["host_a"]["effect_count"] = int(task["host_a"]["effect_count"]) + 1
            task["host_a"]["status"] = "ok"
            task["host_a"]["result_summary"] = {
                "source_commit": (bp_payload.get("blueprint_spec") or {}).get("source_repo", {}).get("commit"),
                "target_commit": (bp_payload.get("blueprint_spec") or {}).get("target_repo", {}).get("commit"),
                "gap_summary": (bp_payload.get("blueprint_spec") or {}).get("gap_summary"),
                "acceptance_requirement_count": len(bp_payload.get("acceptance_requirements") or []),
            }
            task["handoff"] = {
                "artifact_path": str(artifact_path),
                "artifact_sha256": artifact_sha256,
                "handoff_dir": str(artifact_path.parent),
                "evidence_item_count": len(pack.items),
            }
            task["checkpoint_state"] = "host_a_committed"
            task["status"] = "running"
            self._append_ui_event(
                task,
                event_type="tool.status",
                plugin_id=BLUEPRINT_PLUGIN_ID,
                version=BLUEPRINT_VERSION,
                tool_name="blueprint_resume_job",
                generation=1,
                status="ok",
                payload={
                    "host": "host_a_mcp",
                    "checkpoint_state": "host_a_committed",
                    "host_a_effect_count": task["host_a"]["effect_count"],
                    "artifact_sha256": artifact_sha256,
                },
            )
            self._save_task(task)

        if interrupt_after_host_a:
            task["status"] = "running"
            task["checkpoint_state"] = "interrupted_before_host_b"
            self._save_task(task)
            return self.get_unified_status(safe_id)

        # ------------------------------------------------------------------
        # Verify scoped handoff artifact integrity before Host B runs
        # ------------------------------------------------------------------
        handoff_path = Path(str(task["handoff"]["artifact_path"]))
        expected_sha256 = str(task["handoff"]["artifact_sha256"])
        if not handoff_path.is_file():
            raise PluginContractError("E_NOT_INSTALLED", "Scoped EvidencePack handoff artifact is missing")
        actual_sha256 = sha256_bytes(handoff_path.read_bytes())
        if actual_sha256 != expected_sha256:
            raise PluginContractError("E_BAD_MANIFEST", "Scoped EvidencePack handoff digest mismatch")

        # ------------------------------------------------------------------
        # Stage B: Pre-transport W07 Authority & Revocation Gate BEFORE Host B!
        # ------------------------------------------------------------------
        host_b_binding = PluginCapabilityBinding(
            host_identity=host_b_grant.host_identity,
            installation_id=host_b_grant.installation_id,
            plugin_id=host_b_grant.plugin_id,
            version=host_b_grant.version,
            generation=host_b_grant.generation,
            raw_provider_id=CORDIS_PROVIDER_ID,
            raw_server_id=CORDIS_SERVER_ID,
            raw_tool_name=CORDIS_TOOL_NAME,
            display_alias="cordis.verify_evidence_pack",
        )
        invoke_args: dict[str, Any] = {
            "artifact_path": str(handoff_path),
            "expected_sha256": expected_sha256,
        }
        if probe_forbidden_path is not None:
            invoke_args["probe_forbidden_path"] = probe_forbidden_path

        try:
            authorized_b = self.authority.authorize_capability_call(
                self.host_ref,
                host_b_binding,
                grant_ref=host_b_grant.grant_ref,
                model_args=invoke_args,
                required_scope="tool.invoke",
            )
        except PluginContractError as exc:
            err_env = validate_error_envelope(exc.to_dict())
            task["host_b"]["status"] = "needs_authorization"
            task["host_b"]["error"] = err_env
            task["status"] = "needs_authorization"
            task["checkpoint_state"] = "host_b_blocked_by_authority"
            self._append_ui_event(
                task,
                event_type="auth.required",
                plugin_id=host_b_grant.plugin_id,
                version=host_b_grant.version,
                tool_name=CORDIS_TOOL_NAME,
                generation=host_b_grant.generation,
                status="needs_authorization",
                payload={
                    "host": "host_b_cordis",
                    "error_code": exc.code,
                    "message": exc.message,
                    "host_b_effect_count": task["host_b"]["effect_count"],
                },
            )
            self._save_task(task)
            raise

        # ------------------------------------------------------------------
        # Execute Real Isolated W04 DSH Cordis Host (sandbox-exec)
        # Allowed read paths: ONLY the plugin file's directory + the scoped handoff dir!
        # ------------------------------------------------------------------
        if not task["host_b"]["committed"]:
            cordis_client = CordisHostClient(
                plugin_roots=[CORDIS_VERIFIER_PLUGIN_PATH.parent],
                allowed_read_paths=[handoff_path.parent],
                allowed_write_paths=[],
                grants={"subprocess": False, "allowedCwds": [], "network": False},
                require_os_isolation=True,
                node_exec=self.node_exec,
            )
            try:
                started = cordis_client.start()
                loaded = cordis_client.request(
                    "plugin/load",
                    {
                        "plugin_id": host_b_grant.plugin_id,
                        "version": host_b_grant.version,
                        "installation_id": host_b_grant.installation_id,
                        "generation": host_b_grant.generation,
                        "entry_path": str(CORDIS_VERIFIER_PLUGIN_PATH),
                        "config": {},
                    },
                    deadline_ms=15_000,
                )
                if loaded.get("runtime_state") != "ready":
                    raise PluginContractError("E_HEALTH_FAILED", "Isolated Cordis verifier plugin did not reach ready")

                health = cordis_client.request(
                    "plugin/health",
                    {"plugin_id": host_b_grant.plugin_id},
                    deadline_ms=5_000,
                )
                if not health.get("healthy"):
                    raise PluginContractError("E_HEALTH_FAILED", "Isolated Cordis verifier plugin health probe failed")

                cordis_res = cordis_client.request(
                    "capability/invoke",
                    {
                        "installation_id": host_b_grant.installation_id,
                        "generation": host_b_grant.generation,
                        "raw_provider_id": CORDIS_PROVIDER_ID,
                        "raw_server_id": CORDIS_SERVER_ID,
                        "raw_tool_name": CORDIS_TOOL_NAME,
                        "arguments": authorized_b.clean_args,
                    },
                    deadline_ms=20_000,
                )
            finally:
                cordis_client.close()

            # Validate canonical PluginInvocationResult returned by W04 worker
            validated_b = PluginInvocationResult.from_dict(cordis_res)
            verdict = (validated_b.to_dict().get("data") or {}).get("result") or {}

            task["host_b"]["committed"] = True
            task["host_b"]["effect_count"] = int(task["host_b"]["effect_count"]) + 1
            task["host_b"]["status"] = "ok"
            task["host_b"]["isolation"] = started.get("isolation")
            task["host_b"]["result"] = verdict
            task["host_b"]["error"] = None
            task["checkpoint_state"] = "completed"
            task["status"] = "ok"
            self._append_ui_event(
                task,
                event_type="tool.status",
                plugin_id=host_b_grant.plugin_id,
                version=host_b_grant.version,
                tool_name=CORDIS_TOOL_NAME,
                generation=host_b_grant.generation,
                status="ok",
                payload={
                    "host": "host_b_cordis",
                    "isolation_mode": (started.get("isolation") or {}).get("mode"),
                    "verified": verdict.get("verified"),
                    "verdict_digest": verdict.get("verdict_digest"),
                    "host_b_effect_count": task["host_b"]["effect_count"],
                },
            )
            self._save_task(task)

        return self.get_unified_status(safe_id)

    def get_unified_status(self, task_id: str) -> dict[str, Any]:
        """Read truthful persisted cross-host status formatted for BOTH UI (`capability/v1` + `mimi-ui/1`) and CLI."""
        task = self.load_task(task_id)
        if task is None:
            raise PluginContractError("E_NOT_INSTALLED", f"Cross-host task {task_id!r} not found")

        overall_status = str(task["status"])
        transport_ok = overall_status in ("ok", "running")
        host_b_err = task["host_b"].get("error")

        gaps: tuple[str, ...] = ()
        if overall_status == "needs_authorization" and host_b_err:
            gaps = (f"{host_b_err['code']}: {host_b_err['message']}",)
        elif overall_status == "running":
            gaps = (f"pending_stage:{task['checkpoint_state']}",)

        evidence_refs: list[str] = []
        if task["handoff"].get("artifact_path"):
            evidence_refs.append(str(task["handoff"]["artifact_path"]))
        if isinstance(task["host_b"].get("result"), Mapping) and task["host_b"]["result"].get("verdict_digest"):
            evidence_refs.append(str(task["host_b"]["result"]["verdict_digest"]))

        inv_result = PluginInvocationResult(
            schema_version=CONTRACT_VERSION,
            capability_protocol="capability/v1",
            plugin_id=CROSS_HOST_PLUGIN_ID,
            version=CROSS_HOST_VERSION,
            installation_id=f"inst-ch-{task['task_id']}",
            generation=1,
            raw_provider_id="mimi-cross-host",
            raw_server_id="cross-host-runner",
            raw_tool_name="run_cross_host_task",
            status=overall_status,
            transport_ok=transport_ok,
            data={
                "task_id": task["task_id"],
                "checkpoint_state": task["checkpoint_state"],
                "host_a": task["host_a"],
                "handoff": task["handoff"],
                "host_b": task["host_b"],
            },
            evidence_refs=tuple(evidence_refs),
            gaps=gaps,
            usage_refs=(),
            job_ref=task["task_id"],
            error=host_b_err if not transport_ok and host_b_err else None,
        )
        # Validate exact capability/v1 projection
        cap_result = inv_result.to_capability_result()

        # Re-validate every mimi-ui/1 event frame
        ui_events = list(task["ui_events"])
        for frame in ui_events:
            if frame.get("contract") != MIMI_UI_CONTRACT:
                raise PluginContractError("E_UNSUPPORTED", "Invalid mimi-ui/1 frame contract")

        isolation_mode = ((task["host_b"].get("isolation") or {}).get("mode")) or "not_started"
        cli_lines = [
            f"task={task['task_id']} status={overall_status} checkpoint={task['checkpoint_state']}",
            (
                f"host_a={task['host_a']['host_kind']}({task['host_a']['provider_id']}/{task['host_a']['server_id']}) "
                f"status={task['host_a']['status']} effects={task['host_a']['effect_count']}"
            ),
            (
                f"host_b={task['host_b']['host_kind']}({task['host_b']['provider_id']}/{task['host_b']['server_id']}) "
                f"status={task['host_b']['status']} effects={task['host_b']['effect_count']} isolation={isolation_mode}"
            ),
        ]
        if task["handoff"].get("artifact_sha256"):
            cli_lines.append(
                f"handoff_sha256={task['handoff']['artifact_sha256']} items={task['handoff']['evidence_item_count']}"
            )
        if host_b_err:
            cli_lines.append(f"error={host_b_err['code']}: {host_b_err['message']}")

        return {
            "task_id": task["task_id"],
            "status": overall_status,
            "checkpoint_state": task["checkpoint_state"],
            "host_a_effect_count": task["host_a"]["effect_count"],
            "host_b_effect_count": task["host_b"]["effect_count"],
            "capability_result": cap_result.to_dict(),
            "plugin_invocation_result": inv_result.to_dict(),
            "ui_events": ui_events,
            "cli_view": {
                "task_id": task["task_id"],
                "status": overall_status,
                "checkpoint_state": task["checkpoint_state"],
                "host_a_status": task["host_a"]["status"],
                "host_a_effect_count": task["host_a"]["effect_count"],
                "host_b_status": task["host_b"]["status"],
                "host_b_effect_count": task["host_b"]["effect_count"],
                "host_b_isolation_mode": isolation_mode,
                "handoff_sha256": task["handoff"].get("artifact_sha256"),
                "error_code": host_b_err["code"] if host_b_err else None,
                "formatted_lines": cli_lines,
            },
        }
