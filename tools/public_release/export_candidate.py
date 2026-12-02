#!/usr/bin/env python3
"""Build a sealed, unapproved local snapshot. Never publish or reuse Git history.

The source-side policy, exporter and this tool remain private. Diagnostics use
fixed categories and counts; an external report contains only candidate hashes.
"""
from __future__ import annotations

import argparse
import ast
import base64
import binascii
from collections import Counter
import hashlib
import html
from html.parser import HTMLParser
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import struct
import zlib
import sys
import tempfile
from urllib.parse import unquote, urlsplit


HERE = Path(__file__).resolve().parent
CONTROL_PREFIX = "backend/deploy/org_sync/"
PUBLIC_CONTEXT_TEMPLATES = frozenset(CONTROL_PREFIX + "templates/" + n for n in ("card.json", "profiles.json", "runtime.yaml"))
PUBLIC_PERSONA_PREFIX = "backend/deploy/hermes/persona/"
PUBLIC_PERSONA_FILES = frozenset(PUBLIC_PERSONA_PREFIX + n for n in ("build.py", "card.json", "profiles.json", "runtime.yaml"))
CONTROL_NAMES = {"private-policy.json", "sources.lock.json", "SYNC_PROGRESS.md", "SYNC_REPORT.json", ".org-sync-manifest.json"}
MEDIA_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".svg", ".pdf", ".woff", ".woff2", ".ttf", ".eot", ".mp3", ".mp4", ".wav", ".ogg", ".zip", ".gz"}
PRIVATE_PARTS = {".claude", ".local", ".venv", "venv", "node_modules", "__pycache__", "evidence", "history", "captured", "captures", "internal", "internal_notes", "internal-notes", "private"}
ROOT_FILES = {".gitignore", "requirements-convergence.txt", "LICENSE", "LICENSE.md", "LICENSE.txt", "LICENCE", "NOTICE", "NOTICE.md", "AUTHORS", "COPYING"}
PUBLIC_GUIDE_FILES = frozenset({"README.md", "README.zh-CN.md", "docs/OPERATIONS.md", "docs/OPERATIONS.zh-CN.md", "docs/PUBLICATION.md", "docs/guide/OVERVIEW.en.md", "docs/guide/OVERVIEW.zh-CN.md"})
BACKEND_README = """# Backend source candidate

Backend product modules and sanitized examples for local review.
See the repository README for the candidate's unapproved release status.
Deployment values and credentials must be provided by the operator.
"""


class Blocked(Exception):
    def __init__(self, category):
        self.category = category
        super().__init__(category)


def canonical(value):
    return (json.dumps(value, ensure_ascii=True, sort_keys=True, indent=2) + "\n").encode()


def git_blob(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def safe_name(name):
    if not isinstance(name, str) or not name or "\\" in name or any(ord(c) < 32 or ord(c) == 127 for c in name):
        raise Blocked("unsafe_inventory_path")
    path = PurePosixPath(name)
    if path.is_absolute() or path.as_posix() != name or any(p in ("", ".", "..", ".git") for p in path.parts):
        raise Blocked("unsafe_inventory_path")
    return path


def regular_file(root, name):
    path = root
    for part in safe_name(name).parts:
        path = path / part
        if path.is_symlink():
            raise Blocked("source_symlink")
    if not path.is_file() or not stat.S_ISREG(path.stat().st_mode):
        raise Blocked("missing_or_nonregular_source")
    return path


def has_symlink(path):
    return any(item.is_symlink() for item in (path, *path.parents))


def inside(path, root):
    return path == root or root in path.parents


def load_module(path, name):
    # Reading the immutable checkout must never leave __pycache__ behind.
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    previous = sys.dont_write_bytecode
    try:
        sys.dont_write_bytecode = True
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


def isolated_env(root):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"XDG_CONFIG_HOME": str(root / "config"),
                "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_SYSTEM": os.devnull,
                "GIT_CONFIG_GLOBAL": os.devnull, "GIT_ATTR_NOSYSTEM": "1",
                "GIT_TERMINAL_PROMPT": "0", "GIT_NO_REPLACE_OBJECTS": "1", "LC_ALL": "C"})
    return env


def git_run(root, arguments, env, *, data=None):
    command = ["git", "-c", "core.hooksPath=" + os.devnull,
               "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false",
               "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false",
               "-c", "core.autocrlf=false", "-c", "core.attributesFile=" + os.devnull,
               "-C", str(root), *arguments]
    result = subprocess.run(command, input=data, capture_output=True, env=env)
    if result.returncode:
        raise Blocked("git_validation_failed")
    return result.stdout


def checkout_inventory(source, revision, env):
    if git_run(source, ["for-each-ref", "--format=%(refname)", "refs/replace/"], env).strip():
        raise Blocked("source_replace_objects")
    actual = git_run(source, ["rev-parse", "--verify", "HEAD^{commit}"], env).decode().strip()
    if actual != revision:
        raise Blocked("source_revision_mismatch")
    for args in (["diff", "--quiet", "--no-ext-diff", "--no-textconv"],
                 ["diff", "--cached", "--quiet", "--no-ext-diff", "--no-textconv"]):
        try:
            git_run(source, args, env)
        except Blocked:
            raise Blocked("source_tracked_changes") from None
    entries = []
    for record in git_run(source, ["ls-tree", "-rz", "--full-tree", "HEAD"], env).split(b"\0"):
        if not record:
            continue
        header, path = record.split(b"\t", 1)
        mode, kind, sha = header.decode().split()
        entries.append({"path": path.decode("utf-8"), "mode": mode, "type": kind, "sha": sha})
    date = git_run(source, ["show", "-s", "--format=%cI", "HEAD"], env).decode().strip()
    return {"sha": revision, "tree": entries, "truncated": False}, date


def parse_inventory(inventory, revision):
    if not isinstance(inventory, dict) or inventory.get("truncated") is not False or inventory.get("sha") != revision or not isinstance(inventory.get("tree"), list):
        raise Blocked("invalid_or_incomplete_inventory")
    files, seen = {}, set()
    for item in inventory["tree"]:
        if not isinstance(item, dict):
            raise Blocked("invalid_inventory_entry")
        name = item.get("path")
        safe_name(name)
        if name in seen:
            raise Blocked("duplicate_inventory_path")
        seen.add(name)
        if not re.fullmatch(r"[0-9a-f]{40}", str(item.get("sha", ""))):
            raise Blocked("invalid_inventory_object")
        if item.get("type") == "tree" and item.get("mode") == "040000":
            continue
        if item.get("type") != "blob" or item.get("mode") not in ("100644", "100755", "120000"):
            raise Blocked("unsupported_inventory_object")
        files[name] = item
    return files


def verify_sources(source, names, inventory):
    errors = Counter()
    snapshots = {}
    for name in sorted(names):
        try:
            if name not in inventory:
                raise Blocked("missing_inventory_entry")
            item = inventory[name]
            if item["mode"] == "120000":
                raise Blocked("source_symlink")
            path = regular_file(source, name)
            data = path.read_bytes()
            if git_blob(data) != item["sha"]:
                raise Blocked("source_blob_mismatch")
            mode = "100755" if path.stat().st_mode & 0o111 else "100644"
            if mode != item["mode"]:
                raise Blocked("source_mode_mismatch")
            snapshots[name] = (hashlib.sha256(data).hexdigest(), mode)
        except Blocked as error:
            errors[error.category] += 1
    return snapshots, errors


