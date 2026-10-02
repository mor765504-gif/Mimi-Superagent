import sys
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'state'))
import publish  # noqa: E402


class SoulDriftTests(unittest.TestCase):
    def test_role_layer_profiles_compare_against_shared_soul_plus_role(self):
        pairs = dict(publish.soul_pairs(['ai-daily', 'link-intake', 'maint']))
        self.assertEqual(pairs['/home/hermes/.hermes/SOUL.md'], ('deploy/hermes/SOUL.md',))
        self.assertEqual(pairs['/home/hermes/.hermes/profiles/maint/SOUL.md'],
                         ('deploy/hermes/SOUL.md', 'sre/persona/ROLE.md'))
        self.assertEqual(pairs['/home/hermes/.hermes/profiles/link-intake/SOUL.md'],
                         ('deploy/hermes/SOUL.md', 'deploy/hermes/link-intake/ROLE.md'))
        self.assertEqual(pairs['/home/hermes/.hermes/profiles/ai-daily/SOUL.md'],
                         ('deploy/hermes/ai-daily/SOUL.md',))

    def test_composed_file_is_same_when_parts_concatenate_to_it(self):
        main = {'deploy/hermes/SOUL.md': b'soul\n', 'sre/persona/ROLE.md': b'role\n'}
        self.assertEqual(publish.verdict(b'soul\nrole\n', ('deploy/hermes/SOUL.md', 'sre/persona/ROLE.md'), main.get), 'same')
        self.assertEqual(publish.verdict(b'soul\n', ('deploy/hermes/SOUL.md', 'sre/persona/ROLE.md'), main.get), 'DIFFERENT')
        self.assertEqual(publish.verdict(b'x', ('deploy/hermes/nope.md',), main.get), 'not in main')


class DriftPairTests(unittest.TestCase):
    def test_server_side_backups_are_not_compared_with_main(self):
        units = ['/etc/systemd/system/assisthub-api.service',
                 '/etc/systemd/system/assisthub-api.service.bak-20260916T104034Z',
                 '/etc/systemd/system/runcaihub-cert-sync.timer',
                 '/etc/systemd/system/runcaihub-cert-sync.timer.bak-x']
        fake = lambda pattern: [u for u in units if u.startswith(pattern.rstrip('*'))]
        with mock.patch.object(publish.glob, 'glob', fake), mock.patch.object(publish.os.path, 'isfile', lambda p: True):
            installed = [i for i, _ in publish.drift_pairs()]
        self.assertIn('/etc/systemd/system/assisthub-api.service', installed)
        self.assertIn('/etc/systemd/system/runcaihub-cert-sync.timer', installed)
        self.assertFalse([i for i in installed if '.bak' in i])


class CommitScopeTests(unittest.TestCase):
    def test_chat_changes_are_committed_like_state_changes(self):
        self.assertIn('chats', publish.MANAGED)
        self.assertTrue(publish.is_state_change('chats/default/sessions/x.md'))
        self.assertTrue(publish.is_state_change('state/host/os.txt'))
        self.assertFalse(publish.is_state_change('live/host.txt'))


class RoleLayerSourceTests(unittest.TestCase):
    def test_frugal_compares_against_its_role_source_not_a_missing_soul(self):
        pairs = dict(publish.soul_pairs(['frugal']))
        self.assertEqual(pairs['/home/hermes/.hermes/profiles/frugal/SOUL.md'],
                         ('deploy/hermes/SOUL.md', 'deploy/hermes/frugal/ROLE.md'))

    def test_role_layers_match_profiles_json_role_source(self):
        import json
        repo = Path(__file__).resolve().parents[2]
        profiles = json.loads((repo / 'deploy/hermes/persona/profiles.json').read_text())['profiles']
        for name, role in publish.ROLE_LAYERS.items():
            self.assertEqual(profiles[name]['role_source'], role, name)
            self.assertTrue((repo / role).is_file(), role)


class DriftReportTests(unittest.TestCase):
    def test_unmanaged_and_unreadable_files_are_visible_not_same(self):
        pairs = [('/srv/x/unmanaged.service', ('deploy/systemd/unmanaged.service',)),
                 ('/srv/x/gone.service', ('deploy/systemd/gone.service',))]
        reads = {'/srv/x/unmanaged.service': b'x'}

        def read_bytes(self):
            if str(self) not in reads:
                raise OSError('missing')
            return reads[str(self)]
        with mock.patch.object(publish, 'drift_pairs', return_value=pairs), \
                mock.patch.object(publish, 'main_file', lambda p: None), \
                mock.patch.object(publish.Path, 'read_bytes', read_bytes):
            report, differs = publish.drift_report()
        self.assertIn('| `/srv/x/unmanaged.service` | `deploy/systemd/unmanaged.service` | not in main |', report)
        self.assertIn('| `/srv/x/gone.service` | `deploy/systemd/gone.service` | unknown (unreadable on server) |', report)


    def test_hand_installed_scripts_agent_skills_and_moodle_are_compared(self):
        globs = {'/usr/local/lib/sre/agent/*.py': ['/usr/local/lib/sre/agent/daemon.py'],
                 '/home/hermes/.hermes/profiles/maint/skills/sre/*/SKILL.md':
                     ['/home/hermes/.hermes/profiles/maint/skills/sre/vps-state/SKILL.md'],
                 '/opt/assisthub/moodle/*': ['/opt/assisthub/moodle/compose.yaml',
                                             '/opt/assisthub/moodle/compose.yaml.bak-mem-20261002']}
        with mock.patch.object(publish.glob, 'glob', lambda pattern: globs.get(pattern, [])), \
                mock.patch.object(publish.os.path, 'isfile', lambda p: True):
            pairs = dict(publish.drift_pairs())
        self.assertEqual(pairs['/usr/local/bin/runcaihub-netlog'], ('infra/scripts/netlog.py',))
        self.assertEqual(pairs['/usr/local/lib/sre/agent/daemon.py'], ('sre/agent/daemon.py',))
        self.assertEqual(pairs['/home/hermes/.hermes/profiles/maint/skills/sre/vps-state/SKILL.md'],
                         ('sre/persona/skills/sre/vps-state/SKILL.md',))
        self.assertEqual(pairs['/opt/assisthub/moodle/compose.yaml'], ('attendance/moodle/compose.yaml',))
        self.assertNotIn('/opt/assisthub/moodle/compose.yaml.bak-mem-20261002', pairs)

    def test_lean_release_row_checks_its_commit_is_on_main(self):
        with mock.patch.object(publish.os.path, 'realpath',
                               lambda p: '/opt/assisthub-lean/releases/159d4592afb1-mail-openrouter'), \
                mock.patch.object(publish, 'on_main', lambda rev: rev == '159d4592afb1'):
            self.assertEqual(publish.lean_release_row(), (
                '| `/opt/assisthub-lean/current` → `159d4592afb1-mail-openrouter` | 提交 `159d4592afb1` | same |', 0))
        with mock.patch.object(publish.os.path, 'realpath',
                               lambda p: '/opt/assisthub-lean/releases/aaaaaaaaaaaa-hotfix'), \
                mock.patch.object(publish, 'on_main', lambda rev: False):
            row, differs = publish.lean_release_row()
        self.assertIn('DIFFERENT (commit not on main)', row)
        self.assertEqual(differs, 1)

if __name__ == '__main__':
    unittest.main()
