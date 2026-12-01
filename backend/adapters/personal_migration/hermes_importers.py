"""Hermes Agent Importers adapter for VNext18 Personal Migration (MIT, Nous Research).

Adapts upstream `NousResearch/hermes-official-plugins/agent-importers` (v1.2.3)
into V17M's read-only, allowed-root-bounded, zero-secret migration pipeline for:
- `openclaw` (~/.openclaw, ~/.clawdbot, ~/.moltbot)
- `claude-code` (~/.claude + sibling .claude.json)
- `codex` (~/.codex)
- `cursor` (~/.cursor + rules/*.{md,mdc})
- `grok-bot` (grok-bot-export*.json/.md/.txt or inline export text)

Plus credential-excluding incremental sync digests (`sync.py` protocol) stored in
V17M's single state store (no second database).
"""
from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
import hashlib
import json
import os
from pathlib import Path
import re
import tomllib
from typing import Any

from .models import (
    MigrationItem,
    PersonalMigrationError,
    SymlinkEscapeError,
    build_migrated_plugin_id,
    canonical_json_sha256,
    has_raw_secret,
    is_secret_field_name,
    scrub_config_object,
    scrub_inline_secrets,
    slugify_plugin_segment,
)
from .scanner import (
    canonicalize_allowed_roots,
    safe_read_text_readonly,
    validate_path_within_roots,
)

HERMES_IMPORTER_SOURCES = ("openclaw", "claude-code", "codex", "cursor", "grok-bot")

_SOURCE_ALIASES = {
    "openclaw": "openclaw",
    "clawdbot": "openclaw",
    "moltbot": "openclaw",
    "claude-code": "claude-code",
    "claude_code": "claude-code",
    "claude": "claude-code",
    "codex": "codex",
    "cursor": "cursor",
    "grok-bot": "grok-bot",
    "grok_bot": "grok-bot",
    "grokbot": "grok-bot",
}

_FRONTMATTER_RE = re.compile(r"\A---[ \t]*\r?\n.*?\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
_BASH_RULE_RE = re.compile(r"^Bash\((?P<inner>.*)\)$")
_FENCE_RE = re.compile(r"```(?:json)?\s*\n(.*?)\n```", re.DOTALL)
_SMART_QUOTES = str.maketrans({"\u201c": '"', "\u201d": '"', "\u2018": "'", "\u2019": "'"})
_GROK_SECRET_VALUE_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|xox[abprs]-[A-Za-z0-9-]{10,}|gh[pousr]_[A-Za-z0-9]{20,}|"
    r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})|"
    r"(?i:bearer\s+[A-Za-z0-9._~+/-]{20,})"
)

# Credential stores never read and never included in incremental sync digests.
CREDENTIAL_FILENAMES = frozenset({
    ".credentials.json",
    "auth.json",
    "credentials.json",
    ".env",
})


def normalize_hermes_source(source_type: str) -> str:
    key = str(source_type or "").strip().lower()
    canonical = _SOURCE_ALIASES.get(key)
    if canonical is None:
        raise PersonalMigrationError(
            "E_UNSUPPORTED",
            f"Unsupported Hermes importer source {source_type!r}; expected one of {HERMES_IMPORTER_SOURCES}",
        )
    return canonical


def strip_frontmatter(text: str) -> str:
    """Drop leading YAML frontmatter block (used by Cursor .mdc rules)."""
    return _FRONTMATTER_RE.sub("", text or "", count=1)


def _normalize_entry_text(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).lower()


