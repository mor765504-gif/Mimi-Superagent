#!/usr/bin/env python3
"""Deterministic, fail-closed public snapshot builder. Standard library only.

Only this source-side tool reads private-policy.json. Never copy its directory.
Errors deliberately contain categories/counts, never file contents or matched values.
"""
from __future__ import annotations

import argparse
import ast
import fnmatch
import hashlib
import ipaddress
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
MANIFEST = '.org-sync-manifest.json'
# Resource bounds apply to source files, templates and generated artifact bytes.
# Deliberately fixed here: untrusted export input cannot raise its own limits.
MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_TOTAL_BYTES = 512 * 1024 * 1024
MAX_TRACKED_FILES = 100000
ROOTS = frozenset(('adapters', 'attendance', 'bridge', 'core', 'db', 'deploy',
                   'docs', 'engineering', 'finance', 'infra', 'ops',
                   'spec_examples', 'sre', 'tests', '.claude', '.github'))
ROOT_FILES = frozenset(('README.md', 'AGENTS.md', '.gitignore', 'LICENSE', 'LICENSE.md',
                        'NOTICE', 'pyproject.toml', 'requirements.txt', 'Makefile'))
TEXT_SUFFIXES = frozenset(('.py', '.pyi', '.js', '.mjs', '.cjs', '.ts', '.tsx', '.jsx',
    '.json', '.jsonl', '.yaml', '.yml', '.toml', '.ini', '.cfg', '.conf', '.sql',
    '.md', '.txt', '.rst', '.html', '.css', '.sh', '.bash', '.zsh', '.xml', '.svg',
    '.csv', '.tsv', '.service', '.timer', '.socket', '.caddy', '.list', '.patch',
    '.fragment', '.example', '.sample', '.template', '.cs', '.swift', '.lock', '.rules', '.env', '.path', '.mmd', '.mmd', '.nft', '.path'))
EXCLUDES = (
    'deploy/org_sync/**', '.github/workflows/**', 'vps/**', '**/__pycache__/**', '**/*.pyc',
    '**/node_modules/**', '**/.git/**', '**/.env', '**/.env.*', '**/*.pem',
    '**/*.key', '**/*.p12', '**/*.db', '**/*.sqlite*', '**/state.json',
    '**/auth.json', '**/credentials.json', '**/cookies.json', '**/storage_state.json',
    '**/raw/**', '**/captures/**', '**/private/**', '**/.DS_Store',
    'docs/evidence/**', 'docs/history/baseline/**', 'docs/SERVER_STATE.md',
    'infra/docs/production-state.md', 'deploy/hermes/persona/provenance.json',
    'deploy/hermes/persona/evals/cases.jsonl', 'deploy/hermes/persona/evals/REPORT*',
    'deploy/hermes/persona/evals/prompts.md',
    'adapters/link_intake/tests/fixtures/douyin/public-shell-20261013*', '**/captured/**',
)
REPLACED = {
    'README.md': 'README.md',
    '.org-sync-fixtures/legacy-persona-profiles.json': 'legacy-profiles.json',
    'docs/release/ORG_SYNC.md': 'ORG_SYNC.md',
    'deploy/hermes/persona/card.json': 'card.json',
    'deploy/hermes/persona/profiles.json': 'profiles.json',
    'deploy/hermes/persona/runtime.yaml': 'runtime.yaml',
    'deploy/hermes/SOUL.md': 'SOUL.md',
}
IPV4 = re.compile(r'(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])')
EMAIL = re.compile(r'(?<![\w.+-])[\w.+-]+@(?:[\w-]+\.)+[A-Za-z]{2,}\b')
URL = re.compile(r'https?://[^\s<>\x22\x27`\\]+')
HOME = re.compile(r'/(?:Users|home)/[A-Za-z0-9_.-]+')
AUTH_ID = re.compile(r'\b(?:(?:ou_|oc_|on_|cli_)[0-9a-f]{16,}|(?:ww|wx)[0-9a-f]{16})\b', re.I)
SECRET = re.compile(
    r'-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|'
    r'\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{30,}|'
    r'AKIA[A-Z0-9]{16}|ASIA[A-Z0-9]{16}|'
    r'sk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}|xox[baprs]-[A-Za-z0-9-]{15,})\b|'
    r'\beyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{12,}\b', re.I)