def legal_file(name):
    return bool(re.match(r"^(?:licen[sc]e|notice|authors|copying)(?:$|[._-])", PurePosixPath(name).name, re.I))


def private_path(name):
    p = safe_name(name)
    if p.name in CONTROL_NAMES:
        return True
    return p.name.upper() == "AGENTS.MD" or bool(set(p.parts) & PRIVATE_PARTS)


REVIEWED_ATTRIBUTION = {"backend/adapters/link_intake/vendor/wechat/html2text/AUTHORS.rst": "5327676a982cd6f4c56b28534f68698d52aadbb1383121d1bdef9ab97c3698a5"}

PORTABLE_VPS = frozenset('vps/opt-assisthub/' + p for p in (
    'app/assisthub_api.py', 'app/ai_transport.py', 'collector/Dockerfile',
    'collector/README.md', 'collector/collector.mjs', 'collector/compose.yaml',
    'collector/package-lock.json', 'collector/package.json'))
# One complete, internally compatible API release; this allowlist contains
# source/migrations only, never the old live-state or configuration snapshots.
_runtime_inventory = json.loads((HERE / "private-runtime-inventory.json").read_text())
_release_prefix = "backend/vps/opt-assisthub/intelligence-production/releases/30b6e21b3c940165/"
_compatible = [name for name in _runtime_inventory["operations_compatible_files"] if name.startswith(_release_prefix)]
if len(_compatible) != 64 or any(Path(name).suffix not in {".py", ".sql", ".txt"} for name in _compatible):
    raise ValueError("portable runtime inventory changed")
PORTABLE_VPS |= frozenset(name.removeprefix("backend/") for name in _compatible)


def included_backend(name, exporter, policy):
    p = safe_name(name)
    if name.startswith("deploy/hermes/persona/"):
        return name == "deploy/hermes/persona/build.py" and not exporter.excluded(name, policy)
    if name in PORTABLE_VPS:
        return not private_path(name)
    if p.parent.as_posix() == "engineering/parallel_control" and p.suffix in {".py", ".sql"}:
        return not private_path(name)
    if private_path(name) or p.parts[0] in {"docs", "engineering", ".claude"}:
        return False
    return ((len(p.parts) == 1 and name in exporter.ROOT_FILES) or
            (len(p.parts) > 1 and p.parts[0] in exporter.ROOTS)) and not exporter.excluded(name, policy)


def is_private_control(name):
    if name in PUBLIC_CONTEXT_TEMPLATES:
        return False
    return PurePosixPath(name).name in CONTROL_NAMES or "/org_sync/" in "/" + name


def raw_credentials(text, name, privacy, exporter):
    assignment_pattern = re.sub(r"^\(\?[a-zA-Z]+\)", "", exporter.ASSIGNMENT.pattern)
    assignment = re.compile(r"(?<![a-z0-9_])" + assignment_pattern, exporter.ASSIGNMENT.flags)
    for value in decoded_views(privacy.credential_text(text, name)):
        if exporter.SECRET.search(value) or exporter.OPAQUE.search(value):
            raise Blocked("credential_signature")
        if any(not exporter.example_value(match.group(2)) for match in assignment.finditer(value)):
            raise Blocked("unknown_credential_literal")
        for match in exporter.SUBSCRIPTION.finditer(value):
            helper = getattr(exporter, "subscription_example", None)
            if helper is None or not helper(match.group()):
                raise Blocked("subscription_url")


ESCAPED_CHAR = re.compile(r"\\(?:u\{([0-9a-fA-F]{1,6})\}|u([0-9a-fA-F]{4})|U([0-9a-fA-F]{8})|x([0-9a-fA-F]{2}))")
URI = re.compile(r"[a-zA-Z][a-zA-Z0-9+.-]*://[^\s<>\"'`\\]+")


def decoded_views(text):
    """Bounded inspection only: never evaluate code or modify encoded payloads."""
    seen = {text}
    frontier = {text}
    budget = len(text)
    for depth in range(7):
        pending = set()
        for value in frontier:
            variants = set()
            if re.search(r"%[0-9a-fA-F]{2}", value):
                # Keep the original view as well. Invalid UTF-8 octets can occur
                # in ordinary strftime directives; replacement decoding still
                # exposes every ASCII token without misclassifying that code.
                urls = {}
                def protect_url(match):
                    raw = match.group()
                    if not re.search(r"%[0-9a-fA-F]{2}", raw):
                        return raw
                    try:
                        parsed = urlsplit(raw)
                        components = (parsed.username, parsed.password, parsed.hostname,
                                      parsed.path, parsed.query, parsed.fragment)
                    except ValueError:
                        raise Blocked("encoded_url_invalid") from None
                    for component in components:
                        if component and re.search(r"%[0-9a-fA-F]{2}", component):
                            variants.add(unquote(component, errors="replace"))
                    marker = "\x01URL" + str(len(urls)) + "\x02"
                    urls[marker] = raw
                    return marker
                masked = URI.sub(protect_url, value)
                decoded = unquote(masked, errors="replace")
                for marker, raw in urls.items():
                    decoded = decoded.replace(marker, raw)
                variants.add(decoded)
            if "&" in value:
                variants.add(html.unescape(value))
            for encoded in re.finditer(r"(?:\batob\s*\(\s*['\"]([A-Za-z0-9+/=]+)['\"]\s*\)|data:(?:text/[\w.+-]+|application/(?:json|javascript));base64,([A-Za-z0-9+/=]+))", value):
                try:
                    payload = next(group for group in encoded.groups() if group is not None)
                    variants.add(base64.b64decode(payload, validate=True).decode("utf-8"))
                except (UnicodeError, ValueError, binascii.Error):
                    raise Blocked("encoded_text_invalid") from None
            if "\\" in value:
                try:
                    variants.add(ESCAPED_CHAR.sub(lambda m: chr(int(next(g for g in m.groups() if g is not None), 16)), value).replace("\\\\", "\\"))
                except (ValueError, OverflowError):
                    raise Blocked("encoded_text_invalid") from None
            if value.lstrip().startswith(("{", "[", '"')):
                try:
                    parsed = json.loads(value)
                except (ValueError, RecursionError):
                    parsed = None
                stack = [parsed]
                while stack:
                    current = stack.pop()
                    if isinstance(current, str):
                        variants.add(current)
                    elif isinstance(current, dict):
                        stack.extend(current.keys())
                        stack.extend(current.values())
                    elif isinstance(current, list):
                        stack.extend(current)
            pending.update(variants - seen)
        if not pending:
            return seen
        if depth == 6:
            raise Blocked("encoded_text_depth_exceeded")
        budget += sum(map(len, pending))
        if len(seen) + len(pending) > 10000 or budget > 32 * 1024 * 1024:
            raise Blocked("encoded_text_budget_exceeded")
        seen.update(pending)
        frontier = pending
    raise Blocked("encoded_text_depth_exceeded")


