"""Narrow filesystem executor. Provision a distinct OS user; never expose to school.

The trusted host supplies roots and Hermes discovery. Payloads supply only identifiers.
This module has no SQLite access, shell, model API, or skill_manage entrypoint.
"""
from __future__ import annotations
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
from typing import Protocol
from .skills import digest, identifier


class DiscoveryPort(Protocol):
    def shadowed(self, profile: str, skill_id: str) -> bool: ...
    def reload_view(self, profile: str, skill_id: str):
        """Observed {version, content_hash}, or None when confirmed absent.

        Raise on unavailable/unknown. Must inspect actual target skill list/view.
        """
        ...


class LocalPublisher:
    def __init__(self, root, profiles, discovery, *, school_uid):
        self.root = Path(root).absolute()
        self.profiles = frozenset(identifier(p) for p in profiles)
        self.discovery = discovery
        self.school_uid = school_uid
        if type(school_uid) is not int or school_uid < 0 or school_uid in (0, os.geteuid()):
            raise PermissionError('school must use a distinct unprivileged OS identity')
        self._secure(self.root)

    def _secure(self, path):
        # Inspect every ancestor: no writable parent or symlink can redirect output.
        for node in (path, *path.parents):
            info = node.lstat()
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
                raise PermissionError('release path must contain only real directories')
            if info.st_uid == self.school_uid:
                raise PermissionError('school owns release path')
            # Sticky system tmp parent is safe against renaming another user's child.
            if info.st_mode & 0o022 and not (node != path and info.st_mode & stat.S_ISVTX):
                raise PermissionError('release path writable by another identity')
        if path.stat().st_uid != os.geteuid():
            raise PermissionError('publisher must own release directory')

    def _managed_directory(self, path):
        created = False
        if not path.exists() and not path.is_symlink():
            path.mkdir(mode=0o755)
            created = True
        self._secure(path)
        if created:
            # mkdir's mode is masked by the service umask. Never widen existing paths.
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fchmod(fd, 0o755)
            finally:
                os.close(fd)

    def _base(self, profile, skill):
        identifier(profile)
        identifier(skill)
        if profile not in self.profiles:
            raise PermissionError('profile outside release allowlist')
        self._secure(self.root)
        node = self.root
        for part in (profile, skill, 'versions'):
            node = node / part
            self._managed_directory(node)
        return node.parent

    @staticmethod
    def _write(path, text):
        with path.open('x', encoding='utf-8') as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        path.chmod(0o444)

    @staticmethod
    def _sync(path):
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def _version(self, base, entry):
        v = entry['version']
        if type(v) is not int or v < 1:
            raise ValueError('invalid version')
        candidate = entry['candidate']
        if digest({'document': candidate['document'], 'version': v}) != entry['content_hash']:
            raise ValueError('content hash mismatch')
        doc = candidate['document']
        markdown = '---\nname: ' + doc['skill_id'] + '\ndescription: Secretary skill approved by the owner.\n---\n\n# ' + doc['skill_id'] + '\n\n' + '\n\n'.join(
            '## ' + k + '\n' + (json.dumps(doc[k], ensure_ascii=False) if isinstance(doc[k], list) else doc[k])
            for k in ('trigger', 'inputs', 'procedure', 'required_tools', 'outputs', 'stop_rules',
                      'applicability', 'counterexample')) + '\n'
        files = {'SKILL.md': markdown,
                 'provenance.json': json.dumps({k: candidate[k] for k in ('document', 'version', 'content_hash', 'sources', 'validation')}, sort_keys=True, ensure_ascii=False),
                 'manifest.json': json.dumps({'version': v, 'content_hash': entry['content_hash'],
                                             'skill_id': doc['skill_id']}, sort_keys=True)}
        dest = base / 'versions' / str(v)
        if dest.exists() or dest.is_symlink():
            self._secure(dest)
            if any((dest / name).is_symlink() or (dest / name).read_text() != body for name, body in files.items()):
                raise ValueError('immutable version conflict')
            return
        temp = Path(tempfile.mkdtemp(prefix='.staging-', dir=base / 'versions'))
        try:
            for name, body in files.items():
                self._write(temp / name, body)
            (temp / 'references').mkdir(mode=0o555)
            self._sync(temp)
            os.rename(temp, dest)
            dest.chmod(0o555)
            self._sync(dest.parent)
        finally:
            if temp.exists():
                temp.chmod(0o755)
                shutil.rmtree(temp)

    def _switch(self, base, version):
        pointer = base / 'current'
        if pointer.exists() and not pointer.is_symlink():
            raise PermissionError('current must be a managed symlink')
        if version is None:
            pointer.unlink(missing_ok=True)
        else:
            # Unique temporary pointer avoids collision after a process crash.
            temp = Path(tempfile.mkdtemp(prefix='.pointer-', dir=base))
            try:
                (temp / 'current').symlink_to('versions/' + str(version))
                os.replace(temp / 'current', pointer)
            finally:
                temp.rmdir()
        # Hermes scans only this flat current-version view, never versions/.
        view = self.root / base.parent.name / 'view'
        self._managed_directory(view)
        link = view / base.name
        if link.is_symlink():
            if os.readlink(link) != '../' + base.name + '/current':
                raise PermissionError('unmanaged discovery view')
        elif link.exists():
            raise PermissionError('discovery view conflict')
        else:
            link.symlink_to('../' + base.name + '/current', target_is_directory=True)
        self._sync(view)
        self._sync(base)

    def readback(self, plan):
        observations = []
        try:
            for entry in plan['targets']:
                if self.discovery.shadowed(entry['profile'], plan['skill_id']):
                    return {'status': 'unknown', 'reason': 'profile_local_shadow', 'evidence': observations}
                seen = self.discovery.reload_view(entry['profile'], plan['skill_id'])
                expected = None if entry['version'] is None else {
                    'version': entry['version'], 'content_hash': entry['content_hash']}
                observations.append({'profile': entry['profile'], 'observed': seen})
                if seen != expected:
                    return {'status': 'unknown', 'reason': 'readback_mismatch', 'evidence': observations}
            return {'status': 'ok', 'evidence': observations}
        except Exception:
            return {'status': 'unknown', 'reason': 'readback_unavailable', 'evidence': observations}

    def apply(self, plan):
        switched = False
        try:
            prepared = []
            for entry in plan['targets']:
                if self.discovery.shadowed(entry['profile'], plan['skill_id']):
                    return {'status': 'failed', 'reason': 'profile_local_shadow'}
                base = self._base(entry['profile'], plan['skill_id'])
                if entry['version'] is not None:
                    self._version(base, entry)
                prepared.append((base, entry['version']))
            for base, version in prepared:
                switched = True  # an exception during fsync may follow a completed rename
                self._switch(base, version)
            return self.readback(plan)
        except Exception:
            return {'status': 'unknown' if switched else 'failed', 'reason': 'filesystem_error'}

    def quarantine(self, profile, skill):
        """Remove discovery only after durable source invalidation; keep versions/head.

        This is a permission withdrawal, not an approved version switch. Recovery
        and replacement still require the existing release service/approval path.
        """
        identifier(profile); identifier(skill)
        if profile not in self.profiles: raise PermissionError('profile outside allowlist')
        view = self.root / profile / 'view'
        if not view.exists(): return
        self._secure(view)
        link = view / skill
        if link.is_symlink():
            if os.readlink(link) != '../' + skill + '/current':
                raise PermissionError('unmanaged discovery view')
            link.unlink(); self._sync(view)
        elif link.exists():
            raise PermissionError('discovery view conflict')
        if self.discovery.reload_view(profile, skill) is not None:
            raise RuntimeError('quarantine readback unconfirmed')

    def restore_visibility(self, profile, skill, expected):
        """Re-enable the existing approved head after pause; never switch version."""
        base=self._base(profile,skill)
        pointer=base/'current'
        if not pointer.is_symlink(): raise RuntimeError('approved_head_absent')
        manifest=json.loads((pointer/'manifest.json').read_text())
        if {key:manifest[key] for key in ('version','content_hash')} != expected:
            raise RuntimeError('approved_head_mismatch')
        self._switch(base,expected['version'])
        if self.discovery.reload_view(profile,skill)!=expected:
            raise RuntimeError('visibility_readback_unknown')