ASSIGNMENT = re.compile(
    r'''(?ix)(?<![a-z0-9_])(?:[\x22\x27]?(?:[a-z0-9_]*(?:api_key|api_secret|access_token|refresh_token|client_secret|password|passwd|authorization|auth_token|subscription_url)[a-z0-9_]*)[\x22\x27]?\s*[:=]\s*)([\x22\x27])([^\r\n\x22\x27]{8,})\1''')
OPAQUE = re.compile(r'(?i)\b(?:bearer|basic)\s+[A-Za-z0-9_+/=-]{20,}|'
                    r'(?:postgres(?:ql)?|mysql|redis)://[^\s/]+:[^\s/@]+@')
SUBSCRIPTION = re.compile(r'(?i)(?:https?://[^\s\x22\x27<>]+/(?:sub(?:scribe|scription)?|api/v1/client/subscribe)[/?][^\s\x22\x27<>]+|(?:ss|ssr|vmess|vless|trojan|hysteria2?)://[^\s\x22\x27<>]+)')


class Refusal(Exception):
    """Safe, value-free diagnostics."""


def stop_check():
    for p in (Path.home()/'.control-plane/failover/STOP_REQUESTED',
              HERE.parents[2]/'control/failover/STOP_REQUESTED'):
        if p.exists():
            raise Refusal('STOP_REQUESTED')


def canonical_json(obj):
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2) + '\n').encode()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def safe_path(name):
    if (not isinstance(name, str) or not name or '\\' in name or ':' in name or
            any(ord(c) < 32 or ord(c) == 127 for c in name)):
        raise Refusal('unsafe path')
    p = PurePosixPath(name)
    if (not p.parts or p.is_absolute() or name != p.as_posix() or
            any(x in ('', '.', '..') or x.rstrip(' .').casefold() == '.git' for x in p.parts)):
        raise Refusal('unsafe path')
    return p


def checked_file(root, name):
    p = safe_path(name)
    current = root
    for part in p.parts:
        current = current / part
        if current.is_symlink():
            raise Refusal('symlink')
    if not current.is_file() or not stat.S_ISREG(current.stat().st_mode):
        raise Refusal('nonregular or missing file')
    return current


def public_ip(value):
    try:
        ip = ipaddress.IPv4Address(value)
        return ip.is_loopback or ip.is_unspecified or any(ip in ipaddress.ip_network(n) for n in
            ('192.0.2.0/24', '198.51.100.0/24', '203.0.113.0/24'))
    except ValueError:
        # Version numbers and invalid addresses are not IP addresses.
        return True


def example_value(value):
    """Explicit placeholders only; unknown long credentials must never be masked."""
    return (value.startswith(('${', '{{', '<', 'os.environ', 'process.env')) or
            bool(re.fullmatch(r'(?i)(?:example|test|fake|fixture|dummy|sample|synthetic|your|replace|changeme|redacted|placeholder)(?:[-_ :a-z0-9./${}<>]*)', value)) or
            bool(re.fullmatch(r'[Xx*._-]+', value)))


def email_example(value):
    host = value.rsplit('@', 1)[-1].lower()
    return (value in ('worker@one.service', 'tworker@one.service') or (host.endswith('.service') and 'hermes-gateway@' in value) or host in ('example.com', 'example.org', 'example.net', 'example.edu') or
            host.endswith(('.example', '.invalid', '.test', '.example.edu', '.example.com', '.example.org')))


def subscription_example(value):
    """Only reserved/example hosts qualify; query fragments cannot grant an exception."""
    try:
        host = (urlsplit(value).hostname or '').lower().rstrip('.')
    except ValueError:
        return False
    return (host in ('example.com', 'example.org', 'example.net', 'example.edu') or
            host.endswith(('.example', '.invalid', '.test', '.example.com',
                           '.example.org', '.example.net', '.example.edu')) or
            bool(re.fullmatch(r'\$\{[a-z0-9_]+\}|<[a-z0-9_]+>|\{\{[a-z0-9_]+\}\}', host)))