def extract_markdown_entries(text: str) -> list[str]:
    """Split markdown into memory entries with heading context prefixes (skipping code blocks/tables)."""
    entries: list[str] = []
    headings: list[str] = []
    paragraph_lines: list[str] = []

    def add_entry(content: str) -> None:
        prefix = " > ".join(
            h for h in headings
            if h and not re.search(r"\b(MEMORY|USER|SOUL|AGENTS|TOOLS|IDENTITY|CLAUDE)\.md\b", h, re.IGNORECASE)
        )
        raw_entry = f"{prefix}: {content}" if prefix else content
        clean = scrub_inline_secrets(raw_entry).strip()
        if clean:
            entries.append(clean)

    def flush_paragraph() -> None:
        block = " ".join(line.strip() for line in paragraph_lines).strip()
        paragraph_lines.clear()
        if block:
            add_entry(block)

    in_code_block = False
    for raw_line in (text or "").splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()
        if stripped.startswith("```"):
            in_code_block = not in_code_block
            flush_paragraph()
            continue
        if in_code_block:
            continue
        heading_match = re.match(r"^(#{1,6})\s+(.*\S)\s*$", stripped)
        if heading_match:
            flush_paragraph()
            headings[len(heading_match.group(1)) - 1:] = [heading_match.group(2).strip()]
            continue
        bullet_match = re.match(r"^\s*(?:[-*]|\d+\.)\s+(.*\S)\s*$", line)
        if bullet_match:
            flush_paragraph()
            add_entry(bullet_match.group(1).strip())
            continue
        if not stripped or (stripped.startswith("|") and stripped.endswith("|")):
            flush_paragraph()
            continue
        paragraph_lines.append(stripped)

    flush_paragraph()
    deduped: list[str] = []
    seen: set[str] = set()
    for entry in entries:
        norm = _normalize_entry_text(entry)
        if norm and norm not in seen:
            seen.add(norm)
            deduped.append(entry)
    return deduped


def claude_rule_to_command_pattern(rule: str) -> str | None:
    """Translate `Bash(npm run test:*)` -> `npm run test*`."""
    m = _BASH_RULE_RE.match((rule or "").strip())
    inner = m.group("inner").strip() if m else ""
    if not inner:
        return None
    return inner[:-2] + "*" if inner.endswith(":*") else inner


def classify_memory_layer(text: str, *, source_kind: str = "memory") -> str:
    """Classify an imported memory/instruction entry into Mimi's 4-layer memory hierarchy.

    Layers:
    - `layer_a_source`: Provenance & source artifact/user identity facts (`USER.md`, `SOUL.md`, origin refs)
    - `layer_b_reading_record`: Extracted observations/excerpts/reading or session records
    - `layer_c_derived_knowledge`: Recurring rules, preferences, project conventions (`CLAUDE.md`, `AGENTS.md`, `rules/*.mdc`, `MEMORY.md`)
    - `layer_d_published_skill`: Actionable workflow/trigger procedures & skill candidates
    """
    lower = (text or "").lower()
    if source_kind in ("skill_candidate", "published_skill", "workflow"):
        return "layer_d_published_skill"
    if source_kind in ("user_fact", "soul", "user_profile", "source_fact"):
        return "layer_a_source"
    if source_kind in ("reading_record", "session_excerpt", "observation"):
        return "layer_b_reading_record"
    if any(tok in lower for tok in ("always ", "never ", "prefer ", "must ", "rule:", "convention", "禁止", "必须", "偏好")):
        return "layer_c_derived_knowledge"
    if any(tok in lower for tok in ("workflow", "trigger", "step 1", "checklist", "run ", "procedure", "步骤", "流程")):
        return "layer_d_published_skill"
    if any(tok in lower for tok in ("excerpt", "quoted", "read from", "observed", "session", "摘录", "记录")):
        return "layer_b_reading_record"
    if any(tok in lower for tok in ("my name", "timezone", "time zone", "i am ", "role:", "我是", "时区")):
        return "layer_a_source"
    return "layer_c_derived_knowledge"


def _drop_trailing_commas(text: str) -> str:
    out: list[str] = []
    in_string = escaped = False
    for i, ch in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch == "," and text[i + 1:].lstrip()[:1] in ("}", "]"):
            continue
        out.append(ch)
    return "".join(out)


def _redact_grok_value(value: Any) -> tuple[Any, int]:
    if isinstance(value, str):
        cleaned, count = _GROK_SECRET_VALUE_RE.subn("[REDACTED]", value)
        if has_raw_secret(cleaned):
            cleaned = scrub_inline_secrets(cleaned)
            count += 1
        return cleaned, count
    if isinstance(value, list):
        pairs = [_redact_grok_value(v) for v in value]
        return [v for v, _ in pairs], sum(n for _, n in pairs)
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        total = 0
        for k, v in value.items():
            if is_secret_field_name(str(k)):
                total += 1
                continue
            cv, n = _redact_grok_value(v)
            out[str(k)] = cv
            total += n
        return out, total
    return value, 0


