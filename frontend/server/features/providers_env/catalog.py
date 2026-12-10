"""Hermes Desktop Providers catalog, Codex auth inspector, and Settings IA schema."""
from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
from typing import Any, Callable, Mapping, Sequence


PROVIDER_GROUPS: tuple[dict[str, str], ...] = (
    {"id": "connected", "zh": "已连接", "en": "Connected"},
    {"id": "subscriptions", "zh": "订阅与账号", "en": "Subscriptions & Accounts"},
    {"id": "api_providers", "zh": "API 供应商", "en": "API Providers"},
    {"id": "custom_local", "zh": "自定义与本地", "en": "Custom & Local"},
)

SETTINGS_IA_SECTIONS: tuple[dict[str, Any], ...] = (
    {
        "id": "account",
        "zh": "账户",
        "en": "Account",
        "identity_layer": "mimi_account",
        "optional": True,
        "sub_items": ["mimi_account", "device_binding", "account_deletion"],
    },
    {
        "id": "providers",
        "zh": "模型供应商",
        "en": "Model Providers",
        "identity_layer": "model_providers",
        "optional": False,
        "sub_items": ["connected", "subscriptions", "api_providers", "custom_local"],
    },
    {
        "id": "model_roles",
        "zh": "模型配置",
        "en": "Model Roles",
        "identity_layer": "model_providers",
        "optional": False,
        "sub_items": ["coordinator", "auxiliary", "worker"],
    },
    {
        "id": "environments",
        "zh": "执行环境",
        "en": "Execution Environments",
        "identity_layer": "execution_environments",
        "optional": False,
        "sub_items": ["local", "cloud_pc", "paired_devices"],
    },
    {
        "id": "privacy_security",
        "zh": "隐私与安全",
        "en": "Privacy & Security",
        "identity_layer": "shared",
        "optional": False,
        "sub_items": ["privacy_gateway", "data_permissions", "confidential_status"],
    },
    {
        "id": "appearance",
        "zh": "外观",
        "en": "Appearance",
        "identity_layer": "shared",
        "optional": False,
        "sub_items": ["theme", "color", "animation", "personalization_slot"],
    },
    {
        "id": "official_services",
        "zh": "官方服务",
        "en": "Official Services",
        "identity_layer": "mimi_account",
        "optional": True,
        "sub_items": ["official_token", "usage", "balance", "billing"],
    },
    {
        "id": "updates",
        "zh": "软件更新",
        "en": "Software Updates",
        "identity_layer": "shared",
        "optional": False,
        "sub_items": ["version", "update", "rollback"],
    },
)

