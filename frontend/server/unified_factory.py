"""Zero-Hermes frontend server factory wired directly to Unified Harness (`MimiHarnessServer`)."""
from __future__ import annotations

from datetime import datetime, timezone
from http.cookies import SimpleCookie
import json
import os
from pathlib import Path
import secrets
import sys
import threading
import time
from typing import Any, Callable, Mapping, Optional

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIR = Path(__file__).resolve().parents[1]
for p in (BACKEND_DIR, REPO_ROOT, FRONTEND_DIR):
    if p.is_dir() and str(p) not in sys.path:
        sys.path.insert(0, str(p))

from runtime.mimi_harness.computer.cua_desktop import (  # noqa: E402
    CuaBrowserRuntimeBridge,
    CuaDesktopAdapter,
    HttpCuaDriverRpc,
    VncTakeoverSession,
)
from runtime.mimi_harness.computer.profile_importer import ProfileImporter  # noqa: E402
from runtime.mimi_harness.computer.tools import mount_computer_tools  # noqa: E402
from runtime.mimi_harness.computer.web_runtime import WebRuntime  # noqa: E402
from runtime.mimi_harness.context_tracker import ContextTracker  # noqa: E402
from runtime.mimi_harness.effects import ToolExecutor, ToolRegistry  # noqa: E402
from runtime.mimi_harness.loop import UnifiedAgentLoop  # noqa: E402
from runtime.mimi_harness.metering import UniversalUsageLedger  # noqa: E402
from runtime.mimi_harness.privacy.detectors import AstrlinkOnnxDetector, ExplicitAssetAndRegexDetector  # noqa: E402
from runtime.mimi_harness.privacy.gateway import PrivacyGateway  # noqa: E402
from runtime.mimi_harness.providers import (  # noqa: E402
    PiAiSdkTransport,
    ProviderRoute,
    UnifiedProviderClient,
    load_codex_oauth_route,
    load_role_route_from_providers_store,
)
from runtime.mimi_harness.search.index import IsolatedSearchIndexes  # noqa: E402
from runtime.mimi_harness.search.runtime import SearchRuntime, mount_search_tools  # noqa: E402
from runtime.mimi_harness.server import MimiHarnessServer  # noqa: E402

from server.app import App  # noqa: E402
from server.features.providers_env.catalog import CodexAuthInspector  # noqa: E402
from server.features.providers_env.providers_store import ProvidersStore  # noqa: E402
from server.features.target_role.hermes import HermesClient  # noqa: E402


def _inspect_pi_sdk_status() -> dict[str, Any]:
    google_configured = bool(
        os.environ.get("MIMI_GOOGLE_CLIENT_ID", "").strip()
        and os.environ.get("MIMI_GOOGLE_CLIENT_SECRET", "").strip()
    )
    google_status = "configured" if google_configured else "reserved_awaiting_oauth_approval"
    try:
        info = dict(PiAiSdkTransport().inspect())
        info.setdefault("available", True)
    except Exception as exc:
        info = {"available": False, "reason": str(exc)}
    info["google_ai_ultra_configured"] = google_configured
    info["google_ai_ultra_status"] = google_status
    return info


