import unittest
from .test_evidence import load


class CacheTests(unittest.TestCase):
    def cache(self, **kwargs):
        return load(self, 'cache').EvidenceCache(hmac_key=b'synthetic-test-key', **kwargs)

    def key(self, cache, **extra):
        fields = dict(owner='owner-a', auth_scope=('course-a',), source='source-a',
                      revision='rev-a', parser_version='parser-a', model_version='none',
                      language='en', query='private synthetic question', private=True)
        fields.update(extra)
        return cache.make_key(**fields)

    def test_cross_owner_get_and_put_rejected(self):
        cache = self.cache()
        key = self.key(cache)
        cache.put(key, {'text': 'private synthetic body'}, owner='owner-a', auth_scope=('course-a',))
        self.assertEqual(cache.get(key, owner='owner-a', auth_scope=('course-a',))['text'], 'private synthetic body')
        with self.assertRaises(PermissionError):
            cache.get(key, owner='owner-b', auth_scope=('course-a',))
        with self.assertRaises(PermissionError):
            cache.put(key, {}, owner='owner-b', auth_scope=('course-a',))

    def test_same_owner_different_grant_cannot_hit(self):
        cache = self.cache()
        key = self.key(cache)
        cache.put(key, 'body', owner='owner-a', auth_scope=('course-a',))
        with self.assertRaises(PermissionError):
            cache.get(key, owner='owner-a', auth_scope=('course-b',))

    def test_all_versions_language_and_scope_isolate(self):
        cache = self.cache()
        key = self.key(cache)
        cache.put(key, 'body', owner='owner-a', auth_scope=('course-a',))
        for change in (dict(revision='rev-b'), dict(parser_version='parser-b'),
                       dict(model_version='model-b'), dict(language='zh'),
                       dict(source='source-b'), dict(owner='owner-b'), dict(auth_scope=('course-b',))):
            changed = self.key(cache, **change)
            self.assertNotEqual(key, changed)
            self.assertIsNone(cache.get(changed, owner=change.get('owner', 'owner-a'),
                auth_scope=change.get('auth_scope', ('course-a',))))

    def test_owner_revocation_invalidates_reads_and_late_writes(self):
        cache = self.cache()
        key = self.key(cache)
        cache.put(key, 'body', owner='owner-a', auth_scope=('course-a',))
        cache.invalidate(owner='owner-a')
        self.assertIsNone(cache.get(key, owner='owner-a', auth_scope=('course-a',)))
        with self.assertRaises(PermissionError):
            cache.put(key, 'late reply', owner='owner-a', auth_scope=('course-a',))
        fresh = self.key(cache)
        self.assertNotEqual(fresh, key)
        cache.put(fresh, 'reauthorized', owner='owner-a', auth_scope=('course-a',))
        self.assertEqual(cache.get(fresh, owner='owner-a', auth_scope=('course-a',)), 'reauthorized')

    def test_source_update_invalidates_all_owners_but_other_sources_survive(self):
        cache = self.cache()
        keys = [self.key(cache), self.key(cache, owner='owner-b'), self.key(cache, source='other')]
        for key, owner in zip(keys, ('owner-a', 'owner-b', 'owner-a')):
            cache.put(key, 'body', owner=owner, auth_scope=('course-a',))
        cache.invalidate(source='source-a')
        self.assertIsNone(cache.get(keys[0], owner='owner-a', auth_scope=('course-a',)))
        self.assertIsNone(cache.get(keys[1], owner='owner-b', auth_scope=('course-a',)))
        self.assertEqual(cache.get(keys[2], owner='owner-a', auth_scope=('course-a',)), 'body')

    def test_private_query_logs_and_keys_only_hmac(self):
        events = []
        cache = self.cache(log_port=events.append)
        key = self.key(cache)
        cache.put(key, 'body', owner='owner-a', auth_scope=('course-a',))
        cache.get(key, owner='owner-a', auth_scope=('course-a',))
        self.assertNotIn('private synthetic question', repr(key) + repr(events))
        self.assertNotIn('body', repr(events))
        self.assertEqual(key, self.key(cache))
        other = load(self, 'cache').EvidenceCache(hmac_key=b'another-synthetic-key')
        self.assertNotEqual(key, self.key(other))

    def test_cache_read_and_write_are_detached_copies(self):
        cache = self.cache()
        key = self.key(cache)
        value = {'rows': ['body']}
        cache.put(key, value, owner='owner-a', auth_scope=('course-a',))
        value['rows'].append('mutated')
        got = cache.get(key, owner='owner-a', auth_scope=('course-a',))
        got['rows'].append('mutated again')
        self.assertEqual(cache.get(key, owner='owner-a', auth_scope=('course-a',)), {'rows': ['body']})

    def test_key_requires_host_hmac_secret(self):
        with self.assertRaises(ValueError):
            load(self, 'cache').EvidenceCache(hmac_key=b'')