def parse_grok_bot_export(text: str) -> tuple[list[dict[str, Any]], int]:
    """Parse a Grok Bot export (bare JSON or fenced ```json blocks) with repair & secret redaction."""
    blocks = _FENCE_RE.findall(text or "")
    candidates = blocks or [(text or "").strip()]
    if not blocks and "{" in (text or "") and "}" in (text or ""):
        candidates.append(text[text.index("{"):text.rindex("}") + 1])

    docs: list[dict[str, Any]] = []
    for cand in candidates:
        for attempt in (cand, _drop_trailing_commas(cand), _drop_trailing_commas(cand.translate(_SMART_QUOTES))):
            try:
                parsed = json.loads(attempt)
            except (json.JSONDecodeError, ValueError):
                continue
            if isinstance(parsed, dict) and (parsed.get("format") == "grok-bot-export" or isinstance(parsed.get("bots"), list)):
                docs.append(parsed)
                break
            if not blocks:
                if isinstance(parsed, list) and parsed and all(isinstance(b, dict) and "name" in b for b in parsed):
                    docs.append({"format": "grok-bot-export", "version": 1, "bots": parsed})
                    break
                if isinstance(parsed, dict) and "name" in parsed:
                    docs.append({"format": "grok-bot-export", "version": 1, "bots": [parsed]})
                    break

    if not docs:
        raise PersonalMigrationError(
            "E_BAD_MANIFEST",
            "No valid Grok Bot export JSON document found",
        )

    merged: dict[str, dict[str, Any]] = {}
    redacted_total = 0
    list_keys = ("routines", "skills", "apps", "memories", "user_facts")
    for doc in docs:
        for raw_bot in doc.get("bots") or ():
            if not isinstance(raw_bot, Mapping) or not raw_bot.get("name"):
                continue
            clean_bot, r_cnt = _redact_grok_value(dict(raw_bot))
            redacted_total += r_cnt
            key = str(clean_bot["name"]).strip().lower()
            into = merged.setdefault(key, {})
            for field, val in clean_bot.items():
                if field in list_keys and isinstance(val, list):
                    existing = into.get(field, [])
                    seen = {
                        v.strip() if isinstance(v, str) else json.dumps(v, sort_keys=True)
                        for v in existing
                    }
                    combined = list(existing)
                    for entry in val:
                        ident = entry.strip() if isinstance(entry, str) else json.dumps(entry, sort_keys=True)
                        if ident not in seen:
                            seen.add(ident)
                            combined.append(entry)
                    into[field] = combined
                elif val not in (None, "", [], {}) or field not in into:
                    into[field] = val

    return list(merged.values()), redacted_total


def _iter_sync_files(agent: str, source_root: Path, allowed_roots: Sequence[Path]) -> Iterator[Path]:
    """Yield source files determining the incremental sync digest (excluding credentials)."""
    candidates: list[Path] = []
    if agent == "claude-code":
        candidates.extend([
            source_root / "CLAUDE.md",
            source_root / "settings.json",
            source_root.parent / ".claude.json",
        ])
    elif agent == "cursor":
        candidates.extend([source_root / "AGENTS.md", source_root / "mcp.json"])
        rules_dir = source_root / "rules"
        if rules_dir.is_dir():
            candidates.extend(sorted(p for p in rules_dir.rglob("*") if p.is_file() and p.suffix in (".md", ".mdc")))
    elif agent == "codex":
        candidates.extend([source_root / "AGENTS.md", source_root / "config.toml"])
        mem_dir = source_root / "memories"
        if mem_dir.is_dir():
            candidates.extend(sorted(mem_dir.glob("*.md")))
    elif agent == "openclaw":
        candidates.extend([
            source_root / "openclaw.json",
            source_root / "SOUL.md",
            source_root / "MEMORY.md",
            source_root / "USER.md",
            source_root / "AGENTS.md",
            source_root / "todo.json",
        ])
    elif agent == "grok-bot":
        if source_root.is_file():
            candidates.append(source_root)
        elif source_root.is_dir():
            candidates.extend(sorted(
                p for pat in ("*.json", "*.md", "*.txt") for p in source_root.glob(pat) if p.is_file()
            ))

    skills_dir = source_root / "skills"
    if skills_dir.is_dir():
        candidates.extend(sorted(p for p in skills_dir.rglob("*") if p.is_file()))

    seen: set[Path] = set()
    for p in candidates:
        if p.name in CREDENTIAL_FILENAMES:
            continue
        try:
            real_p, _ = validate_path_within_roots(p, allowed_roots)
        except SymlinkEscapeError:
            continue
        if real_p not in seen and real_p.is_file():
            seen.add(real_p)
            yield real_p