HERMES_PROVIDER_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "provider_id": "openai-codex",
        "group": "subscriptions",
        "brand_icon": "openai",
        "zh_name": "Codex / ChatGPT 订阅",
        "en_name": "Codex / ChatGPT Subscription",
        "auth_kind": "codex_cli_oauth",
        "protocol": "codex_responses",
        "default_base_url": "https://chatgpt.com/backend-api/codex/responses",
        "default_model": "gpt-6.2-sol",
        "models": [
            "gpt-6.2-sol",
            "gpt-6.2-astra",
            "gpt-6.1-terra",
            "gpt-6-sol",
            "gpt-5.3-codex",
            "gpt-5.2-codex",
            "gpt-5.1-codex-mini",
            "gpt-5",
        ],
        "supports_probe": True,
        "requires_api_key": False,
    },
    {
        "provider_id": "google-ai-ultra",
        "group": "subscriptions",
        "brand_icon": "gemini",
        "zh_name": "Google AI Ultra（订阅预留）",
        "en_name": "Google AI Ultra (Reserved)",
        "auth_kind": "google_oauth_pkce_dpop",
        "protocol": "gemini_interactions",
        "default_base_url": "https://generativelanguage.googleapis.com",
        "default_model": "gemini-3.1-pro",
        "models": ["gemini-3.1-pro", "gemini-2.5-pro"],
        "supports_probe": False,
        "requires_api_key": False,
        "reserved": True,
    },
    {
        "provider_id": "openai",
        "group": "api_providers",
        "brand_icon": "openai",
        "zh_name": "OpenAI API",
        "en_name": "OpenAI API",
        "auth_kind": "api_key",
        "protocol": "openai_responses",
        "default_base_url": "https://api.openai.com/v1",
        "default_model": "gpt-5",
        "models": ["gpt-5", "gpt-5-mini", "gpt-4.1", "o3"],
        "supports_probe": True,
        "requires_api_key": True,
    },
    {
        "provider_id": "anthropic",
        "group": "api_providers",
        "brand_icon": "anthropic",
        "zh_name": "Anthropic API",
        "en_name": "Anthropic API",
        "auth_kind": "api_key",
        "protocol": "anthropic_messages",
        "default_base_url": "https://api.anthropic.com",
        "default_model": "claude-sonnet-4-5",
        "models": ["claude-sonnet-4-5", "claude-opus-4-1", "claude-haiku-3-5"],
        "supports_probe": True,
        "requires_api_key": True,
    },
    {
        "provider_id": "deepseek",
        "group": "api_providers",
        "brand_icon": "deepseek",
        "zh_name": "DeepSeek API",
        "en_name": "DeepSeek API",
        "auth_kind": "api_key",
        "protocol": "openai_chat",
        "default_base_url": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "models": ["deepseek-chat", "deepseek-reasoner", "deepseek-flash"],
        "supports_probe": True,
        "requires_api_key": True,
    },
    {
        "provider_id": "openrouter",
        "group": "api_providers",
        "brand_icon": "openrouter",
        "zh_name": "OpenRouter",
        "en_name": "OpenRouter",
        "auth_kind": "api_key",
        "protocol": "openai_chat",
        "default_base_url": "https://openrouter.ai/api/v1",
        "default_model": "openai/gpt-5",
        "models": ["openai/gpt-5", "anthropic/claude-sonnet-4.5", "deepseek/deepseek-r1"],
        "supports_probe": True,
        "requires_api_key": True,
    },
    {
        "provider_id": "google",
        "group": "api_providers",
        "brand_icon": "gemini",
        "zh_name": "Google Gemini API",
        "en_name": "Google Gemini API",
        "auth_kind": "api_key",
        "protocol": "gemini_generate",
        "default_base_url": "https://generativelanguage.googleapis.com/v1beta",
        "default_model": "gemini-2.5-pro",
        "models": ["gemini-2.5-pro", "gemini-2.5-flash"],
        "supports_probe": True,
        "requires_api_key": True,
    },
    {
        "provider_id": "qwen",
        "group": "api_providers",
        "brand_icon": "qwen",
        "zh_name": "通义千问 / 百炼",
        "en_name": "Qwen / Bailian",
        "auth_kind": "api_key",
        "protocol": "openai_chat",
        "default_base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-max",
        "models": ["qwen-max", "qwen-plus", "qwen-coder-plus"],
        "supports_probe": True,
        "requires_api_key": True,
    },
    {
        "provider_id": "kimi",
        "group": "api_providers",
        "brand_icon": "kimi",
        "zh_name": "Kimi / Moonshot",
        "en_name": "Kimi / Moonshot",
        "auth_kind": "api_key",
        "protocol": "openai_chat",
        "default_base_url": "https://api.moonshot.cn/v1",
        "default_model": "kimi-k2",
        "models": ["kimi-k2", "moonshot-v1-128k"],
        "supports_probe": True,
        "requires_api_key": True,
    },
    {
        "provider_id": "custom",
        "group": "custom_local",
        "brand_icon": "generic",
        "zh_name": "自定义端点",
        "en_name": "Custom Endpoint",
        "auth_kind": "custom_endpoint",
        "protocol": "openai_chat",
        "default_base_url": "",
        "default_model": "",
        "models": [],
        "supports_probe": True,
        "requires_api_key": False,
    },
    {
        "provider_id": "ollama",
        "group": "custom_local",
        "brand_icon": "ollama",
        "zh_name": "Ollama 本地模型",
        "en_name": "Ollama (Local)",
        "auth_kind": "local_no_auth",
        "protocol": "openai_chat",
        "default_base_url": "http://127.0.0.1:11434/v1",
        "default_model": "qwen2.5:14b",
        "models": ["qwen2.5:14b", "llama3.3:70b", "deepseek-r1:14b"],
        "supports_probe": True,
        "requires_api_key": False,
    },
    {
        "provider_id": "lmstudio",
        "group": "custom_local",
        "brand_icon": "lmstudio",
        "zh_name": "LM Studio 本地模型",
        "en_name": "LM Studio (Local)",
        "auth_kind": "local_no_auth",
        "protocol": "openai_chat",
        "default_base_url": "http://127.0.0.1:1234/v1",
        "default_model": "local-model",
        "models": ["local-model"],
        "supports_probe": True,
        "requires_api_key": False,
    },
)

