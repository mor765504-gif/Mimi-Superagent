import json
from unittest.mock import patch

from fake_core_port import MemoryCase


class IsolationTests(MemoryCase):
    def test_shared_allowed_preference_visible_in_new_home(self):
        a = self.provider(self.a)
        self.remember(a)
        b = self.provider(self.b, session='school')
        self.assertIn('Prefer concise answers', b.system_prompt_block())
        projection = self.tool(b, 'recall', scope='shared:preferences')
        self.assertEqual(projection['scope'], 'shared:preferences')
        self.assertEqual(projection['facts'][0]['summary'], 'Prefer concise answers')

    def test_working_scope_never_crosses_home_or_port(self):
        a = self.provider(self.a)
        self.remember(a, summary='Default work only', scope='work:default')
        b = self.provider(self.b)
        self.assertNotIn('Default work only', b.system_prompt_block())
        count = len(self.core.calls)
        self.assertEqual(self.tool(b, 'recall', scope='work:default')['reason'], 'scope_denied')
        self.assertEqual(self.remember(b, scope='work:default')['reason'], 'scope_denied')
        self.assertEqual(len(self.core.calls), count)
        self.assertEqual(self.tool(b, 'recall', scope='work:school')['facts'], [])

    def test_different_owner_cannot_read_or_forge_binding(self):
        self.remember(self.provider(self.a))
        self.bind(self.b, owner='owner-2', profile='school')
        b = self.provider(self.b)
        self.assertNotIn('Prefer concise answers', b.system_prompt_block())
        self.assertEqual(self.tool(b, 'recall', scope='shared:preferences')['facts'], [])
        result = self.remember(b, summary='Owner two only', owner_ref='owner-1',
                               owner_user_id='user-owner-1', request_key='model-key',
                               home=str(self.a), profile='default')
        self.assertTrue(result['applied'])
        self.assertEqual(result['context']['owner_ref'], 'owner-2')
        self.assertNotEqual(self.core.writes()[-1]['args']['request_key'], 'model-key')

    def test_symlink_mismatched_nested_home_and_user_are_inert(self):
        cls = self.provider_class()
        link = self.a.parent / 'linked'
        link.symlink_to(self.a, target_is_directory=True)
        nested = self.a / 'nested'
        nested.mkdir()
        self.bind(nested)
        before = {str(h): sorted(str(p.relative_to(h)) for p in h.rglob('*')) for h in (self.a, self.b)}
        for home, extra in ((link, {}), (nested, {}), (self.b, {}),
                            (self.a, {'user_id': 'intruder'})):
            with patch.dict('os.environ', {'HERMES_HOME': str(self.a)}):
                p = cls(self.core.factory)
                p.initialize('bad', hermes_home=str(home), **extra)
            self.assertEqual(self.remember(p)['reason'], 'unavailable')
            self.assertEqual(p.system_prompt_block(), '')
        self.assertEqual(self.core.calls, [])
        after = {str(h): sorted(str(p.relative_to(h)) for p in h.rglob('*')) for h in (self.a, self.b)}
        self.assertEqual(before, after)
        # A self-consistent nested binding must fail too, independently of mismatch.
        with patch.dict('os.environ', {'HERMES_HOME': str(nested)}):
            p = cls(self.core.factory)
            self.assertFalse(p.is_available())
            self.assertIn('nested_home', p.unavailable_reason())

    def test_no_legacy_memory_import_before_auth5(self):
        sentinel = 'SYNTHETIC_PRIVATE_MEMORY_MUST_NOT_MIGRATE'
        for home in (self.a, self.b):
            (home / 'memories').mkdir()
            (home / 'memories/MEMORY.md').write_text(sentinel)
            (home / 'USER.md').write_text(sentinel)
        before = {str(h): {str(p.relative_to(h)): p.read_bytes() for p in h.rglob('*') if p.is_file()}
                  for h in (self.a, self.b)}
        for home in (self.a, self.b):
            p = self.provider(home)
            self.assertNotIn(sentinel, p.system_prompt_block())
            self.assertNotIn(sentinel, json.dumps(self.tool(p, 'recall', scope='shared:preferences')))
            self.remember(p)
        self.assertNotIn(sentinel, json.dumps(self.core.calls))
        after = {str(h): {str(p.relative_to(h)): p.read_bytes() for p in h.rglob('*') if p.is_file()}
                 for h in (self.a, self.b)}
        self.assertEqual(before, after)

    def test_provider_reads_only_binding_not_legacy_files(self):
        from pathlib import Path
        original = Path.read_text
        reads = []

        def binding_only(path, *args, **kwargs):
            reads.append(path.name)
            self.assertEqual(path.name, 'mimi_memory.json')
            return original(path, *args, **kwargs)

        self.provider_class()
        with patch.object(Path, 'read_text', binding_only):
            p = self.provider()
            self.assertTrue(self.remember(p)['applied'])
            self.assertEqual(self.tool(p, 'recall', scope='shared:preferences')['revision'], '1')
        self.assertTrue(reads)

    def test_binding_rejects_cross_profile_work_scope(self):
        value = self.bind(self.b, profile='school')
        value['read_scopes'].append('work:default')
        (self.b / 'mimi_memory.json').write_text(json.dumps(value))
        with patch.dict('os.environ', {'HERMES_HOME': str(self.b)}):
            p = self.provider_class()(self.core.factory)
            self.assertFalse(p.is_available())
            p.initialize('s', hermes_home=str(self.b))
        self.assertEqual(self.core.calls, [])

    def test_write_only_scope_cannot_be_read(self):
        self.bind(self.a, read=['shared:preferences'], write=['shared:preferences', 'work:default'])
        p = self.provider()
        self.assertTrue(self.remember(p, scope='work:default')['applied'])
        count = len(self.core.calls)
        self.assertEqual(self.tool(p, 'recall', scope='work:default')['reason'], 'scope_denied')
        self.assertEqual(len(self.core.calls), count)