def compute_source_digest(
    agent_type: str,
    source_root: Path | str,
    allowed_roots: Sequence[Path | str],
) -> str:
    """Compute credential-excluding SHA-256 content digest matching Hermes `sync.py`."""
    agent = normalize_hermes_source(agent_type)
    roots = canonicalize_allowed_roots(allowed_roots)
    root_path, _ = validate_path_within_roots(Path(source_root).expanduser(), roots)
    digest = hashlib.sha256()
    for path in _iter_sync_files(agent, root_path, roots):
        try:
            rel = str(path.relative_to(root_path))
        except ValueError:
            rel = f"../{path.name}"
        try:
            text, content_sha, _ = safe_read_text_readonly(path, roots)
            _ = text
        except PersonalMigrationError:
            content_sha = "unreadable"
        digest.update(f"{rel}\0{content_sha}\0".encode("utf-8", "replace"))
    return "sha256:" + digest.hexdigest()


def _safe_mcp_item(
    *,
    source_client: str,
    scope: str,
    account: str,
    name: str,
    raw_srv: Mapping[str, Any],
    locator: str,
) -> MigrationItem:
    clean_srv, redacted_paths, cred_ref = scrub_config_object(dict(raw_srv), path=f"$.mcp.{name}")
    if not isinstance(clean_srv, dict):
        clean_srv = {}
    transport = "streamable_http" if clean_srv.get("url") else "stdio"
    clean_srv.setdefault("runtime_kind", "mcp")
    clean_srv.setdefault("transport", transport)
    clean_srv["destination_route"] = "capability_center"

    has_secret_auth = len(redacted_paths) > 0
    auth_req = "credential_ref" if cred_ref else ("reauth_required" if has_secret_auth else "none")
    pid = build_migrated_plugin_id(source_client, scope, "mcp", name)
    item_seed = canonical_json_sha256({"client": source_client, "kind": "mcp_server", "name": name, "locator": locator})
    return MigrationItem(
        item_id=f"item:{source_client}:{scope}:mcp_server:{slugify_plugin_segment(name)}:{item_seed[7:15]}",
        source_client=source_client,
        kind="mcp_server",
        name=name,
        version="1.0.0",
        scope=scope,
        account=account,
        provider=slugify_plugin_segment(name, fallback=source_client),
        capabilities=(f"mcp:{name}",),
        auth_requirement=auth_req,
        credential_ref=cred_ref,
        migration_method="w01_plugin_gateway_mcp",
        status="importable",
        target_plugin_id=pid,
        sanitized_config=clean_srv,
        redacted_secret_keys=tuple(redacted_paths),
        source_locator=locator,
    )


def _memory_item(
    *,
    source_client: str,
    scope: str,
    account: str,
    name: str,
    entries: Sequence[str],
    source_kind: str,
    locator: str,
    redacted_keys: Sequence[str] = (),
) -> MigrationItem:
    classified = [
        {
            "summary": entry[:500],
            "layer": classify_memory_layer(entry, source_kind=source_kind),
            "source_kind": source_kind,
        }
        for entry in entries
        if entry and entry.strip()
    ]
    item_seed = canonical_json_sha256({"client": source_client, "kind": "memory_entry", "name": name, "locator": locator})
    return MigrationItem(
        item_id=f"item:{source_client}:{scope}:memory_entry:{slugify_plugin_segment(name)}:{item_seed[7:15]}",
        source_client=source_client,
        kind="memory_entry",
        name=name,
        version="1.0.0",
        scope=scope,
        account=account,
        provider=source_client,
        capabilities=("memory.four_layer",),
        auth_requirement="none",
        migration_method="mimi_four_layer_memory",
        status="importable",
        target_plugin_id=None,
        sanitized_config={
            "destination_route": "memory_management",
            "source_kind": source_kind,
            "memory_entries": classified,
            "entry_count": len(classified),
        },
        redacted_secret_keys=tuple(redacted_keys),
        source_locator=locator,
    )