def scan_decoded(text, name, privacy, exporter):
    for value in decoded_views(text):
        try:
            privacy.scan(value, name)
        except exporter.Refusal:
            raise Blocked("decoded_privacy_scan_failed") from None


def provenance_values(source, inventory, revision, policy):
    repos = {policy.get("source_repository", "")}
    commits = {revision}
    lock_name = "sources.lock.json"
    if lock_name in inventory:
        lock = json.loads(regular_file(source, lock_name).read_text())
        for item in lock.get("sources", {}).values():
            if isinstance(item, dict):
                repo = item.get("repo", "")
                if isinstance(repo, str):
                    repo = repo.removeprefix("https://github.com/").removesuffix(".git")
                    if re.fullmatch(r"[\w.-]+/[\w.-]+", repo):
                        repos.add(repo)
                for key in ("ref", "tree"):
                    value = item.get(key)
                    if isinstance(value, str) and re.fullmatch(r"[0-9a-f]{40}", value):
                        commits.add(value)
    return sorted(repos - {""}, key=len, reverse=True), sorted(commits)


def neutralize(text, privacy, repos, commits):
    # Replace known first-party URLs before the inherited sanitizer protects
    # provenance or rewrites the SSH transport's user@host as an email. Remove
    # the entire private path, including historical commits absent from locks.
    for repo in repos:
        pattern = (r"(?:https?://(?:github\.com|raw\.githubusercontent\.com)/|git@github\.com:)" +
                   re.escape(repo) + r"(?:\.git)?(?=$|[/#?\s<>'\"`\\)\]};,.:!])" +
                   r"(?:[/#?][^\s<>'\"`\\]*)?")
        def replace_url(match):
            value = match.group()
            stripped = value.rstrip(".,;:!?)]}")
            return "https://example.invalid/source/project" + value[len(stripped):]
        text = re.sub(pattern, replace_url, text)
    third_party_urls = {}
    def protect_third_party(match):
        marker = "\x01THIRDPARTY" + str(len(third_party_urls)) + "\x02"
        third_party_urls[marker] = match.group()
        return marker
    text = re.sub(r"(?:https?://(?:github\.com|raw\.githubusercontent\.com)/|git@github\.com:)[^\s<>'\"`\\]+", protect_third_party, text)
    text = privacy.without_provenance(privacy.sanitize(text))
    for sha in commits:
        text = text.replace(sha, "SOURCE_REVISION")
    for marker, value in third_party_urls.items():
        text = text.replace(marker, value)
    return text


def binary_approvals(policy):
    result = {"backend/" + name: sha for name, sha in policy.get("public_binary_fixtures", {}).items()}
    result.update(policy.get("approved_media_sha256", {}))
    for name, sha in result.items():
        safe_name(name)
        if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{64}", sha):
            raise Blocked("invalid_media_approval")
    return result


BRAND_ASSETS = frozenset("frontend/web/assets/mimi/" + n + ".png" for n in
    ("body", "default", "finance", "fix", "law", "lit", "report", "search", "sec", "workshop"))
ICON_SVG_PREFIX = "frontend/web/assets/icons/"
_UNSAFE_ICON_SVG_RE = re.compile(
    r"<\s*(?:script|foreignObject|iframe|object|embed|link|meta)\b"
    r"|\son[a-z0-9_-]+\s*="
    r"|javascript:"
    r"|vbscript:"
    r"|data\s*:\s*text/html"
    r"|expression\s*\("
    r"|<\s*(?:use|image)\b[^>]*(?:https?:|//)",
    re.IGNORECASE,
)


def validate_static_icon_svg(raw, name):
    if not (name.startswith(ICON_SVG_PREFIX + "brand/") or name.startswith(ICON_SVG_PREFIX + "system/")) or not name.endswith(".svg"):
        raise Blocked("unapproved_media")
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        raise Blocked("unsafe_icon_svg") from None
    lower = text.lower()
    if "<svg" not in lower or "</svg>" not in lower or _UNSAFE_ICON_SVG_RE.search(text):
        raise Blocked("unsafe_icon_svg")
    return text


def strip_png_metadata(raw):
    if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise Blocked("invalid_brand_png")
    output = bytearray(raw[:8]); offset = 8; seen = []
    while offset + 12 <= len(raw):
        size = struct.unpack(">I", raw[offset:offset+4])[0]
        end = offset + size + 12
        if end > len(raw) or size > 16 * 1024 * 1024: raise Blocked("invalid_brand_png")
        chunk = raw[offset:end]; kind = chunk[4:8]
        if zlib.crc32(chunk[4:-4]) & 0xffffffff != struct.unpack(">I", chunk[-4:])[0]: raise Blocked("invalid_brand_png")
        if kind in (b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"sRGB", b"gAMA", b"cHRM"):
            output.extend(chunk)
        elif not (kind[0] & 32): raise Blocked("unknown_critical_png_chunk")
        seen.append(kind); offset = end
        if kind == b"IEND": break
    if offset != len(raw) or not seen or seen[0] != b"IHDR" or seen[-1] != b"IEND" or b"IDAT" not in seen:
        raise Blocked("invalid_brand_png")
    return bytes(output)


