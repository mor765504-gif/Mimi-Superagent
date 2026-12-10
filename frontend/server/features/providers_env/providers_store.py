"""Persistent Model Providers store, secret key-file vault, and Model Roles inference router."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
from typing import Any, Callable, Mapping
from urllib import error as urllib_error
from urllib import request as urllib_request
from urllib.parse import urlsplit

from .catalog import (
    CATALOG_BY_ID,
    HERMES_PROVIDER_CATALOG,
    PROVIDER_GROUPS,
    CodexAuthInspector,
    load_hermes_catalog_overlay,
)


MODEL_ROLE_IDS: tuple[str, ...] = ("coordinator", "auxiliary", "worker")

MODEL_ROLE_LABELS: Mapping[str, dict[str, str]] = {
    "coordinator": {
        "zh": "默认总控模型",
        "en": "Default Coordinator Model",
        "zh_desc": "负责主对话规划、多 Agent 调度与最终回执收敛",
        "en_desc": "Handles primary conversation planning, delegation, and synthesis",
    },
    "auxiliary": {
        "zh": "辅助模型",
        "en": "Auxiliary Model",
        "zh_desc": "负责记忆整理、摘要压缩与轻量级工具辅助",
        "en_desc": "Handles memory compaction, summarization, and lightweight helpers",
    },
    "worker": {
        "zh": "Worker 模型",
        "en": "Worker Model",
        "zh_desc": "负责工坊并发子任务与代码/研究执行",
        "en_desc": "Handles workshop subagent tasks, coding, and research execution",
    },
}

VALID_PROTOCOLS = frozenset({
    "openai_chat",
    "openai_responses",
    "anthropic_messages",
    "gemini_generate",
    "gemini_interactions",
    "codex_responses",
    "ollama_native",
})

VALID_REASONING_EFFORTS = frozenset({"low", "medium", "high", "xhigh"})

_SAFE_PROVIDER_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,63}$")


class ProvidersStoreError(RuntimeError):
    """Structured error raised by ProvidersStore."""

    def __init__(self, status: int, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.status = int(status)
        self.code = str(code)
        self.details = dict(details or {})


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _normalize_reasoning_effort(reasoning_effort: Any, *, default: str = "medium") -> str:
    """Validate and normalize reasoning_effort against low|medium|high|xhigh."""
    if reasoning_effort is None:
        return default
    if not isinstance(reasoning_effort, str):
        raise ProvidersStoreError(400, "INVALID_INPUT", "reasoning_effort must be low, medium, high, or xhigh")
    effort = reasoning_effort.strip().lower()
    if not effort:
        return default
    if effort not in VALID_REASONING_EFFORTS:
        raise ProvidersStoreError(400, "INVALID_INPUT", "reasoning_effort must be low, medium, high, or xhigh")
    return effort


def validate_endpoint_url(url: str | None, *, allow_empty: bool = False) -> str:
    """Validate an HTTP/HTTPS endpoint URL without accepting credentials in the URL."""
    raw = str(url or "").strip()
    if not raw:
        if allow_empty:
            return ""
        raise ProvidersStoreError(400, "INVALID_ENDPOINT_URL", "Endpoint base_url is required")
    if len(raw) > 512 or any(ch in raw for ch in "\x00\r\n\t "):
        raise ProvidersStoreError(400, "INVALID_ENDPOINT_URL", "Endpoint base_url contains invalid characters")
    parsed = urlsplit(raw)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        raise ProvidersStoreError(400, "INVALID_ENDPOINT_URL", "Endpoint base_url must use http:// or https://")
    if parsed.username or parsed.password:
        raise ProvidersStoreError(400, "INVALID_ENDPOINT_URL", "Credentials embedded in base_url are forbidden")
    return raw.rstrip("/")


def _mask_secret_hint(secret: str | None) -> str | None:
    if not isinstance(secret, str) or not secret.strip():
        return None
    s = secret.strip()
    if len(s) <= 8:
        return "••••"
    prefix = s[:3] if re.match(r"^[A-Za-z0-9_-]{2,3}$", s[:3]) else ""
    return f"{prefix}••••{s[-4:]}"


def _open_private_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if not db_path.exists():
        fd = os.open(str(db_path), os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
    try:
        os.chmod(db_path, 0o600)
    except OSError:
        pass
    conn = sqlite3.connect(str(db_path), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def _default_http_probe(url: str, headers: dict[str, str], timeout: float = 4.0) -> tuple[int, dict[str, Any]]:
    req = urllib_request.Request(url, headers=headers, method="GET")
    try:
        with urllib_request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(256 * 1024)
            data = json.loads(raw.decode("utf-8")) if raw else {}
            return int(resp.status), data if isinstance(data, dict) else {}
    except urllib_error.HTTPError as exc:
        return int(exc.code), {}
    except Exception as exc:
        raise ProvidersStoreError(502, "PROVIDER_PROBE_FAILED", f"Probe failed: {type(exc).__name__}") from None


def _parse_sse_response(raw_text: str) -> dict[str, Any]:
    """Parse SSE text/event-stream payload from Codex Responses into a single response dict."""
    deltas: list[str] = []
    completed: dict[str, Any] | None = None
    last_event: dict[str, Any] | None = None
    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("data:"):
            continue
        payload_str = stripped[5:].strip()
        if not payload_str or payload_str == "[DONE]":
            continue
        try:
            ev = json.loads(payload_str)
        except Exception:
            continue
        if not isinstance(ev, dict):
            continue
        last_event = ev
        ev_type = str(ev.get("type") or "")
        if ev_type == "response.output_text.delta" and isinstance(ev.get("delta"), str):
            deltas.append(ev["delta"])
        elif ev_type in ("response.completed", "response.done"):
            resp_obj = ev.get("response")
            completed = dict(resp_obj) if isinstance(resp_obj, dict) else dict(ev)
        elif isinstance(ev.get("response"), dict) and completed is None:
            completed = dict(ev["response"])
    result: dict[str, Any] = completed or (dict(last_event) if last_event else {})
    if not isinstance(result.get("output_text"), str) or not result.get("output_text"):
        extracted: list[str] = []
        for item in result.get("output") or []:
            if not isinstance(item, dict):
                continue
            for block in item.get("content") or []:
                if isinstance(block, dict) and isinstance(block.get("text"), str):
                    extracted.append(block["text"])
        text = "".join(extracted) or "".join(deltas)
        if text:
            result["output_text"] = text
    return result


def _default_http_post(url: str, headers: dict[str, str], body: dict[str, Any], timeout: float = 10.0) -> tuple[int, dict[str, Any]]:
    encoded = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib_request.Request(
        url,
        data=encoded,
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib_request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(512 * 1024)
            content_type = str(resp.headers.get("Content-Type") or "").lower()
            text = raw.decode("utf-8", errors="replace") if raw else ""
            if "text/event-stream" in content_type or text.lstrip().startswith(("event:", "data:")):
                data = _parse_sse_response(text)
            else:
                data = json.loads(text) if text.strip() else {}
            return int(resp.status), data if isinstance(data, dict) else {}
    except urllib_error.HTTPError as exc:
        raw = exc.read(64 * 1024)
        try:
            err_body = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            err_body = {"raw_error": raw.decode("utf-8", errors="replace")[:500]} if raw else {}
        return int(exc.code), err_body if isinstance(err_body, dict) else {}
    except Exception as exc:
        raise ProvidersStoreError(502, "PROVIDER_DISPATCH_FAILED", f"Inference dispatch failed: {type(exc).__name__}") from None


class ProvidersStore:
    """Durable store for connected providers, 0o600 API keys, and Model Roles inference routing."""

    def __init__(
        self,
        state_root: Path,
        *,
        codex_inspector: CodexAuthInspector | None = None,
        hermes_home: Path | None = None,
        http_probe: Callable[[str, dict[str, str], float], tuple[int, dict[str, Any]]] | None = None,
        http_post: Callable[[str, dict[str, str], dict[str, Any], float], tuple[int, dict[str, Any]]] | None = None,
    ) -> None:
        self.state_root = Path(state_root).expanduser().resolve()
        self.state_root.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.state_root, 0o700)
        except OSError:
            pass
        self.secrets_dir = self.state_root / "secrets"
        self.secrets_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.secrets_dir, 0o700)
        except OSError:
            pass
        self.codex = codex_inspector or CodexAuthInspector()
        self.hermes_home = hermes_home
        self._http_probe = http_probe or _default_http_probe
        self._http_post = http_post or _default_http_post
        self._lock = threading.RLock()
        self._conn = _open_private_db(self.state_root / "providers_env.sqlite3")
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS connected_providers (
                    provider_id TEXT PRIMARY KEY,
                    display_name TEXT NOT NULL,
                    group_id TEXT NOT NULL,
                    protocol TEXT NOT NULL,
                    base_url TEXT NOT NULL,
                    default_model TEXT NOT NULL,
                    models_json TEXT NOT NULL,
                    auth_source TEXT NOT NULL,
                    key_file_path TEXT,
                    credential_hint TEXT,
                    connected INTEGER NOT NULL DEFAULT 1,
                    last_probe_json TEXT,
                    last_inference_json TEXT,
                    inference_verified_at TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS model_roles (
                    role_id TEXT PRIMARY KEY,
                    provider_id TEXT NOT NULL,
                    model_id TEXT NOT NULL,
                    fallback_provider_id TEXT,
                    fallback_model_id TEXT,
                    reasoning_effort TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS meta_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            existing_cols = {
                row["name"]
                for row in self._conn.execute("PRAGMA table_info(connected_providers)").fetchall()
            }
            if "last_inference_json" not in existing_cols:
                self._conn.execute("ALTER TABLE connected_providers ADD COLUMN last_inference_json TEXT")
            if "inference_verified_at" not in existing_cols:
                self._conn.execute("ALTER TABLE connected_providers ADD COLUMN inference_verified_at TEXT")
            cur = self._conn.execute("SELECT value FROM meta_state WHERE key = 'roles_version'").fetchone()
            if cur is None:
                self._conn.execute("INSERT INTO meta_state (key, value) VALUES ('roles_version', '0')")
            # Seed default model roles cleanly if empty (does NOT fabricate connected status).
            existing_roles = {
                row["role_id"]
                for row in self._conn.execute("SELECT role_id FROM model_roles").fetchall()
            }
            now = _utc_now_iso()
            defaults = {
                "coordinator": ("openai-codex", "gpt-6.2-sol", "openai", "gpt-5", "high"),
                "auxiliary": ("deepseek", "deepseek-chat", "ollama", "qwen2.5:14b", "medium"),
                "worker": ("anthropic", "claude-sonnet-4-5", "openai-codex", "gpt-5.2-codex", "medium"),
            }
            for role_id, (prov, mod, fb_prov, fb_mod, default_effort) in defaults.items():
                if role_id not in existing_roles:
                    self._conn.execute(
                        """
                        INSERT INTO model_roles (role_id, provider_id, model_id, fallback_provider_id, fallback_model_id, reasoning_effort, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (role_id, prov, mod, fb_prov, fb_mod, default_effort, now),
                    )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _write_secret_file(self, provider_id: str, secret: str) -> str:
        digest = hashlib.sha256(provider_id.encode("utf-8")).hexdigest()[:12]
        target = self.secrets_dir / f"provider-{digest}.key"
        tmp = self.secrets_dir / f".provider-{digest}.{secrets.token_hex(6)}.tmp"
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(secret.strip())
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, target)
            os.chmod(target, 0o600)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        return str(target)

    def _read_secret_file_internal(self, key_file_path: str | None) -> str | None:
        if not key_file_path:
            return None
        path = Path(key_file_path)
        if not path.is_file():
            return None
        try:
            text = path.read_text(encoding="utf-8").strip()
            return text or None
        except OSError:
            return None

    def _row_to_public_provider(self, row: sqlite3.Row, *, codex_state: dict[str, Any] | None = None) -> dict[str, Any]:
        pid = row["provider_id"]
        cat = CATALOG_BY_ID.get(pid, {})
        models = []
        try:
            parsed_models = json.loads(row["models_json"])
            if isinstance(parsed_models, list):
                models = [str(m) for m in parsed_models if isinstance(m, str) and m.strip()]
        except Exception:
            models = []
        last_probe = None
        if row["last_probe_json"]:
            try:
                last_probe = json.loads(row["last_probe_json"])
            except Exception:
                last_probe = None
        last_inference = None
        if "last_inference_json" in row.keys() and row["last_inference_json"]:
            try:
                last_inference = json.loads(row["last_inference_json"])
            except Exception:
                last_inference = None
        inference_verified_at = row["inference_verified_at"] if "inference_verified_at" in row.keys() else None

        auth_source = row["auth_source"]
        key_present = bool(row["key_file_path"] and Path(row["key_file_path"]).is_file())
        connected = bool(row["connected"])
        ready = connected
        if auth_source == "codex_auth_reuse":
            cs = codex_state if codex_state is not None else self.codex.inspect()
            ready = connected and bool(cs.get("ready"))
        elif cat.get("requires_api_key") or auth_source == "byok_key_file":
            ready = connected and key_present

        discovery_status = (
            ("discovered" if last_probe.get("ok") else "probe_failed")
            if isinstance(last_probe, dict)
            else "not_probed"
        )
        inference_verified = bool(
            inference_verified_at and isinstance(last_inference, dict) and last_inference.get("ok") is True
        )
        if not ready:
            readiness_stage = "unconfigured"
        elif inference_verified:
            readiness_stage = "inference_verified"
        elif discovery_status == "discovered":
            readiness_stage = "models_discovered"
        else:
            readiness_stage = "configured"

        return {
            "provider_id": pid,
            "display_name": row["display_name"],
            "zh_name": cat.get("zh_name", row["display_name"]),
            "en_name": cat.get("en_name", row["display_name"]),
            "group": row["group_id"],
            "brand_icon": cat.get("brand_icon", "generic"),
            "protocol": row["protocol"],
            "base_url": row["base_url"],
            "default_model": row["default_model"],
            "models": models or ([row["default_model"]] if row["default_model"] else []),
            "auth_kind": cat.get("auth_kind", "custom_endpoint"),
            "auth_source": auth_source,
            "connected": connected,
            "ready": ready,
            "readiness_stage": readiness_stage,
            "discovery_status": discovery_status,
            "inference_verified": inference_verified,
            "inference_verified_at": inference_verified_at,
            "last_inference": last_inference,
            "credential_configured": key_present or (auth_source == "codex_auth_reuse" and bool((codex_state or {}).get("ready"))),
            "credential_hint": row["credential_hint"],
            "last_probe": last_probe,
            "updated_at": row["updated_at"],
        }

    def list_catalog_and_state(self, *, probe_codex_cli: bool = False) -> dict[str, Any]:
        codex_state = self.codex.inspect(probe_cli=probe_codex_cli)
        hermes_overlay = load_hermes_catalog_overlay(self.hermes_home)
        with self._lock:
            rows = self._conn.execute("SELECT * FROM connected_providers ORDER BY updated_at DESC").fetchall()
            connected_map = {
                row["provider_id"]: self._row_to_public_provider(row, codex_state=codex_state)
                for row in rows
            }

        connected_list = [p for p in connected_map.values() if p.get("connected")]
        groups_out: dict[str, list[dict[str, Any]]] = {
            "connected": connected_list,
            "subscriptions": [],
            "api_providers": [],
            "custom_local": [],
        }

        for item in HERMES_PROVIDER_CATALOG:
            pid = item["provider_id"]
            existing = connected_map.get(pid)
            merged = {
                **item,
                "connected": bool(existing and existing.get("connected")),
                "ready": bool(existing and existing.get("ready")),
                "readiness_stage": existing.get("readiness_stage") if existing else "unconfigured",
                "discovery_status": existing.get("discovery_status") if existing else "not_probed",
                "inference_verified": bool(existing and existing.get("inference_verified")),
                "inference_verified_at": existing.get("inference_verified_at") if existing else None,
                "last_inference": existing.get("last_inference") if existing else None,
                "auth_source": existing["auth_source"] if existing else ("codex_detected" if (pid == "openai-codex" and codex_state.get("detected")) else "unconfigured"),
                "credential_configured": bool(existing and existing.get("credential_configured")),
                "credential_hint": existing.get("credential_hint") if existing else None,
                "base_url": existing["base_url"] if existing else item["default_base_url"],
                "default_model": existing["default_model"] if existing else item["default_model"],
                "protocol": existing["protocol"] if existing else item["protocol"],
                "models": existing["models"] if existing else list(item["models"]),
                "last_probe": existing.get("last_probe") if existing else None,
            }
            if pid == "openai-codex":
                merged["codex_auth"] = codex_state
            groups_out[item["group"]].append(merged)

        # Include custom:* named endpoints under custom_local as well
        for pid, entry in connected_map.items():
            if pid not in CATALOG_BY_ID:
                groups_out["custom_local"].append(entry)

        return {
            "groups": list(PROVIDER_GROUPS),
            "catalog_by_group": groups_out,
            "connected_providers": connected_list,
            "codex_auth": codex_state,
            "hermes_overlay": hermes_overlay,
        }

    def connect_provider(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        raw_pid = str(payload.get("provider_id") or "").strip().lower()
        if not raw_pid or not _SAFE_PROVIDER_ID_RE.fullmatch(raw_pid):
            raise ProvidersStoreError(400, "INVALID_PROVIDER_ID", "Valid provider_id is required")

        cat = CATALOG_BY_ID.get(raw_pid)
        is_custom = raw_pid == "custom" or raw_pid.startswith("custom:") or cat is None
        group_id = cat["group"] if cat else "custom_local"
        display_name = str(payload.get("display_name") or (cat["en_name"] if cat else raw_pid)).strip()[:80]
        if not display_name:
            display_name = raw_pid

        protocol = str(payload.get("protocol") or (cat["protocol"] if cat else "openai_chat")).strip()
        if protocol not in VALID_PROTOCOLS:
            raise ProvidersStoreError(400, "INVALID_PROTOCOL", f"Unsupported protocol: {protocol}")

        default_base = cat["default_base_url"] if cat else ""
        raw_base = payload.get("base_url")
        base_url = validate_endpoint_url(
            raw_base if raw_base is not None else default_base,
            allow_empty=(raw_pid == "openai-codex"),
        )
        if is_custom and not base_url:
            raise ProvidersStoreError(400, "INVALID_ENDPOINT_URL", "Custom endpoint requires base_url")

        model_id = str(payload.get("model_id") or payload.get("default_model") or (cat["default_model"] if cat else "")).strip()
        if not model_id:
            raise ProvidersStoreError(400, "INVALID_MODEL_ID", "model_id / default_model is required")
        if len(model_id) > 160 or any(ch in model_id for ch in "\x00\r\n"):
            raise ProvidersStoreError(400, "INVALID_MODEL_ID", "Invalid model_id")

        models_input = payload.get("models")
        models: list[str] = []
        if isinstance(models_input, list):
            models = [str(m).strip() for m in models_input if isinstance(m, str) and m.strip()][:50]
        if cat and cat.get("models"):
            for m in cat["models"]:
                if m not in models:
                    models.append(m)
        if model_id not in models:
            models.insert(0, model_id)

        api_key = payload.get("api_key")
        if api_key is not None and not isinstance(api_key, str):
            raise ProvidersStoreError(400, "INVALID_API_KEY", "api_key must be a string")
        clean_key = api_key.strip() if isinstance(api_key, str) else ""
        if clean_key and (len(clean_key) > 4096 or any(ch in clean_key for ch in "\x00\r\n")):
            raise ProvidersStoreError(400, "INVALID_API_KEY", "api_key contains invalid characters")

        requires_key = bool(cat and cat.get("requires_api_key"))
        if raw_pid == "openai-codex":
            codex_state = self.codex.inspect()
            if not codex_state.get("ready") and not clean_key:
                raise ProvidersStoreError(
                    409,
                    "CODEX_AUTH_NOT_READY",
                    "Codex subscription login was not detected or has expired; sign in with Codex CLI or provide an API key",
                    {"codex_auth": codex_state},
                )
            auth_source = "byok_key_file" if clean_key else "codex_auth_reuse"
        elif raw_pid in ("ollama", "lmstudio"):
            auth_source = "byok_key_file" if clean_key else "local_no_auth"
        elif is_custom:
            auth_source = "byok_key_file" if clean_key else "custom_no_auth"
        else:
            auth_source = "byok_key_file"

        with self._lock:
            existing_row = self._conn.execute(
                "SELECT key_file_path, credential_hint FROM connected_providers WHERE provider_id = ?",
                (raw_pid,),
            ).fetchone()
            existing_key_path = existing_row["key_file_path"] if existing_row else None
            existing_hint = existing_row["credential_hint"] if existing_row else None

            if clean_key:
                key_file_path = self._write_secret_file(raw_pid, clean_key)
                credential_hint = _mask_secret_hint(clean_key)
            else:
                if requires_key and not (existing_key_path and Path(existing_key_path).is_file()):
                    raise ProvidersStoreError(400, "API_KEY_REQUIRED", f"Provider {raw_pid} requires an API key")
                key_file_path = existing_key_path
                credential_hint = existing_hint

            now = _utc_now_iso()
            self._conn.execute(
                """
                INSERT INTO connected_providers (
                    provider_id, display_name, group_id, protocol, base_url, default_model,
                    models_json, auth_source, key_file_path, credential_hint, connected, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                ON CONFLICT(provider_id) DO UPDATE SET
                    display_name = excluded.display_name,
                    group_id = excluded.group_id,
                    protocol = excluded.protocol,
                    base_url = excluded.base_url,
                    default_model = excluded.default_model,
                    models_json = excluded.models_json,
                    auth_source = excluded.auth_source,
                    key_file_path = COALESCE(excluded.key_file_path, connected_providers.key_file_path),
                    credential_hint = COALESCE(excluded.credential_hint, connected_providers.credential_hint),
                    connected = 1,
                    updated_at = excluded.updated_at
                """,
                (
                    raw_pid,
                    display_name,
                    group_id,
                    protocol,
                    base_url,
                    model_id,
                    json.dumps(models, ensure_ascii=False),
                    auth_source,
                    key_file_path,
                    credential_hint,
                    now,
                ),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM connected_providers WHERE provider_id = ?",
                (raw_pid,),
            ).fetchone()
        return self._row_to_public_provider(row)

    def reuse_codex_auth(
        self,
        *,
        model_id: str | None = None,
        reasoning_effort: str | None = None,
        probe_cli: bool = False,
    ) -> dict[str, Any]:
        codex_state = self.codex.inspect(probe_cli=probe_cli)
        if not codex_state.get("ready"):
            raise ProvidersStoreError(
                409,
                "CODEX_AUTH_NOT_READY",
                "Codex CLI / ~/.codex/auth.json login not detected or expired",
                {"codex_auth": codex_state},
            )
        cat = CATALOG_BY_ID["openai-codex"]
        raw_model = model_id.strip() if isinstance(model_id, str) else ""
        resolved_model = raw_model or cat["default_model"]
        default_effort = "high" if resolved_model == "gpt-6.2-sol" else "medium"
        effort = _normalize_reasoning_effort(reasoning_effort, default=default_effort)
        provider = self.connect_provider({
            "provider_id": "openai-codex",
            "model_id": resolved_model,
            "protocol": cat["protocol"],
            "base_url": cat["default_base_url"],
        })
        now = _utc_now_iso()
        with self._lock:
            self._conn.execute(
                """
                UPDATE model_roles
                SET provider_id = ?, model_id = ?, reasoning_effort = ?, updated_at = ?
                WHERE role_id = 'coordinator'
                """,
                ("openai-codex", resolved_model, effort, now),
            )
            version_row = self._conn.execute(
                "SELECT value FROM meta_state WHERE key = 'roles_version'"
            ).fetchone()
            current_version = int(version_row["value"]) if version_row else 0
            self._conn.execute(
                "UPDATE meta_state SET value = ? WHERE key = 'roles_version'",
                (str(current_version + 1),),
            )
            self._conn.commit()
        return provider

    def disconnect_provider(self, provider_id: str) -> dict[str, Any]:
        pid = str(provider_id or "").strip().lower()
        with self._lock:
            row = self._conn.execute(
                "SELECT key_file_path FROM connected_providers WHERE provider_id = ?",
                (pid,),
            ).fetchone()
            if row is None:
                raise ProvidersStoreError(404, "PROVIDER_NOT_FOUND", f"Provider {pid} is not connected")
            if row["key_file_path"]:
                Path(row["key_file_path"]).unlink(missing_ok=True)
            self._conn.execute("DELETE FROM connected_providers WHERE provider_id = ?", (pid,))
            self._conn.commit()
        return {"ok": True, "provider_id": pid, "disconnected": True}

    def probe_provider(self, provider_id: str, *, probe_cli: bool = True) -> dict[str, Any]:
        pid = str(provider_id or "").strip().lower()
        if pid == "openai-codex":
            codex_state = self.codex.inspect(probe_cli=probe_cli)
            probe_result = {
                "ok": bool(codex_state.get("ready")),
                "status": "ready" if codex_state.get("ready") else "unauthenticated",
                "codex_auth": codex_state,
                "probed_at": _utc_now_iso(),
            }
            with self._lock:
                self._conn.execute(
                    "UPDATE connected_providers SET last_probe_json = ? WHERE provider_id = ?",
                    (json.dumps(probe_result, ensure_ascii=False), pid),
                )
                self._conn.commit()
            return probe_result

        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM connected_providers WHERE provider_id = ?",
                (pid,),
            ).fetchone()
        cat = CATALOG_BY_ID.get(pid, {})
        base_url = row["base_url"] if row else cat.get("default_base_url", "")
        if not base_url:
            raise ProvidersStoreError(400, "INVALID_ENDPOINT_URL", f"No base_url configured for {pid}")
        protocol = row["protocol"] if row else cat.get("protocol", "openai_chat")

        headers: dict[str, str] = {"Accept": "application/json"}
        secret = self._read_secret_file_internal(row["key_file_path"] if row else None)
        if secret:
            if protocol == "anthropic_messages":
                headers["x-api-key"] = secret
                headers["anthropic-version"] = "2023-06-01"
            elif protocol == "gemini_generate":
                headers["x-goog-api-key"] = secret
            else:
                headers["Authorization"] = f"Bearer {secret}"

        probe_url = base_url.rstrip("/")
        if pid == "ollama" or protocol == "ollama_native":
            # Ollama exposes /api/tags at root or /v1/models
            if probe_url.endswith("/v1"):
                probe_url = probe_url[:-3] + "/api/tags"
            else:
                probe_url = probe_url + "/api/tags"
        elif protocol == "anthropic_messages":
            probe_url = f"{probe_url}/models" if probe_url.endswith("/v1") else f"{probe_url}/v1/models"
        else:
            probe_url = probe_url + "/models"

        status_code, body = self._http_probe(probe_url, headers, 4.0)
        discovered: list[str] = []
        if (pid == "ollama" or protocol == "ollama_native") and isinstance(body.get("models"), list):
            discovered.extend(str(m.get("name") or m.get("id")) for m in body["models"] if isinstance(m, dict) and (m.get("name") or m.get("id")))
        if isinstance(body.get("data"), list):
            discovered.extend(str(m.get("id")) for m in body["data"] if isinstance(m, dict) and m.get("id"))
        if not discovered and isinstance(body.get("models"), list):
            for m in body["models"]:
                if not isinstance(m, dict):
                    continue
                raw_name = str(m.get("name") or m.get("id") or "").strip()
                if not raw_name:
                    continue
                if protocol == "gemini_generate" and raw_name.startswith("models/"):
                    raw_name = raw_name[len("models/"):]
                discovered.append(raw_name)
        discovered = list(dict.fromkeys(discovered))

        probe_ok = 200 <= status_code < 300
        probe_result = {
            "ok": probe_ok,
            "status": "models_discovered" if probe_ok else "probe_failed",
            "discovery_status": "discovered" if probe_ok else "probe_failed",
            "inference_verified": False,
            "http_status": status_code,
            "discovered_models": discovered[:50],
            "probed_at": _utc_now_iso(),
        }
        if row is not None:
            with self._lock:
                existing_models = []
                try:
                    existing_models = json.loads(row["models_json"])
                except Exception:
                    existing_models = []
                merged_models = list(dict.fromkeys([*discovered, *existing_models]))[:50]
                self._conn.execute(
                    "UPDATE connected_providers SET models_json = ?, last_probe_json = ? WHERE provider_id = ?",
                    (json.dumps(merged_models, ensure_ascii=False), json.dumps(probe_result, ensure_ascii=False), pid),
                )
                self._conn.commit()
        return probe_result

    # --- Model Roles & Inference Router ---

    def get_model_roles(self) -> dict[str, Any]:
        with self._lock:
            version_row = self._conn.execute("SELECT value FROM meta_state WHERE key = 'roles_version'").fetchone()
            version = int(version_row["value"]) if version_row else 0
            rows = self._conn.execute("SELECT * FROM model_roles").fetchall()
            roles: dict[str, Any] = {}
            for row in rows:
                rid = row["role_id"]
                labels = MODEL_ROLE_LABELS.get(rid, {})
                roles[rid] = {
                    "role_id": rid,
                    "zh_label": labels.get("zh", rid),
                    "en_label": labels.get("en", rid),
                    "zh_desc": labels.get("zh_desc", ""),
                    "en_desc": labels.get("en_desc", ""),
                    "provider_id": row["provider_id"],
                    "model_id": row["model_id"],
                    "fallback_provider_id": row["fallback_provider_id"],
                    "fallback_model_id": row["fallback_model_id"],
                    "reasoning_effort": row["reasoning_effort"] or "medium",
                    "updated_at": row["updated_at"],
                }
        return {"version": version, "roles": roles}

    def update_model_roles(self, changes: Mapping[str, Any], *, expected_version: int | None = None) -> dict[str, Any]:
        if not isinstance(changes, Mapping) or not changes:
            raise ProvidersStoreError(400, "INVALID_INPUT", "Role changes object is required")
        for rid in changes.keys():
            if rid not in MODEL_ROLE_IDS:
                raise ProvidersStoreError(400, "INVALID_ROLE_ID", f"Unknown model role: {rid}")

        with self._lock:
            version_row = self._conn.execute("SELECT value FROM meta_state WHERE key = 'roles_version'").fetchone()
            current_version = int(version_row["value"]) if version_row else 0
            if expected_version is not None:
                if type(expected_version) is not int or expected_version < 0:
                    raise ProvidersStoreError(400, "INVALID_INPUT", "expected_version must be a nonnegative integer")
                if expected_version != current_version:
                    raise ProvidersStoreError(
                        409,
                        "VERSION_CONFLICT",
                        "Model role configuration changed; reload before saving",
                        self.get_model_roles(),
                    )

            now = _utc_now_iso()
            for rid, cfg in changes.items():
                if not isinstance(cfg, Mapping):
                    raise ProvidersStoreError(400, "INVALID_INPUT", f"Role {rid} config must be an object")
                provider_id = str(cfg.get("provider_id") or "").strip().lower()
                model_id = str(cfg.get("model_id") or "").strip()
                if not provider_id or not _SAFE_PROVIDER_ID_RE.fullmatch(provider_id):
                    raise ProvidersStoreError(400, "INVALID_PROVIDER_ID", f"Invalid provider_id for role {rid}")
                if not model_id or len(model_id) > 160:
                    raise ProvidersStoreError(400, "INVALID_MODEL_ID", f"Invalid model_id for role {rid}")
                fb_prov = cfg.get("fallback_provider_id")
                fb_mod = cfg.get("fallback_model_id")
                default_effort = "high" if (provider_id == "openai-codex" and model_id == "gpt-6.2-sol") else "medium"
                effort = _normalize_reasoning_effort(cfg.get("reasoning_effort"), default=default_effort)
                self._conn.execute(
                    """
                    UPDATE model_roles
                    SET provider_id = ?, model_id = ?,
                        fallback_provider_id = ?, fallback_model_id = ?,
                        reasoning_effort = ?, updated_at = ?
                    WHERE role_id = ?
                    """,
                    (
                        provider_id,
                        model_id,
                        str(fb_prov).strip().lower() if isinstance(fb_prov, str) and fb_prov.strip() else None,
                        str(fb_mod).strip() if isinstance(fb_mod, str) and fb_mod.strip() else None,
                        effort,
                        now,
                        rid,
                    ),
                )
            new_version = current_version + 1
            self._conn.execute("UPDATE meta_state SET value = ? WHERE key = 'roles_version'", (str(new_version),))
            self._conn.commit()
        return self.get_model_roles()

    def _resolve_single_provider(self, provider_id: str, model_id: str, codex_state: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM connected_providers WHERE provider_id = ? AND connected = 1",
                (provider_id,),
            ).fetchone()
        if row is None:
            return None
        pub = self._row_to_public_provider(row, codex_state=codex_state)
        if not pub["ready"]:
            return None
        return {
            "provider_id": pub["provider_id"],
            "model_id": model_id or pub["default_model"],
            "protocol": pub["protocol"],
            "base_url": pub["base_url"],
            "auth_source": pub["auth_source"],
            "credential_configured": pub["credential_configured"],
            "credential_hint": pub["credential_hint"],
            "_key_file_path": row["key_file_path"],
        }

    def resolve_route(self, role_id: str, *, allow_fallback: bool = True) -> dict[str, Any]:
        rid = str(role_id or "coordinator").strip().lower()
        if rid not in MODEL_ROLE_IDS:
            raise ProvidersStoreError(400, "INVALID_ROLE_ID", f"Unknown model role: {rid}")
        codex_state = self.codex.inspect()
        with self._lock:
            role = self._conn.execute("SELECT * FROM model_roles WHERE role_id = ?", (rid,)).fetchone()
        if role is None:
            raise ProvidersStoreError(404, "ROLE_NOT_FOUND", f"Role {rid} is not configured")

        primary = self._resolve_single_provider(role["provider_id"], role["model_id"], codex_state)
        if primary is not None:
            primary.pop("_key_file_path", None)
            return {
                "role_id": rid,
                **primary,
                "reasoning_effort": role["reasoning_effort"] or "medium",
                "used_fallback": False,
                "fallback_reason": None,
                "privacy_gateway_eligible": True,
                "resolved_at": _utc_now_iso(),
            }

        if allow_fallback and role["fallback_provider_id"]:
            fb = self._resolve_single_provider(
                role["fallback_provider_id"],
                role["fallback_model_id"] or "",
                codex_state,
            )
            if fb is not None:
                fb.pop("_key_file_path", None)
                return {
                    "role_id": rid,
                    **fb,
                    "reasoning_effort": role["reasoning_effort"] or "medium",
                    "used_fallback": True,
                    "fallback_reason": f"primary_provider_not_ready:{role['provider_id']}",
                    "privacy_gateway_eligible": True,
                    "resolved_at": _utc_now_iso(),
                }

        raise ProvidersStoreError(
            409,
            "PROVIDER_NOT_READY",
            f"Assigned provider '{role['provider_id']}' for role '{rid}' is not connected or ready",
            {"role_id": rid, "provider_id": role["provider_id"], "model_id": role["model_id"]},
        )

    def dispatch_test_completion(self, role_id: str, prompt: str, *, allow_fallback: bool = True) -> dict[str, Any]:
        """Actually dispatch a test completion against the resolved route (local/custom/BYOK HTTP)."""
        if not isinstance(prompt, str) or not prompt.strip():
            raise ProvidersStoreError(400, "INVALID_INPUT", "prompt is required")
        rid = str(role_id or "coordinator").strip().lower()
        route = self.resolve_route(rid, allow_fallback=allow_fallback)
        with self._lock:
            row = self._conn.execute(
                "SELECT key_file_path FROM connected_providers WHERE provider_id = ?",
                (route["provider_id"],),
            ).fetchone()
        secret = self._read_secret_file_internal(row["key_file_path"] if row else None)
        headers: dict[str, str] = {}
        if secret:
            if route["protocol"] == "anthropic_messages":
                headers["x-api-key"] = secret
                headers["anthropic-version"] = "2023-06-01"
            elif route["protocol"] == "gemini_generate":
                headers["x-goog-api-key"] = secret
            else:
                headers["Authorization"] = f"Bearer {secret}"

        base = route["base_url"].rstrip("/")
        dispatch_timeout = 10.0
        if route["protocol"] == "anthropic_messages":
            endpoint = f"{base}/v1/messages" if not base.endswith("/v1") else f"{base}/messages"
            payload = {
                "model": route["model_id"],
                "max_tokens": 64,
                "messages": [{"role": "user", "content": prompt.strip()}],
            }
        elif route["protocol"] == "gemini_generate":
            model_name = route["model_id"]
            if model_name.startswith("models/"):
                model_name = model_name[len("models/"):]
            endpoint = f"{base}/models/{model_name}:generateContent"
            payload = {
                "contents": [{"parts": [{"text": prompt.strip()}]}],
                "generationConfig": {"maxOutputTokens": 64},
            }
        elif route["protocol"] == "codex_responses":
            access_tok = secret
            account_id: str | None = None
            if access_tok is None:
                access_tok, account_id = self.codex.read_runtime_credentials()
            if not access_tok:
                raise ProvidersStoreError(409, "PROVIDER_NOT_READY", "Codex OAuth credential is unavailable")
            headers["Authorization"] = f"Bearer {access_tok}"
            headers["Accept"] = "text/event-stream"
            if account_id:
                headers["chatgpt-account-id"] = account_id
            endpoint = base if base.endswith("/responses") else f"{base}/responses"
            payload = {
                "model": route["model_id"],
                "instructions": "You are Mimi, a helpful assistant. Reply concisely.",
                "input": [{"role": "user", "content": prompt.strip()}],
                "reasoning": {"effort": route.get("reasoning_effort") or "high"},
                "store": False,
                "stream": True,
            }
            dispatch_timeout = 45.0
        elif route["protocol"] == "openai_responses":
            endpoint = f"{base}/responses"
            payload = {
                "model": route["model_id"],
                "input": prompt.strip(),
            }
        else:
            endpoint = f"{base}/chat/completions"
            payload = {
                "model": route["model_id"],
                "messages": [{"role": "user", "content": prompt.strip()}],
                "max_tokens": 64,
            }

        status_code, resp_body = self._http_post(endpoint, headers, payload, dispatch_timeout)
        verified_at = _utc_now_iso()
        if not (200 <= status_code < 300):
            err_msg = ""
            if isinstance(resp_body, dict):
                err_obj = resp_body.get("error")
                if isinstance(err_obj, dict) and isinstance(err_obj.get("message"), str):
                    err_msg = err_obj["message"].strip()[:200]
                elif isinstance(err_obj, str):
                    err_msg = err_obj.strip()[:200]
                elif isinstance(resp_body.get("detail"), str):
                    err_msg = resp_body["detail"].strip()[:200]
            fail_record = {
                "ok": False,
                "model_id": route["model_id"],
                "http_status": status_code,
                "error_detail": err_msg or None,
                "checked_at": verified_at,
            }
            with self._lock:
                self._conn.execute(
                    "UPDATE connected_providers SET last_inference_json = ? WHERE provider_id = ?",
                    (json.dumps(fail_record, ensure_ascii=False), route["provider_id"]),
                )
                self._conn.commit()
            raise ProvidersStoreError(
                502,
                "UPSTREAM_ERROR",
                f"Provider {route['provider_id']} returned HTTP {status_code}" + (f": {err_msg}" if err_msg else ""),
                {"http_status": status_code, "error_detail": err_msg or None, "route": route},
            )
        ok_record = {
            "ok": True,
            "model_id": route["model_id"],
            "http_status": status_code,
            "verified_at": verified_at,
        }
        with self._lock:
            self._conn.execute(
                "UPDATE connected_providers SET inference_verified_at = ?, last_inference_json = ? WHERE provider_id = ?",
                (verified_at, json.dumps(ok_record, ensure_ascii=False), route["provider_id"]),
            )
            self._conn.commit()
        return {
            "ok": True,
            "readiness_stage": "inference_verified",
            "inference_verified_at": verified_at,
            "route": route,
            "endpoint": endpoint,
            "http_status": status_code,
            "response": resp_body,
        }