def _skill_item(
    *,
    source_client: str,
    scope: str,
    account: str,
    skill_name: str,
    skill_text: str,
    locator: str,
    has_companion_scripts: bool = False,
) -> MigrationItem:
    clean_text = scrub_inline_secrets(skill_text)
    pid = build_migrated_plugin_id(source_client, scope, "skill", skill_name)
    item_seed = canonical_json_sha256({"client": source_client, "kind": "skill", "name": skill_name, "locator": locator})
    return MigrationItem(
        item_id=f"item:{source_client}:{scope}:skill:{slugify_plugin_segment(skill_name)}:{item_seed[7:15]}",
        source_client=source_client,
        kind="skill",
        name=skill_name,
        version="1.0.0",
        scope=scope,
        account=account,
        provider=source_client,
        capabilities=(f"skill:{skill_name}",),
        auth_requirement="none",
        migration_method="declarative_skill_bundle",
        status="importable",
        target_plugin_id=pid,
        sanitized_config={
            "destination_route": "capability_center",
            "migration_kind": "skill",
            "instructions_preview": clean_text[:600],
            "has_companion_scripts": bool(has_companion_scripts),
            "script_execution_policy": "never_auto_execute",
        },
        source_locator=locator,
    )


def _collect_skills(
    *,
    skills_dir: Path,
    allowed_roots: Sequence[Path],
    source_client: str,
    scope: str,
    account: str,
    recursive: bool,
) -> list[MigrationItem]:
    if not skills_dir.is_dir():
        return []
    found_dirs: list[Path] = []
    if recursive:
        seen_real: set[str] = set()
        for dirpath, dirnames, filenames in os.walk(skills_dir, followlinks=False):
            real = os.path.realpath(dirpath)
            if real in seen_real:
                dirnames.clear()
                continue
            seen_real.add(real)
            dirnames.sort()
            folder = Path(dirpath)
            if folder != skills_dir and "SKILL.md" in filenames:
                found_dirs.append(folder)
                dirnames.clear()
    else:
        for child in sorted(skills_dir.iterdir()):
            if child.is_dir() and not child.is_symlink() and (child / "SKILL.md").is_file():
                found_dirs.append(child)

    items: list[MigrationItem] = []
    for sdir in found_dirs:
        skill_md = sdir / "SKILL.md"
        try:
            text, _, locator = safe_read_text_readonly(skill_md, allowed_roots)
        except PersonalMigrationError:
            continue
        has_scripts = any(
            p.suffix in (".py", ".sh", ".js", ".ts")
            for p in sdir.rglob("*")
            if p.is_file() and not p.is_symlink()
        )
        items.append(
            _skill_item(
                source_client=source_client,
                scope=scope,
                account=account,
                skill_name=sdir.name,
                skill_text=text,
                locator=locator,
                has_companion_scripts=has_scripts,
            )
        )
    return items