def inspect_text(path, name, privacy, exporter, rules, repos, commits, approvals):
    raw = path.read_bytes()
    if name in REVIEWED_ATTRIBUTION:
        if hashlib.sha256(raw).hexdigest() != REVIEWED_ATTRIBUTION[name]: raise Blocked("attribution_hash_changed")
        raw_credentials(raw.decode("utf-8"), name.removeprefix("backend/"), privacy, exporter)
        return raw
    if name in BRAND_ASSETS:
        data = strip_png_metadata(raw)
        approvals[name] = hashlib.sha256(data).hexdigest()
        return data
    if name in approvals:
        if hashlib.sha256(raw).hexdigest() != approvals[name]:
            raise Blocked("approved_media_hash_changed")
        return raw
    if name.startswith(ICON_SVG_PREFIX) and path.suffix.lower() == ".svg":
        text = validate_static_icon_svg(raw, name)
        relative = name
        raw_credentials(text, relative, privacy, exporter)
        result = neutralize(text, privacy, repos, commits)
        validate_static_icon_svg(result.encode("utf-8"), name)
        try:
            privacy.scan(result, relative)
        except exporter.Refusal:
            raise Blocked("privacy_scan_failed") from None
        scan_decoded(result, relative, privacy, exporter)
        return result.encode("utf-8")
    if path.suffix.lower() in MEDIA_SUFFIXES:
        raise Blocked("unapproved_media")
    relative = name.removeprefix("backend/") if name.startswith("backend/") else name
    try:
        text = exporter.read_text(path, relative)
    except exporter.Refusal:
        raise Blocked("unapproved_media_or_file_type") from None
    raw_credentials(text, relative, privacy, exporter)
    result = neutralize(text, privacy, repos, commits)
    if name == "backend/attendance/api/attendance_api.py":
        # Preserve the endpoint and its contract without publishing one user's
        # class mapping embedded in the historical OpenAPI description.
        parsed = ast.parse(result)
        matches = []
        for node in ast.walk(parsed):
            if isinstance(node, ast.Dict):
                for key, value in zip(node.keys, node.values):
                    if isinstance(key, ast.Constant) and key.value == "description" and isinstance(value, ast.Constant) and isinstance(value.value, str) and all(x in value.value for x in ("attendance_code", "group_unknown", "student_class_map")):
                        matches.append(value)
        if len(matches) != 1: raise Blocked("attendance_description_shape_changed")
        value = matches[0]; lines = result.splitlines(keepends=True)
        start = sum(map(len, lines[:value.lineno-1])) + value.col_offset
        end = sum(map(len, lines[:value.end_lineno-1])) + value.end_col_offset
        public = ("Returns only the current user's attendance information filtered to their authorized class. "
                  "States include code_verified, not_published, candidate_found, resource_unreadable, "
                  "extraction_ambiguous and group_unknown. Never return another class's code. "
                  "A non-null moodle_login_alert indicates that login needs attention.")
        result = result[:start] + repr(public) + result[end:]
    if name.startswith("frontend/"):
        result = rules.transform(name.removeprefix("frontend/"), result)
    if name == "tools/superagent.py":
        anchor = '    path = root / "sources.lock.json"\n    try:'
        release_anchor = '    path = root / "sources.lock.json"\n    if not path.exists():\n        marker = root / "release-layout.json"'
        if result.count(anchor) == 1:
            result = result.replace(anchor, '    path = root / "sources.lock.json"\n    if not path.exists():\n        print("Sanitized release snapshot: source history and private provenance omitted.")\n        return None\n    try:')
        elif result.count(release_anchor) != 1:
            raise Blocked("source_wrapper_shape_changed")
    if legal_file(name) and result.encode() != raw:
        raise Blocked("attribution_requires_review")
    # A runtime constructor such as "data:image/png;base64," has no media
    # payload. Only complete embedded payloads are release evidence.
    if re.search(r"data:image/(?!svg\+xml)[a-z0-9.+-]+(?:;base64,[A-Za-z0-9+/=]{16,}|,[^\s'\"<>]{16,})", result, re.I):
        raise Blocked("unapproved_embedded_media")
    try:
        privacy.scan(result, relative)
    except exporter.Refusal:
        raise Blocked("privacy_scan_failed") from None
    scan_decoded(result, relative, privacy, exporter)
    return result.encode()


def write_candidate_file(root, name, data, mode=0o644):
    safe_name(name)
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.chmod(mode)


def guide_link_findings(stage):
    """Validate guide Markdown and HTML targets without exposing target values."""
    findings = []
    class Links(HTMLParser):
        def __init__(self):
            super().__init__()
            self.targets = []
        def handle_starttag(self, tag, attrs):
            self.targets.extend(value for key, value in attrs if key in ('href', 'src') and value)
    for name in sorted(PUBLIC_GUIDE_FILES):
        path = stage / name
        text = path.read_text(encoding="utf-8")
        fenced = False
        lines = []
        for line in text.splitlines():
            if re.match(r'^\s*(?:```|~~~)', line):
                fenced = not fenced
                continue
            if fenced:
                continue
            lines.append(re.sub(r'`+[^`]*`+', '', line))
        document = '\n'.join(lines)
        targets = [m.group(1).strip('<>') for m in re.finditer(r'!?\[[^\]]*\]\(([^\s)]+)(?:\s+["\'][^)]*["\'])?\)', document)]
        # Reference definitions themselves are checked, including an unused one:
        # a later reference must not silently acquire a broken destination.
        targets.extend(m.group(1).strip('<>') for m in re.finditer(r'^\s*\[[^\]]+\]:\s*(<?\S+?>?)(?:\s|$)', document, re.M))
        parser = Links(); parser.feed(document); targets.extend(parser.targets)
        for target in targets:
                parsed = urlsplit(target)
                if parsed.hostname == 'example.invalid':
                    findings.append({'path': name, 'reason': 'private_reference_requires_review', 'target_sha256': hashlib.sha256(target.encode()).hexdigest()})
                    continue
                if parsed.scheme and parsed.scheme.lower() not in ('http', 'https', 'mailto'):
                    findings.append({'path': name, 'reason': 'unsupported_link_scheme', 'target_sha256': hashlib.sha256(target.encode()).hexdigest()})
                    continue
                if parsed.scheme or parsed.netloc:
                    continue
                relative = unquote(parsed.path)
                resolved = (path.parent / relative).resolve() if relative else path
                reason = None
                if not inside(resolved, stage.resolve()) or not resolved.exists():
                    reason = 'unavailable_local_target'
                elif parsed.fragment and resolved.is_file() and resolved.suffix.lower() in ('.md', '.markdown'):
                    headings = set()
                    counts = {}
                    for heading in re.findall(r'^#{1,6}\s+(.+?)\s*#*\s*$', resolved.read_text(encoding='utf-8'), re.M):
                        slug = re.sub(r'[^\w\- ]', '', heading.lower()).replace(' ', '-')
                        count = counts.get(slug, 0); counts[slug] = count + 1
                        headings.add(slug if count == 0 else slug + '-' + str(count))
                    if unquote(parsed.fragment) not in headings:
                        reason = 'unavailable_heading'
                if reason:
                    findings.append({'path': name, 'reason': reason, 'target_sha256': hashlib.sha256(target.encode()).hexdigest()})
    return findings


def final_scan(stage, privacy, exporter, approvals, repos, commits):
    manifest = {}
    for path in sorted(stage.rglob("*")):
        name = path.relative_to(stage).as_posix()
        safe_name(name)
        if path.is_symlink():
            raise Blocked("candidate_symlink")
        if not path.is_file():
            continue
        if name.startswith(PUBLIC_PERSONA_PREFIX) and name not in PUBLIC_PERSONA_FILES:
            raise Blocked("private_control_file")
        if private_path(name) or is_private_control(name) or name.startswith("backend/docs/"):
            raise Blocked("private_control_file")
        raw = path.read_bytes()
        if name in REVIEWED_ATTRIBUTION:
            if hashlib.sha256(raw).hexdigest() != REVIEWED_ATTRIBUTION[name]: raise Blocked("attribution_hash_changed")
            raw_credentials(raw.decode("utf-8"), name.removeprefix("backend/"), privacy, exporter)
        elif name in approvals:
            if hashlib.sha256(raw).hexdigest() != approvals[name]:
                raise Blocked("approved_media_hash_changed")
        else:
            if name.startswith(ICON_SVG_PREFIX) and path.suffix.lower() == ".svg":
                text = validate_static_icon_svg(raw, name)
            else:
                try:
                    text = raw.decode("utf-8")
                except UnicodeError:
                    raise Blocked("unapproved_media") from None
            if neutralize(text, privacy, repos, commits) != text:
                raise Blocked("remaining_private_provenance")
            try:
                privacy.scan(text, name.removeprefix("backend/"))
                privacy.scan(name)
            except exporter.Refusal:
                raise Blocked("privacy_scan_failed") from None
            scan_decoded(text, name.removeprefix("backend/"), privacy, exporter)
        manifest[name] = {"sha256": hashlib.sha256(raw).hexdigest(), "mode": "100755" if path.stat().st_mode & 0o111 else "100644"}
    for name in ("card.json", "profiles.json", "runtime.yaml"):
        persona = stage / (PUBLIC_PERSONA_PREFIX + name)
        template = stage / (CONTROL_PREFIX + "templates/" + name)
        if not persona.is_file() or not template.is_file() or persona.read_bytes() != template.read_bytes():
            raise Blocked("public_persona_template_mismatch")
    try:
        exporter.validate_tree(stage)
    except exporter.Refusal:
        raise Blocked("candidate_syntax_failed") from None
    return manifest


