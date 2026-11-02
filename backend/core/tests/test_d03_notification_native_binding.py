"""Native source and shared fence checks; no fixture policy is an authority."""
import tempfile
import asyncio
import json
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from adapters.secretary_school.turn_auth import TurnSigner, TurnVerifier
from assisthub_core.core_protocol import CoreClient, CoreError, CoreSession
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot, FencedAuthorityPort, Grant
from assisthub_core.server import CoreServer
from core.tests.test_material_authority import event, material
from deploy.mimi_cli.enterprise_native_context import NativeEnterpriseIdentityBindings


class NativeFenceTests(unittest.TestCase):
    def test_actual_policy_native_projection_and_outbox_consumer(self):
        from adapters.ui26_connections import ConnectionService
        from adapters.notify.ui26_notifications import NotificationHost, NotificationService, NotificationSources, ReservedOutbox, TrustedChannels
        from deploy.hermes.plugins.wecom_outbox.consumer import OutboxConsumer
        from deploy.hermes.plugins.wecom_outbox.tests.test_consumer import FakeAdapter
        class Source:
            def observe(self):
                return {'configured':True, 'authorized':True, 'healthy':True, 'target':'bot',
                        'permissions':['receive'], 'lifecycle_enabled':True}
        with tempfile.TemporaryDirectory(prefix='d03-native-send-') as tmp:
            root = Path(tmp); key = b'x'*32
            server = CoreServer(root/'db', root/'blobs', root/'core.sock', host_socket_path=root/'host.sock',
                service_scopes={}, material_turn_verifier=TurnVerifier(key, owner='owner', chat='chat'))
            bindings = server.install_native_enterprise_bindings()
            self.assertIs(bindings,server.services.native_enterprise_bindings)
            self.assertIs(bindings.fence,server.notification_fence)
            self.assertIs(server.store.notification_fence,server.notification_fence)
            connections = ConnectionService(server.store, {('owner','secretary-school'):{'wecom':Source()}},
                {('owner','secretary-school'):{'wecom':{'receive'}}})
            server.store.conn.execute('INSERT INTO ui26_source_bindings VALUES (?,?,?,?,?,?)',
                                      ('owner','secretary-school','wecom','bot',1,1))
            self.assertIsNotNone(server.store.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ui26_notification_native_bindings'").fetchone())
            server.store.conn.commit()
            identity = {'authenticated':True, 'principal':'owner', 'profile':'secretary-school', 'allowed_sessions':['session']}
            service = NotificationService(server.store, ReservedOutbox(root/'spool',source='ui26'),
                NotificationSources(lambda path:{'session_id':'session','data':[{'id':'message','session_id':'session','content':'hello'}]}, None),
                TrustedChannels(connections, {('owner','secretary-school'):{'channel':{'label':'C','to':'chat:test','binding_target':'bot'}}}))
            server.configure_native_notification(bindings, service, lambda binding, row:identity)
            server.start()
            try:
                with CoreSession(root/'host.sock') as source:
                    challenge = source.material_authority('challenge', {})
                    payload = {'challenge':challenge, 'materials':[material()], 'actions':['read']}
                    signed = TurnSigner(key, owner='owner', chat='chat').issue(event(), 'material_issue', payload)
                    native = source.material_authority('issue', {'payload':payload, 'credential':signed})
                    item = service.submit(identity, {'reference':{'session_id':'session','message_id':'message'},
                                                    'channel_id':'channel','dedupe_key':'one','action':'notify'})['item']
                    envelope = json.loads((root/'spool'/'new'/(item['outbox_id']+'.json')).read_text())
                    with self.assertRaises(CoreError) as missing:
                        CoreClient(root/'host.sock').notification_acquire(item['outbox_id'], envelope)
                    self.assertEqual(missing.exception.code, 'SERVICE_REJECTED')
                    authority = FencedAuthorityPort(AuthoritySnapshot('owner', True, ()), server.notification_fence)
                    bindings.register(native, customer='customer', principal='owner', session='session',
                                      generation=1, role='owner', authority=authority)
                    host=NotificationHost(service,lambda selector:identity,native_bindings=bindings)
                    def native_queue(key):
                        return host.call({'selector':native['selector'],'operation':'submit',
                            'payload':{'reference':{'session_id':'session','message_id':'message'},
                            'channel_id':'channel','dedupe_key':key,'action':'notify'}})['item']
                    protected=native_queue('native-one')
                    grant=Grant('customer','owner','owner','notification',protected['outbox_id'],'notification.send',
                                datetime.now(timezone.utc)+timedelta(hours=1),False)
                    authority.replace(AuthoritySnapshot('owner', True, (grant,)))
                    adapter = FakeAdapter()
                    with patch.dict('os.environ', {'ASSISTHUB_CORE_HOST_SOCKET':str(root/'host.sock')}):
                        asyncio.run(OutboxConsumer(root/'spool',lambda:adapter).process_once())
                    self.assertEqual(len(adapter.calls), 1)
                    self.assertTrue((root/'spool'/'sent'/(protected['outbox_id']+'.receipt.json')).is_file())
                    self.assertTrue((root/'spool'/'failed'/(item['outbox_id']+'.receipt.json')).is_file())
                    def queue(key, generation, customer='customer'):
                        if authority.current().active is False:
                            denied=host.call({'selector':native['selector'],'operation':'submit',
                                'payload':{'reference':{'session_id':'session','message_id':'message'},
                                'channel_id':'channel','dedupe_key':key,'action':'notify'}})
                            self.assertEqual(denied['notification_error']['code'],'native_authority_unavailable')
                            authority.replace(AuthoritySnapshot('owner', True, ()))
                        other = native_queue(key)
                        with server.store._lock:
                            server.store.conn.execute('UPDATE ui26_notification_native_bindings SET customer=?, generation=? WHERE outbox_id=?',
                                (customer,generation,other['outbox_id']))
                            server.store.conn.commit()
                        return other
                    def attempt(other, active):
                        new_grant = Grant('customer','owner','owner','notification',other['outbox_id'],
                            'notification.send',datetime.now(timezone.utc)+timedelta(hours=1),False)
                        authority.replace(AuthoritySnapshot('owner', active, (new_grant,)))
                        with patch.dict('os.environ', {'ASSISTHUB_CORE_HOST_SOCKET':str(root/'host.sock')}):
                            asyncio.run(OutboxConsumer(root/'spool',lambda:adapter).process_once())
                        self.assertEqual(len(adapter.calls), 1)
                    attempt(queue('revoked',1), False)
                    attempt(queue('generation-mismatch',2), True)
                    attempt(queue('customer-mismatch',1,customer='other'), True)
                    channel_item = queue('channel-disconnected',1)
                    with server.notification_fence.mutation(), server.store._lock:
                        server.store.conn.execute("UPDATE ui26_source_bindings SET enabled=0 WHERE principal='owner' AND profile='secretary-school' AND source='wecom'")
                        server.store.conn.commit()
                    attempt(channel_item, True)
                    with server.notification_fence.mutation(), server.store._lock:
                        server.store.conn.execute("UPDATE ui26_source_bindings SET enabled=1 WHERE principal='owner' AND profile='secretary-school' AND source='wecom'")
                        server.store.conn.commit()
                    last = queue('source-revoked',1)
                    stop = event('stop-1','/stop'); stop_payload = {'binding':native}
                    source.material_authority('revoke', {'payload':stop_payload,
                        'credential':TurnSigner(key, owner='owner', chat='chat').issue(stop,'material_revoke',stop_payload)})
                    attempt(last, True)
            finally:
                server.stop()

    def test_signed_source_and_policy_replacement_share_nested_fence(self):
        with tempfile.TemporaryDirectory(prefix='d03-native-') as tmp:
            root = Path(tmp)
            key = b'x' * 32
            server = CoreServer(root/'db', root/'blobs', root/'core.sock', host_socket_path=root/'host.sock',
                service_scopes={}, material_turn_verifier=TurnVerifier(key, owner='owner', chat='chat'))
            bindings = NativeEnterpriseIdentityBindings(server.services.material_authority,
                fence=server.notification_fence, store=server.store)
            server.services.install_native_enterprise_bindings(bindings)
            authority = FencedAuthorityPort(AuthoritySnapshot('owner', True, ()), server.notification_fence)
            server.start()
            try:
                with CoreSession(root/'host.sock') as source:
                    challenge = source.material_authority('challenge', {})
                    payload = {'challenge':challenge, 'materials':[material()], 'actions':['read']}
                    signed = TurnSigner(key, owner='owner', chat='chat').issue(event(), 'material_issue', payload)
                    native = source.material_authority('issue', {'payload':payload, 'credential':signed})
                    bindings.register(native, customer='customer', principal='owner', session='session',
                                      generation=1, role='owner', authority=authority)
                    with server.notification_fence.hold():
                        with bindings.session_context(native['selector']) as context:
                            self.assertIsNotNone(context)
                            projection, binding = context
                            self.assertEqual((binding.customer,binding.principal,binding.session,binding.generation),
                                             ('customer','owner','session',1))
                            self.assertEqual(projection.current().authority.principal, 'owner')
                            started, done = threading.Event(), threading.Event()
                            def replace():
                                started.set()
                                authority.replace(AuthoritySnapshot('owner', False, ()))
                                done.set()
                            worker = threading.Thread(target=replace, daemon=True)
                            worker.start(); self.assertTrue(started.wait(2)); self.assertFalse(done.wait(.1))
                    self.assertTrue(done.wait(3)); worker.join()
                    self.assertFalse(authority.current().active)
                    with bindings.session_context(native['selector']) as context:
                        self.assertFalse(context[0].current().authority.active)
            finally:
                server.stop()
