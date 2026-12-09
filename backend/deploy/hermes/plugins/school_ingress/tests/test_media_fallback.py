"""Synthetic media/projection fixtures only; no Hermes secrets or providers."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from deploy.hermes.plugins import school_ingress as school
from adapters.multimodal import production


class MediaFallbackTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.blobs = self.root / 'blobs'
        self.blobs.mkdir(mode=0o700)
        self.registry = production.MaterialRegistry(self.blobs, 'synthetic-owner')
        self.config = dict(SCHOOL_OWNER_ID='synthetic-owner', SCHOOL_CHAT_ID='synthetic-chat')
        self.who = dict(sender='synthetic-owner', chat='synthetic-chat',
                        profile='secretary-school', event_id='synthetic-message')
        school._events.clear()
        school._results.clear()
        self.addCleanup(school._events.clear)
        self.addCleanup(school._results.clear)
        self.host = self.root / 'host.json'
        self.host.write_text(json.dumps(dict(owner='synthetic-owner', chat='synthetic-chat',
                                            blob_root=str(self.blobs), free_quota_only_confirmed=False)))
        self.host.chmod(0o640)
        self.entry = dict(enabled=True, env={'ASSISTHUB_MULTIMODAL_HOST': str(self.host)})
        self.loader = Mock(return_value={'mcp_servers': {'multimodal': self.entry}})
        self.enter(patch.dict(sys.modules, {'hermes_cli': NS(),
                       'hermes_cli.config': NS(load_config_readonly=self.loader)}))
        self.enter(patch.object(school, 'binding', return_value=self.config))
        self.enter(patch.object(school, '_native_profile', return_value='school'))

    def enter(self, context):
        value = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        return value

    def event(self, suffix='.png'):
        path = self.root / ('synthetic' + suffix)
        path.write_bytes(b'synthetic media')
        return NS(source=NS(user_id=self.who['sender'], chat_id=self.who['chat'], platform=NS(value='lark')),
                  message_id=self.who['event_id'], text='synthetic question',
                  media_urls=[str(path)], media_types=['audio' if suffix == '.wav' else 'image'], internal=False)

    def record(self):
        return school._events[school._event_key(self.who)][1]

    def assert_native_preserved(self, event):
        urls, types = event.media_urls, event.media_types
        self.assertIsNone(school.pre_gateway_dispatch(event=event))
        self.assertIs(event.media_urls, urls)
        self.assertIs(event.media_types, types)
        self.assertEqual(self.record()['text'], event.text)

    def test_multimodal_not_configured_keeps_message_and_media(self):
        self.loader.return_value = {'mcp_servers': {}}
        self.assert_native_preserved(self.event())
        self.assertEqual(self.record()['media_error'], 'school_media_registration_failed')

    def test_disabled_entry_keeps_message_and_audio(self):
        self.entry['enabled'] = False
        self.assert_native_preserved(self.event('.wav'))
        self.assertEqual(self.record()['media_error'], 'school_media_registration_failed')

    def test_missing_host_projection_keeps_native_media(self):
        self.host.unlink()
        self.assert_native_preserved(self.event())
        self.assertEqual(self.record()['media_error'], 'school_media_registration_failed')

    def test_registration_exception_is_redacted_and_keeps_media(self):
        event = self.event('.wav')
        with patch.object(production.MaterialRegistry, 'register',
                          side_effect=RuntimeError('SYNTHETIC_PRIVATE ' + event.media_urls[0])):
            self.assert_native_preserved(event)
        record = self.record()
        self.assertEqual(record['media_error'], 'school_media_registration_failed')
        self.assertNotIn('SYNTHETIC_PRIVATE', json.dumps(record))
        self.assertNotIn(event.media_urls[0], json.dumps(record))
        self.assertNotIn('materials', record)

    def test_unconfirmed_guard_registers_but_keeps_native_media(self):
        self.assert_native_preserved(self.event())
        self.assertEqual(len(self.record()['materials']), 1)
        self.assertNotIn('media_error', self.record())

    def test_confirmed_guard_registers_and_clears_native_media(self):
        event = self.event()
        # Trusted metadata is synthetic; never change filesystem ownership.
        with self.trusted_host():
            self.assertIsNone(school.pre_gateway_dispatch(event=event))
        self.assertEqual(len(self.record()['materials']), 1)
        self.assertEqual(event.media_urls, [])
        self.assertEqual(event.media_types, [])

    def trusted_host(self):
        value = json.loads(self.host.read_text())
        value['free_quota_only_confirmed'] = True
        self.host.write_text(json.dumps(value))
        native_stat = Path.stat
        def synthetic_stat(path, *args, **kwargs):
            info = native_stat(path, *args, **kwargs)
            if path == self.host or path in self.host.parents:
                return NS(st_uid=0, st_mode=info.st_mode & ~0o022)
            return info
        return patch.object(Path, 'stat', synthetic_stat)

    def test_latched_budget_registers_but_preserves_native_media(self):
        production.MonthlyBudget(self.blobs).block_quota()
        event = self.event()
        with self.trusted_host():
            self.assert_native_preserved(event)
        self.assertEqual(len(self.record()['materials']), 1)

    def test_corrupt_budget_preserves_native_media(self):
        (self.blobs / 'budget.json').write_text('synthetic broken ledger')
        with self.trusted_host():
            self.assert_native_preserved(self.event())
        self.assertEqual(len(self.record()['materials']), 1)

    def test_partial_registration_failure_keeps_all_native_media(self):
        event = self.event()
        event.media_urls += self.event('.wav').media_urls
        event.media_types += ['audio']
        register = production.MaterialRegistry.register
        def fail_audio(registry, ref, content, *, category):
            if category == 'audio': raise RuntimeError('synthetic failure')
            return register(registry, ref, content, category=category)
        with patch.object(production.MaterialRegistry, 'register', fail_audio):
            self.assert_native_preserved(event)
        self.assertNotIn('materials', self.record())

    def test_failed_registration_on_duplicate_dispatch_keeps_native_media(self):
        event = self.event()
        self.assert_native_preserved(event)
        materials = self.record()['materials']
        with patch.object(production.MaterialRegistry, 'register', side_effect=RuntimeError('synthetic failure')):
            self.assert_native_preserved(event)
        self.assertEqual(self.record()['materials'], materials)
        self.assertEqual(self.record()['media_error'], 'school_media_registration_failed')

    def test_registration_recovers_on_duplicate_dispatch_without_skipping(self):
        event = self.event()
        self.entry['enabled'] = False
        self.assert_native_preserved(event)
        self.entry['enabled'] = True
        self.assert_native_preserved(event)
        self.assertEqual(len(self.record()['materials']), 1)
        self.assertNotIn('media_error', self.record())

    def test_duplicate_changed_text_or_registered_bytes_still_rejected(self):
        event = self.event()
        self.assert_native_preserved(event)
        event.text = 'different synthetic question'
        with patch.object(production.MaterialRegistry, 'register', side_effect=RuntimeError('synthetic failure')):
            self.assertEqual(school.pre_gateway_dispatch(event=event)['action'], 'skip')
        event.text = 'synthetic question'
        Path(event.media_urls[0]).write_bytes(b'different synthetic bytes')
        self.assertEqual(school.pre_gateway_dispatch(event=event)['action'], 'skip')

    def test_mixed_unsupported_attachment_keeps_all_native_media(self):
        event = self.event()
        event.media_urls += self.event('.txt').media_urls
        event.media_types += ['document']
        with self.trusted_host():
            self.assert_native_preserved(event)
        self.assertEqual(len(self.record()['materials']), 1)

    def test_outbound_query_is_read_only_and_never_loads_provider_context(self):
        def query():
            return production.is_ingress_outbound_active(self.host, owner=self.who['sender'], chat=self.who['chat'])
        with self.trusted_host(), patch.object(production, 'load_host_context', side_effect=AssertionError('provider context forbidden')):
            before = {p.name: p.read_bytes() for p in self.blobs.iterdir()}
            self.assertTrue(query())
            self.assertEqual(before, {p.name: p.read_bytes() for p in self.blobs.iterdir()})
            production.MonthlyBudget(self.blobs).block_quota()
            before = {p.name: p.read_bytes() for p in self.blobs.iterdir()}
            self.assertFalse(query())
            self.assertEqual(before, {p.name: p.read_bytes() for p in self.blobs.iterdir()})

    def test_outbound_query_rejects_untrusted_attestation_and_wrong_identity(self):
        value = json.loads(self.host.read_text())
        value['free_quota_only_confirmed'] = True
        self.host.write_text(json.dumps(value))
        self.assertFalse(production.is_ingress_outbound_active(self.host, owner=self.who['sender'], chat=self.who['chat']))
        with self.trusted_host():
            self.assertFalse(production.is_ingress_outbound_active(self.host, owner='other', chat=self.who['chat']))