def init_isolated_git(stage, manifest, isolation):
    env = isolated_env(isolation)
    env.update({"GIT_AUTHOR_NAME": "Release Candidate", "GIT_AUTHOR_EMAIL": "noreply@invalid",
                "GIT_COMMITTER_NAME": "Release Candidate", "GIT_COMMITTER_EMAIL": "noreply@invalid",
                "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z", "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z"})
    empty = isolation / "empty-template"
    empty.mkdir()
    git_run(stage, ["init", "--quiet", "--template=" + str(empty), "--initial-branch=main", "--object-format=sha1"], env)
    git_run(stage, ["config", "--local", "core.logAllRefUpdates", "false"], env)
    names = sorted(manifest)
    paths = "".join(str(stage / name) + "\n" for name in names).encode()
    hashes = git_run(stage, ["hash-object", "-w", "--no-filters", "--stdin-paths"], env, data=paths).decode().splitlines()
    if len(hashes) != len(names):
        raise Blocked("git_object_count_mismatch")
    records = b"".join((manifest[name]["mode"] + " " + sha + "\t" + name).encode() + b"\0" for name, sha in zip(names, hashes))
    git_run(stage, ["update-index", "-z", "--index-info"], env, data=records)
    tree = git_run(stage, ["write-tree"], env).decode().strip()
    commit = git_run(stage, ["commit-tree", tree, "-m", "Sealed unapproved source candidate"], env).decode().strip()
    git_run(stage, ["update-ref", "refs/heads/main", commit], env)
    if git_run(stage, ["rev-list", "--count", "HEAD"], env).strip() != b"1":
        raise Blocked("git_ancestry_present")
    if len(git_run(stage, ["rev-list", "--parents", "-n", "1", "HEAD"], env).split()) != 1:
        raise Blocked("git_ancestry_present")
    if git_run(stage, ["remote"], env).strip() or git_run(stage, ["for-each-ref", "--format=%(refname)"], env).strip() != b"refs/heads/main":
        raise Blocked("git_unexpected_ref_or_remote")
    for name in ("objects/info/alternates", "objects/info/http-alternates", "shallow", "info/grafts", "refs/replace",
                 "logs", "FETCH_HEAD", "ORIG_HEAD", "commondir", "modules", "worktrees"):
        if (stage / ".git" / name).exists():
            raise Blocked("git_external_object_reference")
    for path in stage.rglob(".git"):
        if path != stage / ".git":
            raise Blocked("nested_git_metadata")
    reachable = {line.split()[0] for line in git_run(stage, ["rev-list", "--objects", "--all"], env).splitlines()}
    objects = set(git_run(stage, ["cat-file", "--batch-all-objects", "--batch-check=%(objectname)"], env).splitlines())
    if reachable != objects:
        raise Blocked("git_unreachable_objects")
    git_run(stage, ["fsck", "--full", "--strict", "--no-reflogs"], env)
    raw_commit = git_run(stage, ["cat-file", "commit", commit], env).decode()
    expected_identity = "Release Candidate <noreply@invalid> 946684800 +0000"
    if "author " + expected_identity + "\n" not in raw_commit or "committer " + expected_identity + "\n" not in raw_commit or "\ngpgsig " in raw_commit:
        raise Blocked("git_private_identity")
    if git_run(stage, ["status", "--porcelain", "--untracked-files=all"], env).strip():
        raise Blocked("git_worktree_mismatch")
    return {"root_commit": commit, "commits": 1, "remotes": 0, "objects": len(objects), "reachable_objects": len(reachable)}


