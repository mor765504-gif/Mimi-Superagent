#!/usr/bin/env python3
"""Build a sealed, unapproved local snapshot. Never publish or reuse Git history.

The source-side policy, exporter and this tool remain private. Diagnostics use
fixed categories and counts; an external report contains only candidate hashes.
"""
from __future__ import annotations

import argparse
import base64
import binascii
from collections import Counter
import hashlib
import html
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from urllib.parse import unquote, urlsplit


HERE = Path(__file__).resolve().parent
CONTROL_PREFIX = "backend/deploy/org_sync/"
CONTROL_NAMES = {"private-policy.json", "sources.lock.json", "SYNC_PROGRESS.md", "SYNC_REPORT.json", ".org-sync-manifest.json"}
MEDIA_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp", ".svg", ".pdf", ".woff", ".woff2", ".ttf", ".eot", ".mp3", ".mp4", ".wav", ".ogg", ".zip", ".gz"}
PRIVATE_PARTS = {".claude", ".local", ".venv", "venv", "node_modules", "__pycache__", "evidence", "history", "captured", "captures", "internal", "internal_notes", "internal-notes", "private"}
ROOT_FILES = {".gitignore", "requirements-convergence.txt", "LICENSE", "LICENSE.md", "LICENSE.txt", "LICENCE", "NOTICE", "NOTICE.md", "AUTHORS", "COPYING"}
ROOT_README = """# Paired application source candidate

This is a sealed local review candidate containing the backend and frontend.
It is unapproved for publication or redistribution. Review the separate release
report, dependency notices, runtime configuration, and permissions before use.

- `backend/` contains backend services, integrations, and operational modules.
- `frontend/` contains the web interface and its local application server.

Set credentials and deployment-specific configuration in your own environment.
No source repository history or release approval accompanies this snapshot.
"""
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


def included_backend(name, exporter, policy):
    p = safe_name(name)
    if private_path(name) or p.parts[0] in {"docs", "engineering", ".claude"}:
        return False
    return ((len(p.parts) == 1 and name in exporter.ROOT_FILES) or
            (len(p.parts) > 1 and p.parts[0] in exporter.ROOTS)) and not exporter.excluded(name, policy)


def is_private_control(name):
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


def inspect_text(path, name, privacy, exporter, rules, repos, commits, approvals):
    raw = path.read_bytes()
    if name in approvals:
        if hashlib.sha256(raw).hexdigest() != approvals[name]:
            raise Blocked("approved_media_hash_changed")
        return raw
    if path.suffix.lower() in MEDIA_SUFFIXES:
        raise Blocked("unapproved_media")
    relative = name.removeprefix("backend/") if name.startswith("backend/") else name
    try:
        text = exporter.read_text(path, relative)
    except exporter.Refusal:
        raise Blocked("unapproved_media_or_file_type") from None
    raw_credentials(text, relative, privacy, exporter)
    result = neutralize(text, privacy, repos, commits)
    if name.startswith("frontend/"):
        result = rules.transform(name.removeprefix("frontend/"), result)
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


def final_scan(stage, privacy, exporter, approvals, repos, commits):
    manifest = {}
    for path in sorted(stage.rglob("*")):
        name = path.relative_to(stage).as_posix()
        safe_name(name)
        if path.is_symlink():
            raise Blocked("candidate_symlink")
        if not path.is_file():
            continue
        if private_path(name) or is_private_control(name) or name.startswith("backend/docs/") or name.startswith("backend/engineering/"):
            raise Blocked("private_control_file")
        raw = path.read_bytes()
        if name in approvals:
            if hashlib.sha256(raw).hexdigest() != approvals[name]:
                raise Blocked("approved_media_hash_changed")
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


def build(source, destination, revision, *, inventory=None, report=None,
          policy_path=None, source_date=None, rules=None):
    """Return a value-free review report; every candidate is unapproved.

    BLOCKED never creates destination. A fully scanned SEALED_UNAPPROVED tree
    has isolated Git ancestry but remains ineligible for publication.
    """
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
            git_mode = inventory is None
            if git_mode:
                inventory, source_date = checkout_inventory(source, revision, env)
            elif not isinstance(inventory, dict):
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
            selected = []
            for name in sorted(files):
                if name.startswith(CONTROL_PREFIX) or name == "sources.lock.json":
                    continue
                if is_private_control(name):
                    raise Blocked("private_control_file")
                if name.startswith("backend/") and included_backend(name[8:], exporter, policy):
                    selected.append(name)
                elif name.startswith("frontend/") and not private_path(name) and rules.include(name[9:]):
                    selected.append(name)
                elif name in ROOT_FILES:
                    selected.append(name)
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
            for name in selected:
                try:
                    if privacy.sanitize(name) != name:
                        raise Blocked("private_filename_requires_review")
                    privacy.scan(name)
                    transformed[name] = inspect_text(source / name, name, privacy, exporter, rules, repos, commits, approvals)
                except Blocked as error:
                    errors[error.category] += 1
                except exporter.Refusal:
                    errors["privacy_scan_failed"] += 1
            if errors:
                result["counts"] = dict(errors)
                result["blockers"] = sorted(errors)
                raise Blocked("content_review_required")
            if source_date is None:
                source_date = inventory.get("source_main_commit_date")
            # Required by the inherited exporter. This metadata is removed before
            # scanning or committing the candidate; never invent a source date.
            if not source_date:
                raise Blocked("source_date_required")
            stage = Path(tempfile.mkdtemp(prefix=".public-candidate-", dir=destination.parent))
            stage.chmod(0o700)
            backend_names = [name[8:] for name in selected if name.startswith("backend/")]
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
            write_candidate_file(stage, "README.md", ROOT_README.encode())
            write_candidate_file(stage, "backend/README.md", BACKEND_README.encode())
            # Backend neutral templates also receive strict monorepo provenance
            # treatment; attribution files may never be modified here.
            for path in (stage / "backend").rglob("*"):
                if path.is_file() and path.relative_to(stage).as_posix() not in approvals:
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
            if git_mode:
                checkout_inventory(source, revision, env)
            git_report = init_isolated_git(stage, manifest, isolation)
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
                           "files": manifest, "git": git_report})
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
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--inventory", type=Path, help="Complete, untruncated remote Git tree JSON")
    parser.add_argument("--source-date", help="Exact ISO commit date; required with an inventory lacking it")
    parser.add_argument("--policy", type=Path, help="Private source-side policy; never copied")
    parser.add_argument("--report", type=Path, required=True, help="Review report outside source and candidate")
    args = parser.parse_args(argv)
    result = build(args.source, args.destination, args.revision, inventory=args.inventory,
                   source_date=args.source_date, policy_path=args.policy, report=args.report)
    print(json.dumps({"status": result["status"], "blockers": result["blockers"], "counts": result["counts"]}, sort_keys=True))
    return 2 if result["status"] == "SEALED_UNAPPROVED" else 1


if __name__ == "__main__":
    sys.exit(main())