class Privacy:
    def __init__(self, policy):
        if not isinstance(policy, dict):
            raise Refusal('invalid privacy policy')
        for key in ('allowed_homes', 'exclude_patterns', 'forbidden_patterns', 'forbidden_values',
                    'public_attribution_emails', 'public_example_emails', 'public_network_addresses'):
            values = policy.get(key, [])
            if not isinstance(values, list) or any(not isinstance(v, str) or not v for v in values):
                raise Refusal('invalid privacy policy list')
        self.policy = policy
        self.replacements = policy.get('replacements', {})
        if (not isinstance(self.replacements, dict) or
                any(not isinstance(k, str) or not k or not isinstance(v, str) or k == v
                    for k, v in self.replacements.items())):
            raise Refusal('invalid replacement policy')
        binary = policy.get('public_binary_fixtures', {})
        literals = policy.get('reviewed_synthetic_literals', {})
        if not isinstance(binary, dict) or not isinstance(literals, dict):
            raise Refusal('invalid exact-content policy')
        for name, value in binary.items():
            safe_path(name)
            if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{64}', value):
                raise Refusal('invalid public fixture digest')
        for name, values in literals.items():
            safe_path(name)
            if not isinstance(values, list) or any(not isinstance(v, str) or not v for v in values):
                raise Refusal('invalid synthetic literal policy')
        patterns = policy.get('replacement_patterns', [])
        if (not isinstance(patterns, list) or
                any(not isinstance(rule, dict) or not isinstance(rule.get('pattern'), str) or
                    not isinstance(rule.get('replacement'), str) for rule in patterns)):
            raise Refusal('invalid replacement pattern policy')
        try:
            for pattern in policy.get('forbidden_patterns', []):
                re.compile(pattern)
            for rule in patterns:
                # Compile replacement backreferences too; their exceptions can
                # contain private policy strings, even when the pattern is valid.
                re.compile(rule['pattern']).sub(rule['replacement'], '')
        except (re.error, IndexError):
            raise Refusal('invalid privacy policy pattern') from None
        self.allowed_homes = set(policy.get('allowed_homes', ['/Users/Shared', '/Users/runner', '/Users/fixture', '/home/mimi', '/home/fixture']))
        self.source_repo = policy.get('source_repository', '')
        if (not isinstance(self.source_repo, str) or
                self.source_repo and not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', self.source_repo)):
            raise Refusal('invalid source repository')

    def email_public(self, value):
        return email_example(value) or value in self.policy.get('public_attribution_emails', []) or value in self.policy.get('public_example_emails', [])

    def ip_public(self, value):
        return public_ip(value) or value in self.policy.get('public_network_addresses', [])

    def without_provenance(self, text):
        if not self.source_repo:
            return text
        # Owner login is allowed exclusively within exact source GitHub URLs.
        pattern = r'https://github\.com/' + re.escape(self.source_repo) + r'(?=$|[/#?\s<>"\x27`\\)\]])'
        return re.sub(pattern, 'https://github.com/source/project', text)

    def sanitize(self, text):
        # Protect only the allowed URL occurrences, not arbitrary owner text.
        urls = {}
        def protect(m):
            value = m.group()
            if self.source_repo and (value == 'https://github.com/'+self.source_repo or
                                     any(value.startswith('https://github.com/'+self.source_repo+suffix) for suffix in ('/', '?', '#', ')', ']'))):
                marker = '\x01PROVENANCE' + str(len(urls)) + '\x02'
                prefix = 'https://github.com/' + self.source_repo
                urls[marker] = prefix
                return marker + value[len(prefix):]
            return value
        text = URL.sub(protect, text)
        for old in sorted(self.replacements, key=lambda s: (-len(s), s)):
            text = text.replace(old, self.replacements[old])
        for rule in self.policy.get('replacement_patterns', []):
            text = re.sub(rule['pattern'], rule['replacement'], text)
        text = IPV4.sub(lambda m: m.group() if self.ip_public(m.group()) else '192.0.2.10', text)
        # Emails and home paths are PII, not credentials. Neutralize unknown personal PII.
        text = EMAIL.sub(lambda m: m.group() if self.email_public(m.group()) else 'user@example.invalid', text)
        text = HOME.sub(lambda m: m.group() if m.group() in self.allowed_homes else '/home/mimi', text)
        for marker, value in urls.items():
            text = text.replace(marker, value)
        return text

    def credential_text(self, text, name=None):
        # Exact reviewed synthetic literals only, scoped to a single source file.
        # New values in any file still pass through every credential rule.
        for literal in sorted(self.policy.get('reviewed_synthetic_literals', {}).get(name, []), key=len, reverse=True):
            text = text.replace(literal, ''.join('\n' if c == '\n' else ' ' for c in literal))
        return text

    def scan(self, text, name=None):
        text = self.without_provenance(text)
        if any(v in text for v in self.replacements):
            raise Refusal('known private value')
        if any(v in text for v in self.policy.get('forbidden_values', [])):
            raise Refusal('forbidden private value')
        credentials = self.credential_text(text, name)
        if SECRET.search(credentials) or OPAQUE.search(credentials):
            raise Refusal('credential signature')
        for m in ASSIGNMENT.finditer(credentials):
            if not example_value(m.group(2)):
                raise Refusal('unknown credential literal')
        for m in AUTH_ID.finditer(text):
            if not example_value(m.group()) and not any(x in m.group().lower() for x in ('fixture', 'example', 'synthetic')):
                raise Refusal('unknown auth identifier')
        for m in SUBSCRIPTION.finditer(credentials):
            if not subscription_example(m.group()):
                raise Refusal('subscription URL')
        if any(m.group() not in self.allowed_homes for m in HOME.finditer(text)):
            raise Refusal('private home path')
        if any(not self.ip_public(m.group()) for m in IPV4.finditer(text)):
            raise Refusal('private network address')
        if any(not self.email_public(m.group()) for m in EMAIL.finditer(text)):
            raise Refusal('personal email')
        for pattern in self.policy.get('forbidden_patterns', []):
            if re.search(pattern, text):
                raise Refusal('private identifier pattern')


def excluded(name, policy):
    # Keep generic tests/templates and session/evidence/profile implementation code.
    if name in REPLACED:
        return True
    if name in policy.get('public_binary_fixtures', {}):
        return False
    patterns = EXCLUDES + tuple(policy.get('exclude_patterns', []))
    if PurePosixPath(name).name in ('.env.example', '.env.sample', '.env.template'):
        patterns = tuple(p for p in patterns if p != '**/.env.*')
    return any(fnmatch.fnmatchcase(name, pat) for pat in patterns)


def read_bounded(path):
    if path.stat().st_size > MAX_FILE_BYTES:
        raise Refusal('file size limit')
    with path.open('rb') as stream:
        data = stream.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise Refusal('file size limit')
    return data


def read_text(path, name):
    if path.suffix.lower() not in TEXT_SUFFIXES and path.name not in (
        'Dockerfile', 'Makefile', 'LICENSE', 'NOTICE', 'RUN', '.gitignore', '.dockerignore',
        '.gitattributes', 'LICENCE-ACL4SSR', 'COPYING', 'AUTHORS', 'requirements', '.env.example', 'Caddyfile', 'runcaihub-healthcheck', 'SHA256SUMS'):
        raise Refusal('unknown file type')
    try:
        data = read_bounded(path)
        if b'\0' in data or any(c < 9 or 13 < c < 32 for c in data):
            raise Refusal('nontext file')
        return data.decode('utf-8')
    except UnicodeError:
        raise Refusal('nontext file') from None


def tracked_paths(source, supplied=None):
    if supplied is not None:
        if not isinstance(supplied, list) or any(not isinstance(n, str) for n in supplied):
            raise Refusal('invalid tracked inventory')
        names = supplied
    else:
        result = subprocess.run(['git', '-C', str(source), 'ls-files', '-z', '--cached'],
                                capture_output=True, check=True)
        names = result.stdout.decode('utf-8').split('\0')
        names = [n for n in names if n]
    if len(names) > MAX_TRACKED_FILES:
        raise Refusal('inventory count limit')
    if len(names) != len(set(names)):
        raise Refusal('duplicate tracked path')
    for name in names:
        safe_path(name)
    return sorted(names)


def progress_document(data, sha, source_date):
    if isinstance(data, list):
        prs = data
    elif isinstance(data, dict):
        prs = data.get('pull_requests', data.get('prs', []))
        recorded = data.get('source_sha', sha)
        if recorded != sha:
            raise Refusal('progress source mismatch')
        source_date = data.get('source_main_commit_date', data.get('source_date', source_date))
    else:
        raise Refusal('invalid progress JSON')
    if not source_date or not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:Z|[+-]\d\d:\d\d)', source_date):
        raise Refusal('source main commit date required')
    if not isinstance(prs, list):
        raise Refusal('invalid PR list')
    lines = ['# Source sync progress', '', f'Source main SHA: `{sha}`',
             f'Source main commit date: {source_date}', '',
             'This is supplied GitHub metadata at export time. Unmerged work is not integrated.',
             'Merged status alone establishes neither runtime deployment nor overall RC acceptance.',
             '', '| PR | Title | State | URL |', '|---|---|---|---|']
    seen = set()
    for pr in sorted(prs, key=lambda p: p['number'], reverse=True):
        number, title, state, url = (pr[k] for k in ('number', 'title', 'state', 'url'))
        if type(number) is not int or number <= 0 or number in seen or state not in ('OPEN', 'MERGED', 'CLOSED'):
            raise Refusal('invalid PR metadata')
        seen.add(number)
        if not isinstance(title, str) or not re.fullmatch(r'https://github\.com/[\w.-]+/[\w.-]+/pull/'+str(number), url):
            raise Refusal('invalid PR URL or title')
        title = title.replace('|', '\\|').replace('\r', ' ').replace('\n', ' ').replace('<', '&lt;').replace('>', '&gt;')
        lines.append(f'| #{number} | {title} | {state} | {url} |')
    return '\n'.join(lines) + '\n'