def write_report(report, result):
    if report is None:
        return
    payload = canonical(result)
    fd, temporary = tempfile.mkstemp(prefix=".candidate-report-", dir=report.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
        os.chmod(temporary, 0o600)
        os.replace(temporary, report)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def release_body_baseline(source_html, public_html, manifest_bytes, test_bytes):
    manifest_data = json.loads(manifest_bytes)
    source_body = source_html.split("<body>", 1)[1].split('<script type="module"', 1)[0]
    baseline_key = "reviewed_body_sha256" if "reviewed_body_sha256" in manifest_data else "original_body_sha256"
    recorded_digest = manifest_data[baseline_key]
    source_digest = hashlib.sha256(source_body.encode()).hexdigest()
    # dc3a6c80 changed the roster header span to class="brand-actions".
    # Accept that exact transition while the shared source manifest retains
    # the previous digest. Remove this bridge when that baseline is updated.
    sidebar_transition = (
        baseline_key == "reviewed_body_sha256"
        and recorded_digest == "17f21b04c5777bfdea523186f8279579ba8f51b7a9080646d47bc3daa3d295fb"
        and source_digest == "ed5525e1559ad2175945baff4a66e177579f2b1323f10e88fca7d06860d25d9e"
    )
    if source_digest != recorded_digest and not sidebar_transition:
        raise Blocked("source_body_baseline_mismatch")
    public_body = public_html.split("<body>", 1)[1].split('<script type="module"', 1)[0]
    manifest_data["public_body_sha256"] = hashlib.sha256(public_body.encode()).hexdigest()
    test_text = test_bytes.decode(); old = "manifest." + baseline_key + ");"
    if test_text.count(old) != 1: raise Blocked("source_body_test_shape_changed")
    test_text = test_text.replace(old, "manifest.public_body_sha256);")
    test_text = test_text.replace("original CSS and reviewed workspace body match recorded baselines", "original CSS and sanitized public body match recorded baselines")
    test_text = test_text.replace("fixed original CSS and static body markup remain verbatim", "fixed original CSS and sanitized public body match recorded baselines")
    return (json.dumps(manifest_data, ensure_ascii=False, indent=2) + "\n").encode(), test_text.encode()


def build_canonical(source, destination, revision, *, inventory, report,
                    policy_path, source_date, rules):
    """Project verified canonical inputs into the inherited paired exporter.

    This disposable input projection is neither a second active backend nor an
    export of the private repository. Every admitted byte is inventory-bound.
    """
    source, destination = Path(source).absolute(), Path(destination).absolute()
    result = {"format_version": 1, "status": "BLOCKED", "publication_approved": False,
              "scan_passed": False, "blockers": [], "counts": {}}
    safe_report = None
    try:
        if has_symlink(source) or not source.is_dir():
            raise Blocked("invalid_source_root")
        if has_symlink(destination.parent) or not destination.parent.is_dir() or inside(destination.resolve(), source) or inside(source, destination.resolve()):
            raise Blocked("invalid_destination_location")
        if destination.exists() or destination.is_symlink():
            raise Blocked("destination_exists")
        if report is not None:
            report = Path(report).absolute()
            if has_symlink(report) or (report.exists() and not report.is_file()) or not report.parent.is_dir() or inside(report.resolve(), source) or inside(report.resolve(), destination):
                raise Blocked("invalid_report_location")
            safe_report = report
        if not re.fullmatch(r"[0-9a-f]{40}", revision):
            raise Blocked("full_revision_required")
        if inventory is None:
            raise Blocked("authenticated_inventory_required")
        if not isinstance(inventory, dict):
            inventory = json.loads(Path(inventory).read_text())
        files = parse_inventory(inventory, revision)
        controls = {n for n in files if n.startswith("deploy/org_sync/") and
                    (n.endswith("export.py") or "/templates/" in n or n.endswith("private-policy.json"))}
        controls.update({"deploy/org_sync/export.py", "sources.lock.json"})
        if policy_path is None:
            controls.add("deploy/org_sync/private-policy.json")
            policy_path = source / "deploy/org_sync/private-policy.json"
        else:
            policy_path = Path(policy_path).absolute()
            if has_symlink(policy_path) or not policy_path.is_file():
                raise Blocked("invalid_policy_path")
            if inside(policy_path, source):
                controls.add(policy_path.relative_to(source).as_posix())
        _, errors = verify_sources(source, controls, files)
        if errors:
            raise Blocked("source_verification_failed")
        marker = json.loads(regular_file(source, "sources.lock.json").read_text()).get("canonical", {})
        if marker.get("layout") != "canonical" or marker.get("path_mapping") != {
                "backend": ".", "frontend": "frontend", "mac": "mac"}:
            raise Blocked("canonical_layout_marker_invalid")
        if any(n == "backend" or n.startswith("backend/") for n in files) or (source / "backend").exists() or (source / "backend").is_symlink():
            raise Blocked("duplicate_backend_source")
        exporter = load_module(source / "deploy/org_sync/export.py", "_canonical_backend_policy")
        policy = json.loads(policy_path.read_text())
        if rules is None:
            rules = load_module(HERE / "frontend_rules.py", "_canonical_frontend_rules")
        metadata = {"frontend/" + n for n in rules.audit_metadata().get("input_paths", [])}
        mapping = {}
        def admit(target, origin):
            safe_name(target)
            if target in mapping:
                raise Blocked("duplicate_release_destination")
            mapping[target] = origin
        guides = {"tools/public_release/guides/" + n: n for n in PUBLIC_GUIDE_FILES}
        maintenance_tests = {"tests/test_public_release.py", "tests/test_superagent.py",
                             "tests/test_release_export_closure.py", "tests/test_release_mac.py"}
        for name in files:
            prefix = "tools/public_release/guides/"
            if name.startswith(prefix):
                relative = name.removeprefix(prefix)
                if relative in ROOT_FILES and legal_file(relative) and relative not in files:
                    guides[name] = relative
        for name in sorted(files):
            if name in maintenance_tests:
                continue  # Paired product root tests were never backend runtime inputs.
            if name in guides:
                admit(guides[name], name)
            elif name in controls or included_backend(name, exporter, policy):
                # Top-level private development guides are replaced by the
                # inherited, separately maintained product guides below.
                if name not in {"README.md", "AGENTS.md", "sources.lock.json"}:
                    admit("backend/" + name, name)
            elif name.startswith("frontend/") and (rules.include(name[9:]) or name in metadata):
                admit(name, name)
            elif name.startswith("mac/") or name in ROOT_FILES or name in {
                    "sources.lock.json", "tools/superagent.py", "tools/check_mcp_lifecycle.py", "tools/smoke_fixture.py"}:
                admit(name, name)
        # The lock is private provenance, never an exported runtime file.
        if "sources.lock.json" not in mapping:
            admit("sources.lock.json", "sources.lock.json")
        # Shared licenses and convergence requirements belong at artifact root.
        for name in files:
            if name in ROOT_FILES and name not in mapping:
                admit(name, name)
        if not PUBLIC_GUIDE_FILES.issubset(mapping):
            raise Blocked("public_guide_source_missing")
        used = set(mapping.values()) | controls
        snapshots, errors = verify_sources(source, used, files)
        if errors:
            result["counts"] = dict(errors)
            raise Blocked("source_verification_failed")
        with tempfile.TemporaryDirectory(prefix=".canonical-release-", dir=destination.parent) as temporary:
            workspace = Path(temporary)
            paired = workspace / "source"
            paired.mkdir()
            entries = []
            for target, origin in sorted(mapping.items()):
                path = paired / target
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(regular_file(source, origin).read_bytes())
                path.chmod(0o755 if files[origin]["mode"] == "100755" else 0o644)
                entries.append(dict(files[origin], path=target))
            projected = dict(inventory, tree=entries)
            candidate = workspace / "candidate"
            result = build(paired, candidate, revision, inventory=projected,
                           policy_path=policy_path, source_date=source_date, rules=rules)
            result["release_source_provenance"] = {
                "repository": marker.get("repository"), "source_sha": revision,
                "layout": "canonical", "path_mapping": marker["path_mapping"],
                "source_paths": mapping,
                "historical_import_pins": "sources.lock.json:sources"}
            result["excluded_canonical_source_paths"] = sorted(set(files) - used)
            if result["status"] == "SEALED_UNAPPROVED":
                current, errors = verify_sources(source, used, files)
                if errors or current != snapshots:
                    raise Blocked("source_changed_during_export")
                if destination.exists() or destination.is_symlink():
                    raise Blocked("destination_appeared")
                write_report(report, result)
                candidate.rename(destination)
    except Blocked as error:
        result.update(status="BLOCKED", scan_passed=False)
        result["blockers"] = sorted(set(result["blockers"] + [error.category]))
        result.pop("files", None)
    except Exception:
        result.update(status="BLOCKED", scan_passed=False)
        result["blockers"] = sorted(set(result["blockers"] + ["invalid_input_or_export_failure"]))
        result.pop("files", None)
    try:
        write_report(safe_report, result)
    except OSError:
        result["blockers"] = sorted(set(result["blockers"] + ["external_report_write_failed"]))
    return result


def build(source, destination, revision, *, inventory=None, report=None,
          policy_path=None, source_date=None, rules=None, layout="paired"):
    """Return a value-free review report; every candidate is unapproved.

    BLOCKED never creates destination. A fully scanned SEALED_UNAPPROVED tree
    contains no Git metadata and remains ineligible for publication.
    """
    if layout == "canonical":
        return build_canonical(source, destination, revision, inventory=inventory, report=report,
                               policy_path=policy_path, source_date=source_date, rules=rules)
    if layout != "paired":
        raise ValueError("Unsupported source layout")
    result = {"format_version": 1, "status": "BLOCKED", "publication_approved": False,
              "scan_passed": False, "blockers": [], "counts": {}}
    safe_report = None
    stage = None
    try:
        source, destination = Path(source).absolute(), Path(destination).absolute()
        if has_symlink(source) or not source.is_dir():
            raise Blocked("invalid_source_root")
        source = source.resolve()
        if has_symlink(destination.parent) or not destination.parent.is_dir() or inside(destination.resolve(), source):
            raise Blocked("invalid_destination_location")
        if report is not None:
            candidate_report = Path(report).absolute()
            if has_symlink(candidate_report) or (candidate_report.exists() and not candidate_report.is_file()) or not candidate_report.parent.is_dir() or inside(candidate_report.resolve(), source) or inside(candidate_report.resolve(), destination.resolve()):
                raise Blocked("invalid_report_location")
            safe_report = candidate_report
        if destination.exists() or destination.is_symlink():
            raise Blocked("destination_exists")
        if not re.fullmatch(r"[0-9a-f]{40}", revision):
            raise Blocked("full_revision_required")
        with tempfile.TemporaryDirectory(prefix=".public-isolation-", dir=destination.parent) as isolation_name:
            isolation = Path(isolation_name)
            env = isolated_env(isolation)
            if inventory is None:
                raise Blocked("authenticated_inventory_required")
            if not isinstance(inventory, dict):
                inventory = json.loads(Path(inventory).read_text())
            files = parse_inventory(inventory, revision)
            controls = {name for name in files if name.startswith(CONTROL_PREFIX) and (name.endswith("export.py") or "/templates/" in name or name.endswith("private-policy.json"))}
            controls.add(CONTROL_PREFIX + "export.py")
            if policy_path is None:
                controls.add(CONTROL_PREFIX + "private-policy.json")
                policy_path = source / CONTROL_PREFIX / "private-policy.json"
            else:
                policy_path = Path(policy_path).absolute()
                if has_symlink(policy_path) or not policy_path.is_file():
                    raise Blocked("invalid_policy_path")
                if inside(policy_path.resolve(), source):
                    controls.add(policy_path.resolve().relative_to(source).as_posix())
            _, errors = verify_sources(source, controls, files)
            if errors:
                result["counts"] = dict(errors)
                result["blockers"] = sorted(errors)
                raise Blocked("source_verification_failed")
            exporter = load_module(source / CONTROL_PREFIX / "export.py", "_private_backend_exporter")
            controls.update(CONTROL_PREFIX + "templates/" + name for name in exporter.REPLACED.values())
            policy = json.loads(policy_path.read_text())
            if not isinstance(policy, dict):
                raise Blocked("invalid_policy")
            privacy = exporter.Privacy(policy)
            if rules is None:
                rules = load_module(HERE / "frontend_rules.py", "_public_frontend_rules")
            metadata = rules.audit_metadata()
            if not PUBLIC_GUIDE_FILES.issubset(files):
                raise Blocked("public_guide_source_missing")
            selected = []
            for name in sorted(files):
                if name in PUBLIC_CONTEXT_TEMPLATES:
                    selected.append(name)
                    continue
                if name.startswith(CONTROL_PREFIX) or name == "sources.lock.json":
                    continue
                if is_private_control(name):
                    raise Blocked("private_control_file")
                if name.startswith("backend/") and included_backend(name[8:], exporter, policy):
                    selected.append(name)
                elif name.startswith("frontend/") and not private_path(name) and rules.include(name[9:]):
                    selected.append(name)
                elif name in PUBLIC_GUIDE_FILES or name in ROOT_FILES or name in {"tools/superagent.py", "tools/check_mcp_lifecycle.py", "tools/smoke_fixture.py"} or name.startswith("mac/"):
                    selected.append(name)
            exclusions = {}
            for name in sorted(set(files) - set(selected)):
                if name.startswith(CONTROL_PREFIX): category = "private_export_policy_and_control"
                elif name == "sources.lock.json": category = "private_source_provenance"
                elif name.startswith(".github/"): category = "source_ci_configuration"
                elif name.startswith("backend/vps/"): category = "unselected_deployment_snapshot_or_legacy_runtime_review"
                elif name.startswith("frontend/tests/"): category = "unselected_test_or_historical_evidence"
                elif name.startswith("backend/docs/") or name.startswith("docs/"): category = "private_or_historical_documentation"
                elif name.startswith("backend/engineering/"): category = "unselected_engineering_test_or_documentation"
                elif name.startswith("frontend/"): category = "unselected_frontend_source_or_evidence_review"
                else: category = "unselected_source_or_evidence_review"
                exclusions[name] = category
            used = set(selected) | controls | {"frontend/" + name for name in metadata.get("input_paths", [])}
            if "sources.lock.json" in files:
                used.add("sources.lock.json")
            snapshots, errors = verify_sources(source, used, files)
            if errors:
                result["counts"] = dict(errors)
                result["blockers"] = sorted(errors)
                raise Blocked("source_verification_failed")
            repos, commits = provenance_values(source, files, revision, policy)
            approvals = binary_approvals(policy)
            transformed = {}
            errors = Counter()
            guide_scan_findings = []
            for name in selected:
                try:
                    if privacy.sanitize(name) != name:
                        raise Blocked("private_filename_requires_review")
                    privacy.scan(name)
                    transformed[name] = inspect_text(source / name, name, privacy, exporter, rules, repos, commits, approvals)
                except Blocked as error:
                    errors[error.category] += 1
                    if name in PUBLIC_GUIDE_FILES:
                        guide_scan_findings.append({'path': name, 'reason': error.category})
                except exporter.Refusal:
                    errors["privacy_scan_failed"] += 1
                    if name in PUBLIC_GUIDE_FILES:
                        guide_scan_findings.append({'path': name, 'reason': 'privacy_scan_failed'})
            if errors:
                result["counts"] = dict(errors)
                result["blockers"] = sorted(errors)
                if guide_scan_findings:
                    result['guide_findings'] = guide_scan_findings
                raise Blocked("content_review_required")
            # Keep the recorded source baseline and verify it before deriving a
            # separate release baseline for the intentionally sanitized body.
            manifest_name = "frontend/web/shell/import-manifest.json"
            html_name = "frontend/index.html"
            test_name = "frontend/tests/integration/i0/import.test.mjs"
            if all(n in transformed for n in (manifest_name, html_name, test_name)):
                transformed[manifest_name], transformed[test_name] = release_body_baseline(
                    (source / html_name).read_text(), transformed[html_name].decode(),
                    transformed[manifest_name], transformed[test_name])
            if source_date is None:
                source_date = inventory.get("source_main_commit_date")
            # Required by the inherited exporter. This metadata is removed before
            # scanning or committing the candidate; never invent a source date.
            if not source_date:
                raise Blocked("source_date_required")
            stage = Path(tempfile.mkdtemp(prefix=".public-candidate-", dir=destination.parent))
            stage.chmod(0o700)
            backend_names = [name[8:] for name in selected if name.startswith("backend/") and name[8:] not in PORTABLE_VPS and name not in REVIEWED_ATTRIBUTION and name not in PUBLIC_CONTEXT_TEMPLATES]
            # The inherited producer may leave sibling staging artifacts with
            # private provenance. Contain all of its work outside the candidate
            # and admit only its completed, specifically named output tree.
            backend_output = isolation / "backend-output"
            try:
                exporter.export(source=source / "backend", destination=backend_output, sha=revision,
                                progress={"source_sha": revision, "source_main_commit_date": source_date, "pull_requests": []},
                                policy=policy, names=backend_names)
            except exporter.Refusal:
                raise Blocked("backend_export_refused") from None
            if backend_output.is_symlink() or not backend_output.is_dir():
                raise Blocked("invalid_backend_output")
            backend_output.rename(stage / "backend")
            shutil.rmtree(stage / "backend/docs", ignore_errors=True)
            (stage / "backend" / exporter.MANIFEST).unlink(missing_ok=True)
            # Apply the independently preflighted bytes after backend export, so
            # provenance cannot survive its intentional source-URL protection.
            for name, data in transformed.items():
                if name.startswith("backend/"):
                    # Preserve the backend exporter's portable historical fixture
                    # rewrite; all other bytes share the preflight transform.
                    target = stage / name
                    if target.exists() and name == "backend/adapters/flight_compare/tests/test_profile.py":
                        data = neutralize(target.read_text(), privacy, repos, commits).encode()
                write_candidate_file(stage, name, data, 0o755 if files[name]["mode"] == "100755" else 0o644)
            for name, text in rules.generated_files(source / "frontend").items():
                safe_name(name)
                if legal_file(name):
                    raise Blocked("attribution_requires_review")
                write_candidate_file(stage, "frontend/" + name, text.encode())
            portable_dockerfile = """FROM node:22-bookworm-slim AS deps
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates python3 make g++ && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY vps/opt-assisthub/collector/package.json vps/opt-assisthub/collector/package-lock.json ./
RUN npm ci --omit=dev
WORKDIR /adapters/spool-node
COPY adapters/spool-node/package.json adapters/spool-node/package-lock.json ./
RUN npm ci --omit=dev
FROM node:22-bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=deps --chown=node:node /app/node_modules ./node_modules
COPY --from=deps --chown=node:node /adapters/spool-node/node_modules /adapters/spool-node/node_modules
COPY --chown=node:node vps/opt-assisthub/collector/package.json vps/opt-assisthub/collector/collector.mjs ./
COPY --chown=node:node adapters/spool-node/package.json adapters/spool-node/spool.mjs /adapters/spool-node/
USER node
CMD ["node", "collector.mjs"]
"""
            portable_inputs = ("backend/vps/opt-assisthub/collector/collector.mjs", "backend/vps/opt-assisthub/collector/package.json", "backend/vps/opt-assisthub/collector/package-lock.json", "backend/adapters/spool-node/spool.mjs", "backend/adapters/spool-node/package.json", "backend/adapters/spool-node/package-lock.json")
            if all(name in transformed for name in portable_inputs):
                write_candidate_file(stage, "backend/vps/opt-assisthub/collector/Dockerfile.portable", portable_dockerfile.encode())
            write_candidate_file(stage, "backend/README.md", BACKEND_README.encode())
            write_candidate_file(stage, "release-layout.json", canonical({
                "format_version": 1, "layout": "paired", "path_mapping": {
                    "backend": "backend", "frontend": "frontend", "mac": "mac"}}))
            guide_findings = guide_link_findings(stage)
            if guide_findings:
                result['guide_findings'] = guide_findings
                raise Blocked('public_guide_link_unavailable')
            # Backend neutral templates also receive strict monorepo provenance
            # treatment; attribution files may never be modified here.
            for path in (stage / "backend").rglob("*"):
                if path.is_file() and path.relative_to(stage).as_posix() not in approvals and path.relative_to(stage).as_posix() not in REVIEWED_ATTRIBUTION:
                    before = path.read_bytes()
                    after = neutralize(before.decode(), privacy, repos, commits).encode()
                    if legal_file(path.name) and before != after:
                        raise Blocked("attribution_requires_review")
                    if before != after:
                        path.write_bytes(after)
            manifest = final_scan(stage, privacy, exporter, approvals, repos, commits)
            current, errors = verify_sources(source, used, files)
            if errors or current != snapshots:
                raise Blocked("source_changed_during_export")
            git_report = {"created": False, "reason": "no Git operations; coordinator owns repository creation"}
            blockers = ["publication_not_approved", "license_scope_review_required", "runtime_scope_review_required",
                        "documentation_semantic_review_required"]
            if set(manifest) & set(approvals):
                blockers.append("binary_media_review_required")
            if not any(name in manifest for name in ("LICENSE", "LICENSE.md", "LICENSE.txt", "LICENCE", "COPYING")):
                blockers.append("missing_root_license")
            for category in metadata.get("blockers", []):
                if not isinstance(category, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,100}", category):
                    raise Blocked("invalid_review_category")
                blockers.append(category)
            result.update({"status": "SEALED_UNAPPROVED", "scan_passed": True,
                           "blockers": sorted(set(blockers)), "counts": {"files": len(manifest), "source_files_verified": len(used)},
                           "files": manifest, "git": git_report, "excluded_source_paths": exclusions})
            result['public_guide_source_map'] = {name: {'source_sha256': snapshots[name][0], 'output_sha256': manifest[name]['sha256']} for name in sorted(PUBLIC_GUIDE_FILES)}
            if destination.exists() or destination.is_symlink():
                raise Blocked("destination_appeared")
            # A report failure must leave only the removable private staging
            # directory, never an apparently reviewable destination.
            write_report(safe_report, result)
            stage.rename(destination)
            stage = None
    except Blocked as error:
        result["status"] = "BLOCKED"
        result["scan_passed"] = False
        result["blockers"] = sorted(set(result["blockers"] + [error.category]))
        result.pop("files", None)
        result.pop("git", None)
    except Exception:
        result["status"] = "BLOCKED"
        result["scan_passed"] = False
        result["blockers"] = sorted(set(result["blockers"] + ["invalid_input_or_export_failure"]))
        result.pop("files", None)
        result.pop("git", None)
    finally:
        if stage is not None and stage.exists():
            shutil.rmtree(stage)
    try:
        write_report(safe_report, result)
    except OSError:
        result["blockers"] = sorted(set(result["blockers"] + ["external_report_write_failed"]))
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--layout", choices=("paired", "canonical"), default="paired")
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--inventory", type=Path, help="Complete, untruncated remote Git tree JSON")
    parser.add_argument("--source-date", help="Exact ISO commit date; required with an inventory lacking it")
    parser.add_argument("--policy", type=Path, help="Private source-side policy; never copied")
    parser.add_argument("--report", type=Path, required=True, help="Review report outside source and candidate")
    args = parser.parse_args(argv)
    result = build(args.source, args.destination, args.revision, inventory=args.inventory,
                   source_date=args.source_date, policy_path=args.policy, report=args.report, layout=args.layout)
    print(json.dumps({"status": result["status"], "blockers": result["blockers"], "counts": result["counts"]}, sort_keys=True))
    return 2 if result["status"] == "SEALED_UNAPPROVED" else 1


if __name__ == "__main__":
    sys.exit(main())
