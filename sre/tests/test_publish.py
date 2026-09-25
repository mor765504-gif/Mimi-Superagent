import sys
import unittest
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


if __name__ == '__main__':
    unittest.main()
