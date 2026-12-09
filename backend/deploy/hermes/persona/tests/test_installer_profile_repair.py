"""F10: real shared builder to isolated installer and rollback, no live homes."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

PERSONA = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PERSONA))
import build as persona_build


class InstallerProfileRepairTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        src = self.base / 'source'
        shutil.copytree(PERSONA / 'tests/fixtures/src', src)
        profiles = json.loads((src / 'profiles.json').read_text())
        for profile in persona_build.CHARACTER_PROFILES:
            profiles['profiles'].setdefault(profile, dict(character_id='acheng',
                mode_id=profile, include_entry_ids=[], role_source=None, planner_enabled=False))
        (src / 'profiles.json').write_text(json.dumps(profiles))
        self.art = self.base / 'artifact'
        persona_build.build(src, list(persona_build.CHARACTER_PROFILES), self.art)
        self.root = self.base / 'hermes'
        self.homes = {p: self.root if p == 'default' else self.root / 'profiles' / p
                      for p in (*persona_build.CHARACTER_PROFILES, 'ai-daily')}
        for profile, home in self.homes.items():
            home.mkdir(parents=True, exist_ok=True)
            (home / 'SOUL.md').write_text('fixture old soul ' + profile)
            (home / 'config.yaml').write_text('fixture: true\n')
            (home / 'persona').mkdir()
            (home / 'persona/old.json').write_text('fixture existing bundle')
            (home / 'plugins').mkdir()
            (home / 'plugins/mimi_tavern').symlink_to(self.base / 'old-release')
        self.env = dict(PATH=os.environ['PATH'], HOME=str(self.base), HERMES_ROOT=str(self.root),
                        PERSONA_RELEASE_ROOT=str(self.base / 'releases'), PERSONA_OWNER='')

    def run_installer(self, *args):
        return subprocess.run(['sh', str(PERSONA / 'deploy_persona.sh'), *args],
                              env=self.env, capture_output=True, text=True)

    def snapshot(self):
        return {str(p.relative_to(self.root)):
                ('link', os.readlink(p)) if p.is_symlink() else
                ('file', p.read_bytes(), p.stat().st_mode & 0o777, p.stat().st_uid, p.stat().st_gid)
                for p in self.root.rglob('*') if p.is_symlink() or p.is_file()}

    def test_every_builder_profile_stages_and_rolls_back_exactly(self):
        before = self.snapshot()
        backup = self.base / 'backup'
        result = self.run_installer('--artifact', str(self.art), '--profiles',
            ' '.join(persona_build.CHARACTER_PROFILES), '--backup-dir', str(backup), '--source-ref', 'fixture')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o700)
        for profile in persona_build.CHARACTER_PROFILES:
            home = self.homes[profile]
            self.assertEqual((home / 'persona/bundle.json').read_bytes(), (self.art / profile / 'bundle.json').read_bytes())
            self.assertEqual((home / 'SOUL.md').read_text(), 'fixture old soul ' + profile)
            self.assertEqual((home / 'config.yaml').read_text(), 'fixture: true\n')
            self.assertEqual((home / 'persona/bundle.json').stat().st_mode & 0o777, 0o640)
            self.assertEqual(json.loads((home / 'persona_manifest.json').read_text())['engine_source_ref'], 'fixture')
        self.env['HERMES_ROOT'] = str(self.base / 'wrong-root')
        result = self.run_installer('--rollback', str(backup))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.snapshot(), before)

    def test_frugal_activation_and_owner_calls_remain_scoped(self):
        before = self.snapshot()
        bin_dir = self.base / 'bin'; bin_dir.mkdir()
        calls = self.base / 'owner-calls'
        stub = bin_dir / 'chown'
        stub.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$OWNER_CALLS"\n')
        stub.chmod(0o755)
        self.env.update(PATH=str(bin_dir) + ':' + self.env['PATH'], PERSONA_OWNER='fixture:fixture', OWNER_CALLS=str(calls))
        backup = self.base / 'backup'
        result = self.run_installer('--artifact', str(self.art), '--profiles', 'frugal',
            '--backup-dir', str(backup), '--activate', '--source-ref', 'frugal-fixture')
        self.assertEqual(result.returncode, 0, result.stderr)
        home = self.homes['frugal']
        self.assertEqual((home / 'SOUL.md').read_bytes(), (self.art / 'frugal/SOUL.md').read_bytes())
        self.assertEqual((home / 'config.yaml').read_text(), 'fixture: true\n\ncontext:\n  engine: mimi_tavern\n')
        self.assertTrue(calls.read_text().splitlines())
        self.assertTrue(all('fixture:fixture ' + str(home) in line for line in calls.read_text().splitlines()))
        self.assertEqual(self.run_installer('--rollback', str(backup)).returncode, 0)
        self.assertEqual(self.snapshot(), before)

    def test_unsupported_profile_rejected_before_mutation(self):
        before = self.snapshot()
        for profile in ('ai-daily', 'unknown', '../frugal'):
            backup = self.base / 'rejected-backup'
            result = self.run_installer('--artifact', str(self.art), '--profiles', profile, '--backup-dir', str(backup))
            self.assertEqual(result.returncode, 2)
            self.assertFalse(backup.exists())
            self.assertEqual(self.snapshot(), before)
