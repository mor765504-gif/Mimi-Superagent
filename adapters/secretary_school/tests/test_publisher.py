import json
import os
from pathlib import Path
import stat
import tempfile
import unittest

from adapters.secretary_school.publisher import LocalPublisher
from adapters.secretary_school.skills import candidate
from adapters.secretary_school.tests.test_skill_candidates import document


class Discovery:
    def __init__(self, root):
        self.root = root

    def shadowed(self, profile, skill):
        return False

    def reload_view(self, profile, skill):
        manifest = json.loads((self.root / profile / 'view' / skill / 'manifest.json').read_text())
        return {key: manifest[key] for key in ('version', 'content_hash')}


class PublisherPermissionsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.release = self.root / 'published'
        self.release.mkdir(mode=0o700)
        self.publisher = LocalPublisher(self.release, ['default'], Discovery(self.release),
                                        school_uid=os.geteuid() + 10000)
        draft = candidate(document())
        draft.update(sources={}, validation={})
        self.plan = {'skill_id': 'meeting-brief', 'targets': [{
            'profile': 'default', 'version': 1, 'content_hash': draft['content_hash'],
            'candidate': draft}]}

    def tearDown(self):
        for base, dirs, files in os.walk(self.root):
            os.chmod(base, 0o700)
        self.temp.cleanup()

    def apply_with_restrictive_umask(self):
        previous = os.umask(0o077)
        try:
            return self.publisher.apply(self.plan)
        finally:
            os.umask(previous)

    def test_new_managed_directories_are_traversable_under_umask_0077(self):
        self.assertEqual(self.apply_with_restrictive_umask()['status'], 'ok')
        for relative in ('default', 'default/view', 'default/meeting-brief',
                         'default/meeting-brief/versions'):
            with self.subTest(path=relative):
                self.assertEqual(stat.S_IMODE((self.release / relative).stat().st_mode), 0o755)
        self.assertEqual(stat.S_IMODE(self.release.stat().st_mode), 0o700)
        version = self.release / 'default/meeting-brief/versions/1'
        self.assertEqual(stat.S_IMODE(version.stat().st_mode), 0o555)
        self.assertEqual(stat.S_IMODE((version / 'SKILL.md').stat().st_mode), 0o444)
        self.assertEqual((self.release / 'default/view/meeting-brief/SKILL.md').read_text(),
                         (version / 'SKILL.md').read_text())

    def test_existing_managed_directories_are_not_loosened(self):
        for relative in ('default', 'default/view', 'default/meeting-brief',
                         'default/meeting-brief/versions'):
            (self.release / relative).mkdir(mode=0o700)
        self.assertEqual(self.apply_with_restrictive_umask()['status'], 'ok')
        for relative in ('', 'default', 'default/view', 'default/meeting-brief',
                         'default/meeting-brief/versions'):
            self.assertEqual(stat.S_IMODE((self.release / relative).stat().st_mode), 0o700)

    def test_symlinked_managed_directories_fail_without_changing_target(self):
        for relative in ('default', 'default/meeting-brief',
                         'default/meeting-brief/versions', 'default/view'):
            for dangling in (False, True):
                with self.subTest(path=relative, dangling=dangling):
                    with tempfile.TemporaryDirectory(dir=self.root) as temp:
                        root = Path(temp)
                        release = root / 'published'
                        release.mkdir(mode=0o700)
                        target = root / 'outside'
                        if not dangling:
                            target.mkdir(mode=0o700)
                        link = release / relative
                        link.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                        link.symlink_to(target, target_is_directory=True)
                        publisher = LocalPublisher(release, ['default'], Discovery(release),
                                                   school_uid=os.geteuid() + 10000)
                        result = publisher.apply(self.plan)
                        self.assertEqual(result['reason'], 'filesystem_error')
                        self.assertIn(result['status'], ('failed', 'unknown'))
                        self.assertTrue(link.is_symlink())
                        if not dangling:
                            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o700)
                            self.assertEqual(list(target.iterdir()), [])
                        else:
                            self.assertFalse(target.exists())
                        for base, dirs, files in os.walk(release):
                            os.chmod(base, 0o700)

    def test_writable_existing_directory_is_rejected_not_repaired(self):
        profile = self.release / 'default'
        profile.mkdir()
        profile.chmod(0o777)
        self.assertEqual(self.apply_with_restrictive_umask()['status'], 'failed')
        self.assertEqual(stat.S_IMODE(profile.stat().st_mode), 0o777)
        self.assertFalse((profile / 'meeting-brief').exists())