CATALOG_BY_ID: Mapping[str, dict[str, Any]] = {
    item["provider_id"]: item for item in HERMES_PROVIDER_CATALOG
}


def _decode_jwt_claims_nonsecret(token: str) -> dict[str, Any]:
    """Extract non-secret payload claims (exp, email, plan) without returning raw token."""
    if not isinstance(token, str) or token.count(".") < 2:
        return {}
    try:
        payload_b64 = token.split(".")[1]
        padded = payload_b64 + "=" * (-len(payload_b64) % 4)
        decoded = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8"))
        return decoded if isinstance(decoded, dict) else {}
    except Exception:
        return {}


def _mask_email(value: str | None) -> str | None:
    if not isinstance(value, str) or "@" not in value:
        return None
    local, domain = value.split("@", 1)
    if len(local) <= 2:
        masked_local = local[:1] + "***"
    else:
        masked_local = local[:2] + "***"
    return f"{masked_local}@{domain}"


def _mask_identifier(value: str | None) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    clean = value.strip()
    if len(clean) <= 6:
        return clean[:2] + "••••"
    return clean[:4] + "••••" + clean[-4:]


CommandRunner = Callable[..., subprocess.CompletedProcess[str]]


def _default_cli_runner(argv: Sequence[str], *, timeout: float = 5.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(argv),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


@dataclass
class CodexAuthInspector:
    """Safely inspect Codex subscription / CLI login state without leaking raw tokens."""

    auth_path: Path | None = None
    cli_binary: str | None = None
    cli_runner: CommandRunner = _default_cli_runner

    def resolve_auth_path(self) -> Path:
        if self.auth_path is not None:
            return Path(self.auth_path).expanduser()
        codex_home = os.environ.get("CODEX_HOME")
        if codex_home:
            return Path(codex_home).expanduser() / "auth.json"
        return Path.home() / ".codex" / "auth.json"

    def read_runtime_credentials(self) -> tuple[str | None, str | None]:
        """Read Codex OAuth access token and chatgpt_account_id in-memory only."""
        path = self.resolve_auth_path()
        if not path.is_file():
            return None, None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            return None, None
        if not isinstance(raw, dict):
            return None, None
        tokens = raw.get("tokens") if isinstance(raw.get("tokens"), dict) else raw
        access_tok = tokens.get("access_token") if isinstance(tokens, dict) else None
        if not (isinstance(access_tok, str) and access_tok.strip()):
            api_key = raw.get("OPENAI_API_KEY")
            access_tok = api_key if isinstance(api_key, str) and api_key.strip() else None
        else:
            access_tok = access_tok.strip()
        id_tok = tokens.get("id_token") if isinstance(tokens, dict) else None
        claims = _decode_jwt_claims_nonsecret(access_tok or "")
        id_claims = _decode_jwt_claims_nonsecret(id_tok or "")
        auth_claims = claims.get("https://api.openai.com/auth")
        if not isinstance(auth_claims, dict):
            auth_claims = id_claims.get("https://api.openai.com/auth")
        if not isinstance(auth_claims, dict):
            auth_claims = {}
        account_id = (
            tokens.get("account_id") if isinstance(tokens, dict) else None
        ) or auth_claims.get("chatgpt_account_id")
        clean_account = str(account_id).strip() if isinstance(account_id, str) and account_id.strip() else None
        return access_tok, clean_account

    def inspect(self, *, probe_cli: bool = False) -> dict[str, Any]:
        """Return sanitized Codex auth readiness metadata (never raw tokens)."""
        path = self.resolve_auth_path()
        cli_bin = self.cli_binary or shutil.which("codex")
        cli_status = None
        if probe_cli and cli_bin:
            try:
                proc = self.cli_runner([cli_bin, "login", "status"], timeout=4.0)
                cli_status = {
                    "available": True,
                    "returncode": int(proc.returncode),
                    "logged_in": proc.returncode == 0,
                }
            except Exception:
                cli_status = {"available": True, "returncode": 127, "logged_in": False}

        if not path.is_file():
            return {
                "detected": bool(cli_status and cli_status.get("logged_in")),
                "ready": bool(cli_status and cli_status.get("logged_in")),
                "auth_source": "codex_cli_status" if (cli_status and cli_status.get("logged_in")) else "none",
                "auth_file_present": False,
                "cli_available": bool(cli_bin),
                "cli_status": cli_status,
                "expired": False,
                "expires_at": None,
                "plan_type": None,
                "email_masked": None,
                "account_id_masked": None,
            }

        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            return {
                "detected": False,
                "ready": False,
                "auth_source": "codex_auth_invalid",
                "auth_file_present": True,
                "cli_available": bool(cli_bin),
                "cli_status": cli_status,
                "expired": False,
                "expires_at": None,
                "plan_type": None,
                "email_masked": None,
                "account_id_masked": None,
            }

        if not isinstance(raw, dict):
            raw = {}

        tokens = raw.get("tokens") if isinstance(raw.get("tokens"), dict) else raw
        access_tok = tokens.get("access_token") if isinstance(tokens, dict) else None
        refresh_tok = tokens.get("refresh_token") if isinstance(tokens, dict) else None
        id_tok = tokens.get("id_token") if isinstance(tokens, dict) else None
        has_api_key = bool(isinstance(raw.get("OPENAI_API_KEY"), str) and raw["OPENAI_API_KEY"].strip())

        claims = _decode_jwt_claims_nonsecret(access_tok or "")
        id_claims = _decode_jwt_claims_nonsecret(id_tok or "")
        auth_claims = claims.get("https://api.openai.com/auth")
        if not isinstance(auth_claims, dict):
            auth_claims = id_claims.get("https://api.openai.com/auth")
        if not isinstance(auth_claims, dict):
            auth_claims = {}

        exp = claims.get("exp") or id_claims.get("exp")
        now = time.time()
        expired = bool(isinstance(exp, (int, float)) and exp <= now and not refresh_tok)
        expires_at = (
            datetime.fromtimestamp(float(exp), tz=timezone.utc).isoformat().replace("+00:00", "Z")
            if isinstance(exp, (int, float))
            else None
        )

        email = (
            id_claims.get("email")
            or claims.get("email")
            or (raw.get("email") if isinstance(raw.get("email"), str) else None)
        )
        account_id = (
            tokens.get("account_id") if isinstance(tokens, dict) else None
        ) or auth_claims.get("chatgpt_account_id")
        plan_type = auth_claims.get("chatgpt_plan_type") or raw.get("auth_mode")
        has_oauth = bool(isinstance(access_tok, str) and access_tok.strip()) or bool(
            isinstance(refresh_tok, str) and refresh_tok.strip()
        )
        ready = (has_oauth and not expired) or has_api_key or bool(cli_status and cli_status.get("logged_in"))

        return {
            "detected": bool(has_oauth or has_api_key or (cli_status and cli_status.get("logged_in"))),
            "ready": ready,
            "auth_source": "codex_auth_json" if (has_oauth or has_api_key) else (
                "codex_cli_status" if (cli_status and cli_status.get("logged_in")) else "none"
            ),
            "auth_file_present": True,
            "cli_available": bool(cli_bin),
            "cli_status": cli_status,
            "auth_mode": str(raw.get("auth_mode") or ("chatgpt" if has_oauth else "api_key")),
            "has_refresh_token": bool(isinstance(refresh_tok, str) and refresh_tok.strip()),
            "expired": expired,
            "expires_at": expires_at,
            "plan_type": str(plan_type) if plan_type else None,
            "email_masked": _mask_email(email),
            "account_id_masked": _mask_identifier(str(account_id) if account_id else None),
        }


def load_hermes_catalog_overlay(hermes_home: Path | None = None) -> dict[str, Any]:
    """Read non-secret provider/model hints from ~/.hermes if present (never reads raw .env keys)."""
    home = Path(hermes_home).expanduser() if hermes_home is not None else (Path.home() / ".hermes")
    overlay: dict[str, Any] = {
        "hermes_home_present": home.is_dir(),
        "discovered_models": [],
        "custom_providers": [],
    }
    if not home.is_dir():
        return overlay
    cache_catalog = home / "cache" / "providers.json"
    if cache_catalog.is_file():
        try:
            data = json.loads(cache_catalog.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                models = data.get("models")
                if isinstance(models, list):
                    overlay["discovered_models"] = [str(m) for m in models[:50] if isinstance(m, str)]
                custom = data.get("custom_providers")
                if isinstance(custom, list):
                    for item in custom[:20]:
                        if isinstance(item, dict) and isinstance(item.get("provider_id"), str):
                            overlay["custom_providers"].append({
                                "provider_id": item["provider_id"][:64],
                                "name": str(item.get("name") or item["provider_id"])[:80],
                                "protocol": str(item.get("protocol") or "openai_chat")[:32],
                            })
        except Exception:
            pass
    return overlay
