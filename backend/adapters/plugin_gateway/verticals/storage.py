"""Canonical durable JSON persistence under `PluginStoreLayout.domain_dir_for(plugin_id)`.

Strict V17P invariants:
- Zero shadow SQLite databases (enforced via `assert_no_second_sqlite_db`).
- Zero second global schedulers.
- Strict path containment inside `<state_root>/plugins/domain/<plugin_id>/`.
- Atomic write-temp-fsync-replace so crashes/interrupts never leave half-written JSON.
- Secret redaction before persistence (raw tokens/secrets are never persisted to domain files).
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any

from adapters.plugin_gateway.contracts import (
    PluginContractError,
    PluginStoreLayout,
    assert_no_second_sqlite_db,
    has_path_traversal,
    redact_secrets,
    validate_plugin_id,
)

SAFE_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def compute_material_fingerprint(sources: Sequence[Mapping[str, Any]]) -> str:
    """Compute a deterministic `sha256:<hex>` fingerprint over authorized source file hashes."""
    normalized = sorted(
        (
            {
                "source_id": str(item.get("source_id") or ""),
                "name": str(item.get("name") or ""),
                "sha256": str(item.get("sha256") or ""),
            }
            for item in sources
        ),
        key=lambda e: (e["source_id"], e["name"], e["sha256"]),
    )
    return f"sha256:{sha256_bytes(canonical_json_bytes(normalized))}"


def validate_safe_key(value: str, path: str = "$.key") -> str:
    if not isinstance(value, str) or not value.strip():
        raise PluginContractError("E_BAD_MANIFEST", "Storage key must be a non-empty string", path=path)
    if (
        has_path_traversal(value)
        or "/" in value
        or "\\" in value
        or value in (".", "..")
        or SAFE_KEY_RE.fullmatch(value) is None
    ):
        raise PluginContractError(
            "E_BAD_MANIFEST",
            f"Storage key {value!r} contains forbidden characters or path traversal",
            path=path,
        )
    assert_no_second_sqlite_db(value, path)
    return value


class DomainStateStore:
    """Durable atomic JSON store strictly scoped to `PluginStoreLayout.domain_dir_for(plugin_id)`."""

    def __init__(self, state_root: str | Path, plugin_id: str) -> None:
        resolved_root = Path(os.path.realpath(str(state_root)))
        self.layout = PluginStoreLayout(resolved_root)
        self.plugin_id = validate_plugin_id(plugin_id, "$.plugin_id")
        self.root_dir = self.layout.domain_dir_for(self.plugin_id)
        self.root_dir.mkdir(parents=True, exist_ok=True)

    def resolve_path(self, *segments: str) -> Path:
        if not segments:
            raise PluginContractError("E_BAD_MANIFEST", "At least one path segment is required", path="$.path")
        safe_parts = [validate_safe_key(seg, f"$.path[{idx}]") for idx, seg in enumerate(segments)]
        candidate = self.layout.resolve_contained_path("domain", self.plugin_id, *safe_parts)
        assert_no_second_sqlite_db(str(candidate), "$.path")
        return candidate

    def ensure_subdir(self, *segments: str) -> Path:
        target = self.resolve_path(*segments)
        target.mkdir(parents=True, exist_ok=True)
        return target

    def write_json(self, payload: Mapping[str, Any], *segments: str) -> tuple[Path, str]:
        target = self.resolve_path(*segments)
        if not target.name.endswith(".json"):
            raise PluginContractError(
                "E_BAD_MANIFEST",
                "Domain state files must use .json extension",
                path="$.path",
            )
        assert_no_second_sqlite_db(str(target), "$.path")
        target.parent.mkdir(parents=True, exist_ok=True)

        sanitized = redact_secrets(dict(payload))
        encoded = json.dumps(
            sanitized,
            indent=2,
            sort_keys=True,
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
        digest = sha256_bytes(encoded)

        fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=str(target.parent))
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(encoded)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, target)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        return target, f"sha256:{digest}"

    def read_json(self, *segments: str) -> dict[str, Any] | None:
        target = self.resolve_path(*segments)
        if not target.is_file():
            return None
        raw = target.read_text(encoding="utf-8")
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise PluginContractError("E_BAD_MANIFEST", f"Expected JSON object in {target.name}")
        return parsed

    def exists(self, *segments: str) -> bool:
        return self.resolve_path(*segments).is_file()

    def list_json_keys(self, *subdir_segments: str) -> list[str]:
        target_dir = self.resolve_path(*subdir_segments) if subdir_segments else self.root_dir
        if not target_dir.is_dir():
            return []
        keys: list[str] = []
        for child in sorted(target_dir.iterdir()):
            if child.is_file() and child.name.endswith(".json") and not child.name.startswith(".tmp-"):
                keys.append(child.stem)
        return keys