def build_unified_application(
    root: str | Path,
    state_root: str | Path,
    *,
    harness_server: Optional[MimiHarnessServer] = None,
    harness_origin: Optional[str] = None,
    bearer_token: Optional[str] = None,
    providers_store: Optional[ProvidersStore] = None,
    vnc_session: Optional[VncTakeoverSession] = None,
    cua_desktop: Optional[CuaDesktopAdapter] = None,
    profile_importer: Optional[ProfileImporter] = None,
    privacy_gateway: Optional[PrivacyGateway] = None,
    explicit_detector: Optional[ExplicitAssetAndRegexDetector] = None,
    provider_transport: Optional[Callable[[ProviderRoute, Mapping[str, Any]], Any]] = None,
    default_route: Optional[ProviderRoute] = None,
    principal: str = "owner",
    profile: str = "default",
    auth_cookie_token: Optional[str] = None,
    auth_provider: Optional[Callable[[Any], Optional[dict[str, Any]]]] = None,
    include_enterprise: bool = False,
    codex_auth_path: Optional[str | Path] = None,
    config_path: Optional[str | Path] = None,
    remote_config: Optional[Any] = None,
    usage_ledger: Optional[UniversalUsageLedger] = None,
    extra_services: Optional[Mapping[str, Any]] = None,
) -> tuple[App, Callable[[], None]]:
    """Build a standalone Mimi `App` wired to Unified Harness with zero Hermes dependency."""
    state_dir = Path(state_root).expanduser().resolve()
    state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    frontend_root = Path(root).expanduser().resolve()

    loaded_cfg: dict[str, Any] = {}
    if config_path is not None:
        cfg_file = Path(config_path).expanduser()
        if cfg_file.is_file():
            try:
                parsed_cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
                if isinstance(parsed_cfg, dict):
                    loaded_cfg = parsed_cfg
            except Exception:
                loaded_cfg = {}

    resolved_codex: Optional[Path] = None
    if providers_store is None:
        if codex_auth_path is not None:
            resolved_codex = Path(codex_auth_path)
        else:
            codex_path_env = os.environ.get("MIMI_CODEX_AUTH_PATH", "").strip()
            resolved_codex = Path(codex_path_env) if codex_path_env else None
        inspector = CodexAuthInspector(auth_path=resolved_codex)
        providers_store = ProvidersStore(state_dir, codex_inspector=inspector)
    else:
        resolved_codex = getattr(getattr(providers_store, "codex", None), "auth_path", None)

    if explicit_detector is None:
        explicit_detector = ExplicitAssetAndRegexDetector()

    if privacy_gateway is None:
        detectors: list[Any] = [explicit_detector]
        astrlink_dir = os.environ.get("MIMI_ASTRLINK_MODEL_DIR", "").strip() or str(state_dir / "models" / "astrlink-guard")
        astrlink = AstrlinkOnnxDetector(model_dir=astrlink_dir, required=False)
        if astrlink.is_available():
            detectors.append(astrlink)
        privacy_gateway = PrivacyGateway(detectors=detectors)

    owned_harness: Optional[MimiHarnessServer] = None
    token = bearer_token or (harness_server.bearer_token if harness_server is not None else secrets.token_hex(24))

    def _hydrate_route(
        provider_id: str,
        model_id: str,
        protocol: str,
        base_url: str,
        effort: str,
        api_key: Optional[str] = None,
    ) -> ProviderRoute:
        if provider_id == "openai-codex":
            codex_route = load_codex_oauth_route(
                model_id=model_id or "gpt-6.2-sol",
                reasoning_effort=effort,
                auth_path=resolved_codex,
                base_url=base_url or "https://chatgpt.com/backend-api/codex/responses",
            )
            if codex_route is not None:
                return codex_route
        store_route = load_role_route_from_providers_store(
            state_dir,
            "coordinator",
            override_provider=provider_id,
            override_model=model_id,
            override_effort=effort,
        )
        if store_route is not None:
            return store_route
        return ProviderRoute(
            provider_id=provider_id,
            protocol=protocol,
            base_url=base_url,
            model_id=model_id,
            api_key=api_key,
            reasoning_effort=effort,
        )

    def _route_resolver(body: Mapping[str, Any]) -> ProviderRoute:
        if default_route is not None:
            resolved_base = default_route
        else:
            try:
                raw = providers_store.resolve_route("coordinator", allow_fallback=True)
                resolved_base = _hydrate_route(
                    str(raw.get("provider_id") or "openai-codex"),
                    str(raw.get("model_id") or "gpt-6.2-sol"),
                    str(raw.get("protocol") or "codex_responses"),
                    str(raw.get("base_url") or "https://chatgpt.com/backend-api/codex/responses"),
                    str(raw.get("reasoning_effort") or "medium"),
                )
            except Exception:
                cfg_prov = str(loaded_cfg.get("provider") or "openai-codex").strip() or "openai-codex"
                cfg_model = str(loaded_cfg.get("model") or "gpt-6.2-sol").strip() or "gpt-6.2-sol"
                cfg_key: Optional[str] = None
                key_path_str = str(loaded_cfg.get("provider_key_file") or "").strip()
                if key_path_str:
                    kp = Path(key_path_str).expanduser()
                    if kp.is_file():
                        cfg_key = kp.read_text(encoding="utf-8").strip() or None
                proto_map = {
                    "openai-codex": ("codex_responses", "https://chatgpt.com/backend-api/codex/responses"),
                    "openai": ("openai_responses", "https://api.openai.com/v1"),
                    "anthropic": ("anthropic_messages", "https://api.anthropic.com/v1"),
                    "google": ("gemini_generate", "https://generativelanguage.googleapis.com/v1beta"),
                    "deepseek": ("openai_chat", "https://api.deepseek.com/v1"),
                }
                fallback_proto, fallback_url = proto_map.get(
                    cfg_prov,
                    ("codex_responses", "https://chatgpt.com/backend-api/codex/responses"),
                )
                resolved_base = _hydrate_route(
                    cfg_prov,
                    cfg_model,
                    fallback_proto,
                    fallback_url,
                    "medium",
                    api_key=cfg_key,
                )
        opts = body.get("model_options") if isinstance(body, Mapping) else {}
        effort = resolved_base.reasoning_effort
        if isinstance(opts, Mapping):
            reasoning = opts.get("reasoning")
            if isinstance(reasoning, Mapping) and reasoning.get("effort"):
                effort = str(reasoning["effort"])
            elif opts.get("reasoning_effort"):
                effort = str(opts["reasoning_effort"])
        model_override = body.get("model") if isinstance(body, Mapping) else None
        provider_override = body.get("provider") if isinstance(body, Mapping) else None
        return ProviderRoute(
            provider_id=str(provider_override or resolved_base.provider_id),
            protocol=resolved_base.protocol,
            base_url=resolved_base.base_url,
            model_id=str(model_override or resolved_base.model_id),
            api_key=resolved_base.api_key,
            reasoning_effort=effort,
            extra_headers=resolved_base.extra_headers,
        )

    owned_usage_ledger = False
    if usage_ledger is None:
        usage_ledger = UniversalUsageLedger(state_dir / "usage_ledger.sqlite3")
        owned_usage_ledger = True

    owned_search_indexes: Optional[IsolatedSearchIndexes] = None
    if harness_origin is None:
        if harness_server is None:
            client_kwargs: dict[str, Any] = {}
            if provider_transport is not None:
                client_kwargs["stream_transport"] = provider_transport
            tool_registry = ToolRegistry()
            owned_search_indexes = IsolatedSearchIndexes(state_dir / "search_index")
            search_runtime = SearchRuntime(indexes=owned_search_indexes)
            mount_search_tools(tool_registry, search_runtime, ContextTracker())
            web_runtime = WebRuntime()
            mount_computer_tools(tool_registry, web_runtime=web_runtime, desktop=cua_desktop)
            loop = UnifiedAgentLoop(
                provider_client=UnifiedProviderClient(**client_kwargs),
                tool_executor=ToolExecutor(tool_registry, privacy_gateway=privacy_gateway),
                privacy_gateway=privacy_gateway,
                usage_ledger=usage_ledger,
                subsystem="main_agent",
            )
            fallback_route = default_route or _route_resolver({})
            owned_harness = MimiHarnessServer(
                loop=loop,
                default_route=fallback_route,
                bearer_token=token,
                profile=profile,
                principal=principal,
                host="127.0.0.1",
                port=0,
                route_resolver=_route_resolver if default_route is None else None,
                db_path=state_dir / "harness-sessions.sqlite3",
            ).start()
            harness_server = owned_harness
        origin = harness_server.base_url
    else:
        origin = harness_origin.rstrip("/")

    client = HermesClient(origin, {"Authorization": f"Bearer {token}"})

    # Persistent authorized session store for standalone unified mode (Zero Core / Zero Hermes).
    grants_path = state_dir / "unified-session-grants.json"
    grants_lock = threading.RLock()
    granted_sessions: set[str] = set()
    if grants_path.is_file():
        try:
            loaded = json.loads(grants_path.read_text(encoding="utf-8"))
            if isinstance(loaded, list):
                granted_sessions.update(str(s) for s in loaded if isinstance(s, str) and s)
        except (OSError, ValueError):
            pass
    if harness_server is not None:
        for row in harness_server.sessions.list_sessions():
            sid = row.get("session_id")
            if isinstance(sid, str) and sid:
                granted_sessions.add(sid)

    def _save_grants_locked() -> None:
        grants_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        grants_path.write_text(json.dumps(sorted(granted_sessions), ensure_ascii=False), encoding="utf-8")
        try:
            os.chmod(grants_path, 0o600)
        except OSError:
            pass

    def grant_session(auth: Mapping[str, Any], session_id: str) -> None:
        if not auth or auth.get("authenticated") is not True:
            raise PermissionError("auth_required")
        with grants_lock:
            granted_sessions.add(str(session_id))
            _save_grants_locked()

    def authorize_session(auth: Mapping[str, Any], session_id: str) -> bool:
        if not auth or auth.get("authenticated") is not True:
            return False
        if (auth.get("principal"), auth.get("profile")) != (principal, profile):
            return False
        with grants_lock:
            return str(session_id) in granted_sessions or str(session_id) in (auth.get("allowed_sessions") or [])

    vm_rpc_url = os.environ.get("MIMI_VM_RPC_URL", "").strip()
    vm_rpc_token = os.environ.get("MIMI_VM_RPC_TOKEN", "").strip() or None
    vm_display = os.environ.get("MIMI_VM_DISPLAY", ":1").strip() or ":1"
    vm_vnc_port = int(os.environ.get("MIMI_VM_VNC_PORT", "5901"))
    vm_novnc_port = int(os.environ.get("MIMI_VM_NOVNC_PORT", "6080"))

    if cua_desktop is not None:
        if vnc_session is None:
            vnc_session = cua_desktop.vnc_session
    elif vm_rpc_url:
        if vnc_session is None:
            vnc_session = VncTakeoverSession(
                display=vm_display,
                vnc_port=vm_vnc_port,
                novnc_port=vm_novnc_port,
                session_id="unified-desktop",
            )
        cua_desktop = CuaDesktopAdapter(
            vnc_session=vnc_session,
            driver_rpc=HttpCuaDriverRpc(vm_rpc_url, bearer_token=vm_rpc_token),
        )
    elif vnc_session is None:
        vnc_session = VncTakeoverSession(session_id="unified-desktop")

    if profile_importer is None:
        sync_fn = (
            (lambda payload: cua_desktop.import_profile_state(payload["storage_state"], payload.get("indexed_db")).data)
            if cua_desktop is not None
            else None
        )
        profile_importer = ProfileImporter(vm_profile_dir=state_dir / "vm_browser_profile", remote_sync_fn=sync_fn)

    browser_runtime_bridge = CuaBrowserRuntimeBridge(cua_desktop=cua_desktop) if cua_desktop is not None else None

    pi_sdk_info = _inspect_pi_sdk_status()
    harness_info = {
        "backend": "unified",
        "privacy_boundary": "harness",
        "zero_hermes": True,
        "pi_sdk": pi_sdk_info,
        "google_ai_ultra_status": pi_sdk_info["google_ai_ultra_status"],
    }

    class _UnifiedGroupsCore:
        """Minimal standalone Core shim for ordinary sessions in Zero-Hermes unified mode."""

        def call(self, operation: str, args: Mapping[str, Any], identity: Mapping[str, Any]) -> Any:
            if operation == "list":
                return []
            if operation == "session_binding":
                return None
            if operation == "session_access":
                sid = str((args or {}).get("session_id") or "")
                if not authorize_session(identity, sid):
                    raise PermissionError("SESSION_FORBIDDEN")
                return {"session_id": sid, "kind": "ordinary"}
            return None

    class _UnifiedPreferencesService:
        """Standalone local habits store for Zero-Hermes mode (zero Core socket required)."""

        _KEYS = (
            "off_peak_browsing_enabled",
            "auto_collect_follow_enabled",
            "proactive_suggestions_enabled",
        )
        _CONSUMERS = ("bili_browse", "bili_collect", "bili_follow", "proactive")

        def __init__(self, path: Path) -> None:
            self._path = path
            self._lock = threading.Lock()
            self._state: dict[tuple[str, str], dict[str, Any]] = {}
            self._keys: dict[tuple[str, str, str], dict[str, Any]] = {}

        def _entry(self, auth_principal: str, auth_profile: Any) -> dict[str, Any]:
            key = (str(auth_principal), str(auth_profile or ""))
            rec = self._state.get(key)
            if rec is None:
                rec = {"version": 0, "values": {k: False for k in self._KEYS}}
                self._state[key] = rec
            v = rec["version"]
            return {
                "version": v,
                "values": dict(rec["values"]),
                "consumers": {name: {"version": v} for name in self._CONSUMERS},
            }

        def get(self, auth_principal: str, auth_profile: Any) -> dict[str, Any]:
            with self._lock:
                return self._entry(auth_principal, auth_profile)

        def save(
            self,
            auth_principal: str,
            auth_profile: Any,
            changes: Mapping[str, Any],
            *,
            expected_version: int,
            request_key: str,
        ) -> dict[str, Any]:
            with self._lock:
                req_k = (str(auth_principal), str(auth_profile or ""), str(request_key))
                if req_k in self._keys:
                    return dict(self._keys[req_k])
                key = (str(auth_principal), str(auth_profile or ""))
                cur = self._entry(auth_principal, auth_profile)
                rec = self._state[key]
                if expected_version != rec["version"]:
                    err = ValueError("Preferences version conflict")
                    setattr(err, "status", 409)
                    setattr(err, "code", "VERSION_CONFLICT")
                    setattr(err, "details", cur)
                    raise err
                for k, val in (changes or {}).items():
                    if k in self._KEYS and isinstance(val, bool):
                        rec["values"][k] = val
                rec["version"] += 1
                res = {"preferences": self._entry(auth_principal, auth_profile)}
                self._keys[req_k] = res
                return res

    class _UnifiedGuRendererService:
        def _messages_for(self, sid: str) -> list[Mapping[str, Any]]:
            if owned_harness is not None:
                try:
                    return list(owned_harness.sessions.get_messages(sid) or ())
                except Exception:
                    return []
            try:
                resp = client.json("GET", f"/api/sessions/{sid}/messages")
                if isinstance(resp, Mapping) and isinstance(resp.get("data"), list):
                    return [m for m in resp["data"] if isinstance(m, Mapping)]
            except Exception:
                pass
            return []

        def _project_row(self, sid: str, row: Mapping[str, Any]) -> Optional[dict[str, Any]]:
            nmi = row.get("native_message_identity")
            if not isinstance(nmi, Mapping):
                nmi = {}
            msg_id = str(row.get("message_id") or row.get("id") or nmi.get("message_id") or "")
            run_id = nmi.get("run_id") or row.get("run_id")
            if not msg_id or not run_id:
                return None
            return {
                "session_id": sid,
                "origin_session_id": nmi.get("origin_session_id") or sid,
                "message_id": msg_id,
                "run_id": run_id,
                "content": str(row.get("content") or ""),
                "native_identity": "verified" if nmi.get("native_identity") == "verified" else "pending",
                "terminal": nmi.get("run_status") or "completed",
                "final_received": True,
                "blocks": [],
            }

        def history(self, sid: str, *, identity: Any = None) -> list[dict[str, Any]]:
            out: list[dict[str, Any]] = []
            for row in self._messages_for(sid):
                if row.get("role") != "assistant":
                    continue
                rec = self._project_row(sid, row)
                if rec and rec["native_identity"] == "verified":
                    out.append(rec)
            return out

        def get(self, sid: str, mid: str, *, identity: Any = None) -> Optional[dict[str, Any]]:
            target = str(mid)
            for row in self._messages_for(sid):
                if row.get("role") != "assistant":
                    continue
                nmi = row.get("native_message_identity")
                stream_id = str(nmi.get("stream_message_id") or "") if isinstance(nmi, Mapping) else ""
                rec = self._project_row(sid, row)
                if rec and (rec["message_id"] == target or stream_id == target):
                    return rec
            return None

        def retain_identity(self, *_args: Any, **_kwargs: Any) -> None:
            return None

        def control(self, _body: Mapping[str, Any], *, identity: Any = None) -> dict[str, Any]:
            return {"version": 1, "blocks": []}

    class _UnifiedTasksService:
        _GROUPS = ("overdue", "quiet", "waiting", "needs_more", "received")

        def read(self, _identity: Any) -> dict[str, Any]:
            return {
                "items": [],
                "waiting_groups": {g: [] for g in self._GROUPS},
                "as_of": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            }

        def command(self, _operation: str, _payload: Mapping[str, Any], _identity: Any) -> dict[str, Any]:
            return {"applied": False, "reason": "NO_TASK_FOUND"}

    class _UnifiedGoalsService:
        def call(self, operation: str, _payload: Mapping[str, Any], _identity: Any) -> dict[str, Any]:
            if operation == "list_goals":
                return {"goals": []}
            if operation == "get_goal":
                return {"goal": None}
            return {"applied": False, "reason": "UNSUPPORTED_IN_STANDALONE"}

    class _UnifiedApprovalService:
        def call(self, operation: str, _payload: Mapping[str, Any], _identity: Any) -> dict[str, Any]:
            if operation == "list":
                return {"items": []}
            return {"status": "empty"}

    class _UnifiedNotificationsService:
        def list(self, _identity: Any) -> dict[str, Any]:
            return {"items": []}

        def channels(self, _identity: Any) -> dict[str, Any]:
            return {"channels": []}

    class _UnifiedConnectionsService:
        def list(self, _identity: Any) -> dict[str, Any]:
            return {"sources": []}

    class _UnifiedPluginGateway:
        def get_status(self, _identity: Any, plugin_id: Optional[str] = None) -> dict[str, Any]:
            return {"plugins": [], "capabilities": [], "plugin": None if plugin_id else {}}

        def list_catalog(
            self,
            _identity: Any,
            *,
            runtime_kind: Optional[str] = None,
            include_capabilities: bool = True,
        ) -> dict[str, Any]:
            return {"plugins": [], "capabilities": []}

        def list_ext_apps(self, _identity: Any) -> dict[str, Any]:
            return {"apps": []}

        def chat_app_preview_receipt(self, *_args: Any, **_kwargs: Any) -> None:
            return None

    class _UnifiedAttachmentsService:
        def call(self, operation: str, payload: Mapping[str, Any], _auth: Mapping[str, Any]) -> dict[str, Any]:
            if operation == "history":
                return {
                    "session_id": payload.get("session_id"),
                    "message_id": str(payload.get("message_id") or ""),
                    "attachments": [],
                    "materials": [],
                }
            if operation == "lookup":
                return {"attachments": [], "materials": []}
            if operation == "library":
                return {"attachments": []}
            if operation == "policy":
                return {"max_bytes": 10 * 1024 * 1024, "allowed_mimes": []}
            return {"ok": True}

    class _UnifiedGuActionsService:
        def status(self, _body: Mapping[str, Any], *, identity: Any = None) -> dict[str, Any]:
            return {"status": "not_found"}

        def plain(self, _sid: str, _mid: str, *, identity: Any = None) -> dict[str, Any]:
            return {"actions": []}

    class _UnifiedLocalVault:
        def list_entries(self, **_identity: Any) -> list[dict[str, Any]]:
            return []

        def list_cards(self, **_identity: Any) -> list[dict[str, Any]]:
            return []

    class _UnifiedWorkshopControl:
        """Zero-Hermes Workshop Control backing `workshop_redo` / `workshop_hold_stop` fine-line lanes."""

        def __init__(self) -> None:
            self._lock = threading.RLock()
            self._revision = 1
            self._seq = 0
            self._tasks: dict[str, dict[str, Any]] = {}
            self._attempts: dict[str, dict[str, Any]] = {}
            self._events: list[dict[str, Any]] = []
            self._holds: dict[str, dict[str, Any]] = {}
            self._requests: dict[tuple[str, str, str], dict[str, Any]] = {}

        def _bump(self, task_id: str, attempt_id: str, event_type: str) -> None:
            self._revision += 1
            self._seq += 1
            self._events.append({
                "seq": self._seq,
                "task_id": task_id,
                "attempt_id": attempt_id,
                "event_type": event_type,
                "occurred_at": time.time(),
            })

        def upsert_task(
            self,
            *,
            task_id: str,
            goal: str,
            state: str = "RUNNING",
            owner: str = "Sol",
            attempt_state: str = "RUNNING",
            quiet: bool = False,
            dependencies: Optional[list[str]] = None,
            acceptance: Optional[dict[str, Any]] = None,
            delivery: Optional[dict[str, Any]] = None,
            occurred_at: Optional[float] = None,
        ) -> None:
            with self._lock:
                aid = f"{task_id}_att_1"
                existing = self._tasks.get(task_id)
                if existing and existing.get("current_attempt_id"):
                    aid = str(existing["current_attempt_id"])
                self._tasks[task_id] = {
                    "spec": {
                        "task_id": task_id,
                        "goal": goal,
                        "dependencies": list(dependencies or []),
                    },
                    "state": state,
                    "current_attempt_id": aid,
                    "seat_id": owner,
                    "agent_name": owner,
                    "stop_requested": state in ("CANCEL_REQUESTED", "CANCELLED"),
                    "admission_held": task_id in self._holds and self._holds[task_id].get("active") is True,
                    "acceptance": acceptance,
                    "delivery": delivery,
                    "result_links": [],
                }
                self._attempts[aid] = {
                    "attempt_id": aid,
                    "task_id": task_id,
                    "generation": 1,
                    "state": attempt_state,
                    "quiet": bool(quiet),
                    "runner_ref": owner,
                    "result_refs": list((delivery or {}).get("result_refs") or []),
                    "log_refs": [],
                }
                self._revision += 1
                self._seq += 1
                self._events.append({
                    "seq": self._seq,
                    "task_id": task_id,
                    "attempt_id": aid,
                    "event_type": f"task.{state.lower()}",
                    "occurred_at": float(occurred_at if occurred_at is not None else time.time()),
                })

        def snapshot(self) -> dict[str, Any]:
            with self._lock:
                return {
                    "repo_id": "unified-workspace",
                    "revision": self._revision,
                    "source": "unified",
                    "observed_at": time.time(),
                    "tasks": list(self._tasks.values()),
                    "attempts": list(self._attempts.values()),
                    "workers": [
                        {
                            "attempt_id": a["attempt_id"],
                            "task_id": a["task_id"],
                            "seat": a.get("runner_ref"),
                            "state": a.get("state"),
                            "quiet": a.get("quiet"),
                        }
                        for a in self._attempts.values()
                    ],
                    "claims": [],
                    "holds": list(self._holds.values()),
                    "events": list(self._events),
                    "links": [],
                }

        def call(self, operation: str, payload: Mapping[str, Any], identity: Mapping[str, Any]) -> dict[str, Any]:
            if not identity or identity.get("authenticated") is not True:
                raise PermissionError("AUTH_REQUIRED")
            with self._lock:
                if operation in ("workshop_redo.tasks", "snapshot"):
                    return self.snapshot()
                if operation == "events":
                    after_seq = int(payload.get("after_seq") or 0)
                    limit = int(payload.get("limit") or 100)
                    items = [dict(ev) for ev in self._events if int(ev.get("seq") or 0) > after_seq][:limit]
                    return {
                        "events": items,
                        "revision": self._revision,
                        "cursor_seq": self._seq,
                        "has_more": False,
                        "source": "unified",
                    }
                if operation in ("workshop_request_status", "request_status"):
                    key = (
                        str(payload.get("operation") or ""),
                        str(payload.get("task_id") or ""),
                        str(payload.get("request_key") or ""),
                    )
                    return dict(self._requests.get(key) or {"status": "not_found"})

                task_id = str(payload.get("task_id") or "")
                req_key = str(payload.get("request_key") or "")
                cache_key = (operation, task_id, req_key)
                if req_key and cache_key in self._requests:
                    return dict(self._requests[cache_key])
                task = self._tasks.get(task_id)
                if task is None:
                    err = ValueError("找不到对应的权威 task_id，请刷新任务记录")
                    setattr(err, "status", 404)
                    setattr(err, "code", "TASK_NOT_FOUND")
                    raise err
                aid = str(task.get("current_attempt_id") or "")
                att = self._attempts.get(aid)

                if operation == "workshop_redo.collect":
                    task["state"] = "REVIEW_READY"
                    if att is not None:
                        att["state"] = "EXITED"
                        att["quiet"] = True
                    self._bump(task_id, aid, "attempt.collected")
                    res = {
                        "status": "collected",
                        "task_id": task_id,
                        "attempt_id": aid,
                        "result": {"verification": "verified"},
                    }
                elif operation == "workshop_redo.redo":
                    next_gen = (int(att.get("generation") or 1) + 1) if att else 2
                    new_aid = f"{task_id}_att_{next_gen}"
                    new_spec = payload.get("task_spec")
                    if isinstance(new_spec, Mapping) and new_spec.get("goal"):
                        task["spec"]["goal"] = str(new_spec["goal"])
                    task["state"] = "RUNNING"
                    task["current_attempt_id"] = new_aid
                    self._attempts[new_aid] = {
                        "attempt_id": new_aid,
                        "task_id": task_id,
                        "generation": next_gen,
                        "state": "RUNNING",
                        "quiet": False,
                        "runner_ref": str(payload.get("runner_ref") or task.get("seat_id") or "Sol"),
                        "result_refs": [],
                        "log_refs": [],
                    }
                    self._bump(task_id, new_aid, "attempt.started")
                    res = {"status": "started", "task_id": task_id, "attempt_id": new_aid, "linked": False}
                elif operation in ("hold", "workshop_hold"):
                    self._holds[task_id] = {"task_id": task_id, "active": True}
                    task["admission_held"] = True
                    self._bump(task_id, aid, "task.held")
                    res = {"status": "held", "task_id": task_id, "attempt_id": aid}
                elif operation in ("resume", "workshop_resume"):
                    self._holds.pop(task_id, None)
                    task["admission_held"] = False
                    self._bump(task_id, aid, "task.resumed")
                    res = {"status": "resumed", "task_id": task_id, "attempt_id": aid}
                elif operation in ("stop", "workshop_stop", "cancel"):
                    task["stop_requested"] = True
                    task["state"] = "CANCEL_REQUESTED"
                    if att is not None:
                        att["state"] = "CANCELLED"
                        att["quiet"] = True
                    self._bump(task_id, aid, "task.stop_requested")
                    res = {"status": "stopping", "task_id": task_id, "attempt_id": aid}
                else:
                    raise ValueError(f"Unsupported workshop operation: {operation}")

                if req_key:
                    self._requests[cache_key] = dict(res)
                return res

    workshop_control = _UnifiedWorkshopControl()

    services: dict[str, Any] = {
        "v18_state_root": state_dir,
        "providers_store": providers_store,
        "usage_ledger": usage_ledger,
        "mimi_harness_info": harness_info,
        "harness_explicit_detector": explicit_detector,
        "harness_privacy_gateway": privacy_gateway,
        "vnc_takeover_session": vnc_session,
        "profile_importer": profile_importer,
        **({"cua_desktop": cua_desktop, "browser_runtime": browser_runtime_bridge} if browser_runtime_bridge is not None else {}),
        "workshop_setup": {"configured": True, "repo_id": "unified-workspace", "reason": None},
        "workshop_redo_repo_id": "unified-workspace",
        "workshop_accept_repo_id": "unified-workspace",
        "workshop_deliver_repo_id": "unified-workspace",
        "workshop_control": workshop_control,
        "groups": {"core": _UnifiedGroupsCore()},
        "preferences": _UnifiedPreferencesService(state_dir / "preferences.json"),
        "gu_renderer": _UnifiedGuRendererService(),
        "gu_actions": _UnifiedGuActionsService(),
        "attachments": _UnifiedAttachmentsService(),
        "mimi_tasks": _UnifiedTasksService(),
        "mimi_goals": _UnifiedGoalsService(),
        "approval": _UnifiedApprovalService(),
        "notifications": _UnifiedNotificationsService(),
        "connections": _UnifiedConnectionsService(),
        "plugin_gateway": _UnifiedPluginGateway(),
        "local_vault": _UnifiedLocalVault(),
        "target_role": {
            "harness_backend": "unified",
            "privacy_boundary": "harness",
            "hermes": client,
            "hermes_for": lambda _auth: client,
            "grant_session": grant_session,
            "authorize_session": authorize_session,
            "registry": lambda: {"version": 1, "source": "unified", "seats": []},
            "roles": lambda: {},
        },
        "genui_flags": {
            key: (
                loaded_cfg.get("genui_flags", {}).get(key) is True
                if isinstance(loaded_cfg.get("genui_flags"), Mapping)
                else True
            )
            for key in ("incremental_rendering", "local_streaming_interaction", "motion")
        },
    }
    if owned_harness is not None:
        services["mimi_harness_server"] = owned_harness
    if extra_services:
        services.update(extra_services)

    pending_auth_provider = auth_provider
    if pending_auth_provider is None:
        browser_secret = auth_cookie_token or secrets.token_urlsafe(32)
        services["local_login"] = lambda password: isinstance(password, str) and secrets.compare_digest(password, browser_secret)

        def _owner_identity() -> dict[str, Any]:
            with grants_lock:
                allowed = sorted(granted_sessions)
            return {
                "authenticated": True,
                "principal": principal,
                "profile": profile,
                "allowed_sessions": allowed,
                "allowed_seats": [],
            }

        services.setdefault("remote_principal", lambda _password=None: _owner_identity())
        services.setdefault("remote_identity_for", lambda _principal, _profile=None: _owner_identity())

        def _verify_unified_auth(request: Any) -> dict[str, Any]:
            if auth_cookie_token is None and not request.headers.get("Cookie") and not request.headers.get("Authorization"):
                # Default loopback trusted owner session when caller did not supply an explicit cookie gate.
                return _owner_identity()
            cookie = SimpleCookie()
            cookie.load(request.headers.get("Cookie", ""))
            item = cookie.get("ui26_session")
            hdr = request.headers.get("Authorization", "")
            matched = bool(item and secrets.compare_digest(item.value, browser_secret)) or (
                hdr.startswith("Bearer ") and secrets.compare_digest(hdr[7:].strip(), browser_secret)
            )
            if not matched:
                return {"authenticated": False, "principal": None, "profile": None, "allowed_sessions": [], "allowed_seats": []}
            return _owner_identity()

        pending_auth_provider = _verify_unified_auth

    app = App(root=frontend_root, fixture=False, services=services, remote_config=remote_config)
    app.set_auth_provider(pending_auth_provider)

    app.register_features()
    if not include_enterprise:
        app.features[:] = [f for f in app.features if not f.startswith("enterprise_")]

    def cleanup() -> None:
        if owned_harness is not None:
            owned_harness.close()
        if owned_usage_ledger:
            usage_ledger.close()

    return app, cleanup