def scan_hermes_agent_source(
    agent_type: str,
    source_path: Path | str,
    *,
    allowed_roots: Sequence[Path | str],
    scope: str = "user",
    account: str = "default",
) -> tuple[list[MigrationItem], str]:
    """Scan a single upstream Hermes Agent Importer source tree read-only.

    Returns `(items, source_digest)`.
    """
    agent = normalize_hermes_source(agent_type)
    roots = canonicalize_allowed_roots(allowed_roots)
    real_source, _ = validate_path_within_roots(Path(source_path).expanduser(), roots)
    items: list[MigrationItem] = []

    if agent == "claude-code":
        claude_md = real_source / "CLAUDE.md"
        if claude_md.is_file():
            txt, _, loc = safe_read_text_readonly(claude_md, roots)
            entries = extract_markdown_entries(txt)
            if entries:
                items.append(_memory_item(
                    source_client="claude-code", scope=scope, account=account,
                    name="CLAUDE.md", entries=entries, source_kind="instruction", locator=loc,
                ))

        settings_path = real_source / "settings.json"
        settings_data: dict[str, Any] = {}
        if settings_path.is_file():
            txt, _, loc = safe_read_text_readonly(settings_path, roots)
            try:
                parsed = json.loads(txt)
                if isinstance(parsed, dict):
                    settings_data = parsed
            except json.JSONDecodeError:
                pass
            perms = settings_data.get("permissions")
            if isinstance(perms, Mapping):
                allow_rules = [
                    p for p in (claude_rule_to_command_pattern(r) for r in (perms.get("allow") or ()) if isinstance(r, str)) if p
                ]
                deny_rules = [
                    p for p in (claude_rule_to_command_pattern(r) for r in (perms.get("deny") or ()) if isinstance(r, str)) if p
                ]
                if allow_rules or deny_rules:
                    entries = [f"Allowed command pattern: {p}" for p in allow_rules] + [
                        f"Denied command pattern: {p}" for p in deny_rules
                    ]
                    items.append(_memory_item(
                        source_client="claude-code", scope=scope, account=account,
                        name="claude-bash-permissions", entries=entries,
                        source_kind="derived_knowledge", locator=loc,
                    ))

        # Sibling ~/.claude.json if also inside allowed_roots
        mcp_servers: dict[str, Any] = {}
        sibling_claude_json = real_source.parent / ".claude.json"
        if sibling_claude_json.is_file():
            try:
                validate_path_within_roots(sibling_claude_json, roots)
                txt, _, sib_loc = safe_read_text_readonly(sibling_claude_json, roots)
                cj = json.loads(txt)
                if isinstance(cj, dict) and isinstance(cj.get("mcpServers"), Mapping):
                    for k, v in cj["mcpServers"].items():
                        if isinstance(v, Mapping):
                            mcp_servers[str(k)] = (v, sib_loc)
            except (PersonalMigrationError, json.JSONDecodeError):
                pass
        if isinstance(settings_data.get("mcpServers"), Mapping):
            for k, v in settings_data["mcpServers"].items():
                if isinstance(v, Mapping) and str(k) not in mcp_servers:
                    mcp_servers[str(k)] = (v, f"{real_source.name}/settings.json")
        for srv_name, (srv_cfg, srv_loc) in sorted(mcp_servers.items()):
            items.append(_safe_mcp_item(
                source_client="claude-code", scope=scope, account=account,
                name=srv_name, raw_srv=srv_cfg, locator=srv_loc,
            ))

        items.extend(_collect_skills(
            skills_dir=real_source / "skills", allowed_roots=roots,
            source_client="claude-code", scope=scope, account=account, recursive=False,
        ))
        cmd_dir = real_source / "commands"
        if cmd_dir.is_dir() and any(cmd_dir.glob("*.md")):
            items.append(MigrationItem(
                item_id=f"item:claude-code:{scope}:proprietary_capability:slash-commands",
                source_client="claude-code",
                kind="proprietary_capability",
                name="claude-slash-commands",
                version="1.0.0",
                scope=scope,
                account=account,
                provider="claude-code",
                capabilities=("proprietary:slash_commands",),
                auth_requirement="none",
                migration_method="unsupported_proprietary",
                status="unmigratable",
                blocker="Claude Code slash commands have no direct automated runtime mapping; convert to SKILL.md",
                rollback="none_source_untouched",
                source_locator=f"{real_source.name}/commands",
            ))

    elif agent == "codex":
        agents_md = real_source / "AGENTS.md"
        if agents_md.is_file():
            txt, _, loc = safe_read_text_readonly(agents_md, roots)
            entries = extract_markdown_entries(txt)
            if entries:
                items.append(_memory_item(
                    source_client="codex", scope=scope, account=account,
                    name="AGENTS.md", entries=entries, source_kind="instruction", locator=loc,
                ))
        cfg_toml = real_source / "config.toml"
        if cfg_toml.is_file():
            txt, _, loc = safe_read_text_readonly(cfg_toml, roots)
            try:
                parsed = tomllib.loads(txt)
            except Exception:
                parsed = {}
            mcp = parsed.get("mcp_servers")
            if isinstance(mcp, Mapping):
                for srv_name, srv_cfg in sorted(mcp.items()):
                    if isinstance(srv_cfg, Mapping):
                        items.append(_safe_mcp_item(
                            source_client="codex", scope=scope, account=account,
                            name=str(srv_name), raw_srv=srv_cfg, locator=loc,
                        ))
        mem_dir = real_source / "memories"
        if mem_dir.is_dir():
            for mf in sorted(mem_dir.glob("*.md")):
                txt, _, loc = safe_read_text_readonly(mf, roots)
                entries = extract_markdown_entries(txt)
                if entries:
                    items.append(_memory_item(
                        source_client="codex", scope=scope, account=account,
                        name=mf.stem, entries=entries, source_kind="memory", locator=loc,
                    ))
        items.extend(_collect_skills(
            skills_dir=real_source / "skills", allowed_roots=roots,
            source_client="codex", scope=scope, account=account, recursive=False,
        ))

    elif agent == "cursor":
        agents_md = real_source / "AGENTS.md"
        if agents_md.is_file():
            txt, _, loc = safe_read_text_readonly(agents_md, roots)
            entries = extract_markdown_entries(txt)
            if entries:
                items.append(_memory_item(
                    source_client="cursor", scope=scope, account=account,
                    name="AGENTS.md", entries=entries, source_kind="instruction", locator=loc,
                ))
        rules_dir = real_source / "rules"
        if rules_dir.is_dir():
            rule_entries: list[str] = []
            for rf in sorted(p for p in rules_dir.rglob("*") if p.is_file() and p.suffix in (".md", ".mdc")):
                txt, _, _ = safe_read_text_readonly(rf, roots)
                rule_entries.extend(extract_markdown_entries(strip_frontmatter(txt)))
            if rule_entries:
                items.append(_memory_item(
                    source_client="cursor", scope=scope, account=account,
                    name="cursor-rules", entries=rule_entries, source_kind="derived_knowledge",
                    locator=f"{real_source.name}/rules",
                ))
        mcp_json = real_source / "mcp.json"
        if mcp_json.is_file():
            txt, _, loc = safe_read_text_readonly(mcp_json, roots)
            try:
                parsed = json.loads(txt)
            except json.JSONDecodeError:
                parsed = {}
            mcp = parsed.get("mcpServers") if isinstance(parsed, Mapping) else None
            if isinstance(mcp, Mapping):
                for srv_name, srv_cfg in sorted(mcp.items()):
                    if isinstance(srv_cfg, Mapping):
                        items.append(_safe_mcp_item(
                            source_client="cursor", scope=scope, account=account,
                            name=str(srv_name), raw_srv=srv_cfg, locator=loc,
                        ))
        items.extend(_collect_skills(
            skills_dir=real_source / "skills", allowed_roots=roots,
            source_client="cursor", scope=scope, account=account, recursive=True,
        ))

    elif agent == "openclaw":
        for fname, skind in (
            ("SOUL.md", "soul"),
            ("USER.md", "user_profile"),
            ("MEMORY.md", "memory"),
            ("AGENTS.md", "instruction"),
        ):
            fpath = real_source / fname
            if fpath.is_file():
                txt, _, loc = safe_read_text_readonly(fpath, roots)
                entries = extract_markdown_entries(txt)
                if entries:
                    items.append(_memory_item(
                        source_client="openclaw", scope=scope, account=account,
                        name=fname, entries=entries, source_kind=skind, locator=loc,
                    ))
        oc_json = real_source / "openclaw.json"
        if oc_json.is_file():
            txt, _, loc = safe_read_text_readonly(oc_json, roots)
            try:
                parsed = json.loads(txt)
            except json.JSONDecodeError:
                parsed = {}
            if isinstance(parsed, Mapping):
                mcp = parsed.get("mcpServers") or parsed.get("mcp_servers")
                if isinstance(mcp, Mapping):
                    for srv_name, srv_cfg in sorted(mcp.items()):
                        if isinstance(srv_cfg, Mapping):
                            items.append(_safe_mcp_item(
                                source_client="openclaw", scope=scope, account=account,
                                name=str(srv_name), raw_srv=srv_cfg, locator=loc,
                            ))
                # Record redacted secrets if OpenClaw config had keys/tokens (never capture raw values!)
                _, redacted_keys, _ = scrub_config_object(parsed, path="$.openclaw")
                if redacted_keys:
                    items.append(MigrationItem(
                        item_id=f"item:openclaw:{scope}:model_profile:openclaw-provider",
                        source_client="openclaw",
                        kind="model_profile",
                        name="openclaw-provider-route",
                        version="1.0.0",
                        scope=scope,
                        account=account,
                        provider="openclaw",
                        capabilities=("model.route",),
                        auth_requirement="reauth_required",
                        migration_method="w01_model_profile",
                        status="importable",
                        target_plugin_id=build_migrated_plugin_id("openclaw", scope, "model", "provider"),
                        sanitized_config={"destination_route": "capability_center", "default_model": parsed.get("default_model")},
                        redacted_secret_keys=tuple(redacted_keys),
                        source_locator=loc,
                    ))
        items.extend(_collect_skills(
            skills_dir=real_source / "skills", allowed_roots=roots,
            source_client="openclaw", scope=scope, account=account, recursive=True,
        ))

    elif agent == "grok-bot":
        export_files = (
            [real_source]
            if real_source.is_file()
            else sorted(p for pat in ("*.json", "*.md", "*.txt") for p in real_source.glob(pat) if p.is_file())
        )
        all_bots: list[dict[str, Any]] = []
        redacted_count = 0
        for ef in export_files:
            txt, _, loc = safe_read_text_readonly(ef, roots)
            try:
                bots, r_cnt = parse_grok_bot_export(txt)
                all_bots.extend(bots)
                redacted_count += r_cnt
            except PersonalMigrationError:
                continue
        for bot in all_bots:
            bname = str(bot.get("name") or "grok-bot")
            bslug = slugify_plugin_segment(bname)
            redacted_note = ("grok_bot.redacted_token",) if redacted_count else ()
            if bot.get("instructions"):
                items.append(_memory_item(
                    source_client="grok-bot", scope=scope, account=account,
                    name=f"{bslug}-role", entries=extract_markdown_entries(str(bot["instructions"])),
                    source_kind="soul", locator=real_source.name, redacted_keys=redacted_note,
                ))
            if bot.get("memories"):
                items.append(_memory_item(
                    source_client="grok-bot", scope=scope, account=account,
                    name=f"{bslug}-memories", entries=[str(m) for m in bot["memories"] if str(m).strip()],
                    source_kind="memory", locator=real_source.name, redacted_keys=redacted_note,
                ))
            if bot.get("user_facts"):
                items.append(_memory_item(
                    source_client="grok-bot", scope=scope, account=account,
                    name=f"{bslug}-user-facts", entries=[str(m) for m in bot["user_facts"] if str(m).strip()],
                    source_kind="user_fact", locator=real_source.name, redacted_keys=redacted_note,
                ))
            for skill in bot.get("skills") or ():
                if isinstance(skill, Mapping) and skill.get("name"):
                    items.append(_skill_item(
                        source_client="grok-bot", scope=scope, account=account,
                        skill_name=str(skill["name"]),
                        skill_text=str(skill.get("instructions") or skill.get("description") or ""),
                        locator=real_source.name,
                    ))
            for app in bot.get("apps") or ():
                if isinstance(app, Mapping) and app.get("mcp_url"):
                    items.append(_safe_mcp_item(
                        source_client="grok-bot", scope=scope, account=account,
                        name=str(app.get("name") or "grok-mcp"),
                        raw_srv={"url": str(app["mcp_url"])},
                        locator=real_source.name,
                    ))
            for rt in bot.get("routines") or ():
                if isinstance(rt, Mapping) and rt.get("name"):
                    rname = str(rt["name"])
                    trigger = str(rt.get("trigger") or "schedule").lower()
                    if trigger in ("schedule", "scheduled", "time", "cron", "interval"):
                        pid = build_migrated_plugin_id("grok-bot", scope, "routine", rname)
                        items.append(MigrationItem(
                            item_id=f"item:grok-bot:{scope}:routine:{slugify_plugin_segment(rname)}",
                            source_client="grok-bot",
                            kind="routine",
                            name=rname,
                            version="1.0.0",
                            scope=scope,
                            account=account,
                            provider="grok-bot",
                            capabilities=("routine.handoff",),
                            auth_requirement="none",
                            migration_method="single_owner_routine_handoff",
                            status="importable",
                            target_plugin_id=pid,
                            sanitized_config={
                                "destination_route": "capability_center",
                                "schedule": str(rt.get("schedule_cron") or "0 9 * * *"),
                                "timezone": str(rt.get("timezone") or "UTC"),
                                "instruction": scrub_inline_secrets(str(rt.get("instruction") or "")),
                                "paused_by_default": True,
                            },
                            source_locator=real_source.name,
                        ))

    src_digest = compute_source_digest(agent, real_source, roots)
    return items, src_digest