def validate_tree(root):
    """Parse exported Python without executing it, and syntax-check shell scripts."""
    for p in sorted(root.rglob('*')):
        if not p.is_file():
            continue
        if p.suffix == '.py':
            try:
                ast.parse(p.read_text(encoding='utf-8'))
            except (SyntaxError, UnicodeError):
                raise Refusal('exported Python syntax') from None
        if p.suffix in ('.sh', '.bash'):
            result = subprocess.run(['bash', '-n', str(p)], capture_output=True)
            if result.returncode:
                raise Refusal('exported shell syntax')


def export(source, destination, sha, progress, policy, names=None, source_date=None):
    stop_check()
    if not re.fullmatch(r'[0-9a-f]{40}', sha):
        raise Refusal('full source SHA required')
    source, destination = Path(source), Path(destination)
    if source.is_symlink() or not source.is_dir():
        raise Refusal('source must be a real checkout')
    if destination.exists() or destination.is_symlink():
        raise Refusal('destination must not exist')
    if not destination.parent.is_dir() or destination.parent.is_symlink():
        raise Refusal('destination parent must exist')
    source = source.resolve()
    parent = destination.parent.resolve()
    if parent == source or source in parent.parents:
        raise Refusal('destination inside source')
    privacy = Privacy(policy)
    if names is None:
        actual = subprocess.check_output(['git', '-C', str(source), 'rev-parse', 'HEAD'], text=True).strip()
        if actual != sha:
            raise Refusal('source checkout does not match declared SHA')
        for args in (['diff', '--quiet'], ['diff', '--cached', '--quiet']):
            if subprocess.run(['git', '-C', str(source), *args], capture_output=True).returncode:
                raise Refusal('source tracked files are not clean')
    paths = tracked_paths(source, names)
    if any(PurePosixPath(name).parts[0] in ('backend', 'frontend') for name in paths):
        raise Refusal('component-relative inventory required')
    if source_date is None and isinstance(progress, list) and names is None:
        source_date = subprocess.check_output(['git', '-C', str(source), 'show', '-s', '--format=%cI', sha], text=True).strip()
    # Excluded private snapshots are never read; included files are checked below.
    stage = Path(tempfile.mkdtemp(prefix='.org-sync-', dir=parent))
    counts = {'exported': 0, 'excluded': 0, 'sanitized': 0, 'templates': 0}
    sizes = {}
    total_size = 0

    def write_artifact(name, data, mode=0o644):
        nonlocal total_size
        safe_path(name)
        if len(data) > MAX_FILE_BYTES:
            raise Refusal('file size limit')
        new_size = total_size - sizes.get(name, 0) + len(data)
        if new_size > MAX_TOTAL_BYTES:
            raise Refusal('total size limit')
        target = stage/name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        target.chmod(mode)
        sizes[name] = len(data)
        total_size = new_size

    try:
        for name in paths:
            stop_check()
            p = PurePosixPath(name)
            if (len(p.parts) == 1 and name not in ROOT_FILES) or (len(p.parts)>1 and p.parts[0] not in ROOTS) or excluded(name, policy):
                counts['excluded'] += 1
                continue
            privacy.scan(privacy.sanitize(name))
            if privacy.sanitize(name) != name:
                # Renaming arbitrary product paths can break imports. Require explicit policy exclusion.
                raise Refusal('private filename requires explicit review')
            f = checked_file(source, name)
            public_binary = policy.get('public_binary_fixtures', {}).get(name)
            if public_binary:
                raw = read_bounded(f)
                if digest(raw) != public_binary:
                    raise Refusal('public fixture hash changed')
                # Binary exceptions are exact-content reviewed, never globs.
                data = raw
            else:
                raw = read_text(f, name)
                # Scan raw credentials before PII rewrites. Diagnostics contain only
                # the already-validated path, line number and fixed rule name.
                credentials = privacy.credential_text(raw, name)
                def refuse_match(rule, match):
                    line = credentials.count('\n', 0, match.start()) + 1
                    raise Refusal(f'{rule}; path={json.dumps(name, ensure_ascii=True)}; line={line}')
                for rule, pattern in (('SECRET', SECRET), ('OPAQUE', OPAQUE)):
                    match = pattern.search(credentials)
                    if match:
                        refuse_match(rule, match)
                for match in ASSIGNMENT.finditer(credentials):
                    if not example_value(match.group(2)):
                        refuse_match('ASSIGNMENT (unknown credential literal)', match)
                for match in SUBSCRIPTION.finditer(credentials):
                    if not subscription_example(match.group()):
                        refuse_match('SUBSCRIPTION', match)
                text = privacy.sanitize(raw)
                if name == 'adapters/flight_compare/tests/test_profile.py':
                    historical = "subprocess.check_output(['git','show',f'{BASE}:deploy/hermes/persona/profiles.json'],cwd=ROOT)"
                    if historical not in text:
                        raise Refusal('legacy profile test needs explicit portable review')
                    text = text.replace(historical, "(ROOT/'.org-sync-fixtures/legacy-persona-profiles.json').read_bytes()")
                privacy.scan(text, name)
                counts['sanitized'] += int(text != raw)
                data = text.encode('utf-8')
            write_artifact(name, data, 0o755 if f.stat().st_mode & 0o111 else 0o644)
            counts['exported'] += 1
        for name, template in sorted(REPLACED.items()):
            text = read_text(checked_file(HERE, 'templates/'+template), template)
            privacy.scan(text)
            write_artifact(name, text.encode('utf-8'))
            counts['templates'] += 1
        progress_text = privacy.sanitize(progress_document(progress, sha, source_date))
        privacy.scan(progress_text)
        write_artifact('docs/program/SYNC_PROGRESS.md', progress_text.encode('utf-8'))
        write_artifact('docs/program/SYNC_REPORT.json', canonical_json({'source_sha': sha, 'counts': counts}))
        files = {}
        for p in sorted(stage.rglob('*')):
            if not p.is_file():
                continue
            name = p.relative_to(stage).as_posix()
            raw = read_bounded(p)
            # Mandatory independent final pass over actual artifact bytes.
            if name not in policy.get('public_binary_fixtures', {}):
                privacy.scan(raw.decode('utf-8'), name)
            privacy.scan(name)
            files[name] = {'sha256': digest(raw), 'mode': '755' if p.stat().st_mode & 0o111 else '644'}
        manifest = {'version': 1, 'source_sha': sha, 'files': files}
        payload = canonical_json(manifest)
        privacy.scan(payload.decode())
        write_artifact(MANIFEST, payload)
        validate_tree(stage)
        stop_check()
        # Never replace an existing artifact, even an empty destination directory.
        if destination.exists() or destination.is_symlink():
            raise Refusal('destination appeared during export')
        stage.rename(destination)
        return counts
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--destination', type=Path, required=True)
    parser.add_argument('--source-sha', required=True)
    parser.add_argument('--progress-json', type=Path, required=True)
    parser.add_argument('--source-date', help='ISO source main commit date; required for legacy PR-list JSON')
    parser.add_argument('--tracked-paths', type=Path, help='JSON array of tracked relative paths, supplied by root')
    parser.add_argument('--policy', type=Path, default=HERE/'private-policy.json')
    args = parser.parse_args()
    try:
        result = export(args.source, args.destination, args.source_sha,
                        json.loads(args.progress_json.read_text()), json.loads(args.policy.read_text()),
                        json.loads(args.tracked_paths.read_text()) if args.tracked_paths else None,
                        args.source_date)
        print(json.dumps({'status': 'PASS', 'counts': result}, sort_keys=True))
    except Refusal as error:
        print('Export refused: ' + str(error) + '. No artifact published.', file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        # No raw exceptions: parsing errors can include PII and secrets.
        print('Export refused; check input and policy JSON. No artifact published.', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
