"""Real Core check for the missing ProductRuntime material-authority input."""
import tempfile
import unittest
from pathlib import Path

from assisthub_core.core_protocol import CoreError, CoreSession
from assisthub_core.server import CoreServer


class MaterialAuthorityWiringTests(unittest.TestCase):
    def test_enterprise_bindings_do_not_create_material_authority(self):
        with tempfile.TemporaryDirectory(prefix='mimi-a4-', dir='/private/tmp') as tmp:
            root = Path(tmp)
            server = CoreServer(root / 'core.db', root / 'blobs', root / 'core.sock',
                                host_socket_path=root / 'host.sock',
                                tool_owner_ref='owner', tool_scope='shared',
                                memory_bindings={'owner-memory': dict(
                                    owner_ref='owner', scope='shared', read=True, write=True)})
            try:
                bindings = server.install_native_enterprise_bindings()
                self.assertIs(bindings, server.services.native_enterprise_bindings)
                self.assertIsNone(server.services.material_authority.verifier)
                server.start()
                with CoreSession(root / 'host.sock') as session:
                    with self.assertRaises(CoreError) as rejected:
                        session.material_authority('challenge', {})
                    self.assertEqual(rejected.exception.code, 'SERVICE_UNAVAILABLE')
                self.assertEqual(server.services.material_authority.grants, {})
            finally:
                server.stop()


class OwnedPreparationTests(unittest.TestCase):
    def test_owned_verifier_preserves_scope_payload_and_replay(self):
        import uuid
        from deploy.mimi_cli.mimi_enterprise import MimiEnterprise
        from core.tests.test_material_authority import material
        with tempfile.TemporaryDirectory(prefix='mimi-a4-', dir='/private/tmp') as tmp:
            root = Path(tmp)
            owner = MimiEnterprise(root, 'owner', 'default', str(uuid.uuid4()))
            server = CoreServer(root/'db', root/'blobs', root/'public.sock',
                host_socket_path=root/'host.sock', material_turn_verifier=owner.material_turn_verifier)
            owner.bind_core(server)
            try:
                server.start()
                with CoreSession(root/'host.sock') as source:
                    challenge = source.material_authority('challenge', {})
                    event = dict(sender='owner', chat='actual-session', profile='default',
                                 event_id='event-1', text='user action')
                    payload = dict(challenge=challenge, materials=[material('event-1')], actions=['read'])
                    signer = owner.material_turn_verifier.signer('actual-session')
                    credential = signer.issue(event, 'material_issue', payload)
                    binding = source.material_authority('issue', dict(payload=payload, credential=credential))
                    self.assertEqual(binding['owner'], 'owner')
                    with self.assertRaises(CoreError):
                        source.material_authority('issue', dict(payload=payload, credential=credential))
                    bad = dict(event, sender='other')
                    from adapters.secretary_school.turn_auth import TurnSigner
                    foreign = TurnSigner(signer.key, owner='other', profile='default', chat='actual-session')
                    with self.assertRaises(CoreError):
                        source.material_authority('issue', dict(payload=payload, credential=foreign.issue(bad, 'material_issue', payload)))
                with self.assertRaises(PermissionError):
                    owner.application_options(None, None, lambda: None)
            finally:
                owner.close(); server.stop()

    def test_sourced_selection_needs_unambiguous_metadata(self):
        from deploy.mimi_cli.mimi_enterprise_source import select_sourced_facts, FinanceMetadataNeedsInput
        def c(row, text):
            return dict(page=1, table=1, row=row, column=1, text=text)
        cells = [c(1, 'USD millions FY 2025'), c(2, '1,234.50')]
        self.assertEqual(select_sourced_facts(cells), [dict(id='cell-1-1-2-1',
            cell=dict(page=1,table=1,row=2,column=1),currency='USD',unit='millions',period='2025')])
        for bad in ([c(1,'USD FY 2025'),c(2,'12')], [c(1,'USD EUR millions FY 2025'),c(2,'12')]):
            with self.assertRaises(FinanceMetadataNeedsInput):
                select_sourced_facts(bad)

class FactReceiptTests(unittest.TestCase):
    def test_selected_cells_produce_durable_receipt_with_core_store(self):
        from core.tests.test_finance_initial_import import InitialImportTest
        from deploy.mimi_cli.finance_first_import import _facts
        from deploy.mimi_cli.mimi_enterprise_source import select_sourced_facts
        from assisthub_core.enterprise_finance.jobs import first_import, initial_import_status
        from assisthub_core.enterprise_finance.repository import SQLiteRepository
        fixture = InitialImportTest('test_changed_intent_and_untrusted_material_are_rejected')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        def produce(document, revision):
            def cell(row, text):
                return dict(document_id=document, revision=revision, page=1, table=1, row=row,
                            column=1, text=text, verification_status='unverified')
            cells = [cell(1, 'USD millions FY 2025'), cell(2, '12.50')]
            return cells, _facts(cells, select_sourced_facts)
        allowed = lambda b, i: b['customer'] == 'customer' and b['session'] == 'chat'
        receipt = first_import(fixture.repo, fixture.binding, 'request', fixture.intent,
                               'customer:doc', 'r1', produce, allowed)
        self.assertEqual(receipt['state'], 'COMPLETE')
        self.assertEqual(fixture.store.conn.execute('SELECT count(*) FROM finance_initial_import_receipts').fetchone()[0], 1)
        self.assertEqual(initial_import_status(SQLiteRepository(fixture.store), fixture.binding, 'request',
                                              fixture.intent, 'customer:doc', allowed), receipt)
        wrong = dict(fixture.binding, session='other')
        with self.assertRaises(PermissionError):
            initial_import_status(fixture.repo, wrong, 'request', fixture.intent, 'customer:doc', allowed)


class DurableDocumentRevocationTests(unittest.TestCase):
    def test_explicit_document_revoke_survives_core_reopen(self):
        import uuid
        from datetime import datetime, timedelta, timezone
        from dataclasses import replace
        from assisthub_core.enterprise_auth.grants import Grant,AuthoritySnapshot,FencedAuthorityPort
        from deploy.mimi_cli.mimi_enterprise import MimiEnterprise
        from deploy.mimi_cli.mimi_enterprise_finance import install_revocation_journal,is_revoked
        with tempfile.TemporaryDirectory(prefix='mrev-',dir='/private/tmp') as td:
            root=Path(td);account=str(uuid.uuid4())
            for phase in ('revoke','reopen'):
                owner=MimiEnterprise(root,'owner','default',account)
                core=CoreServer(root/'db',root/'blobs',root/'core.sock',host_socket_path=root/'host.sock',material_turn_verifier=owner.material_turn_verifier)
                owner.bind_core(core);core.start()
                try:
                    grant=Grant(account,'owner','owner','financial_document','upload-document','read',datetime.now(timezone.utc)+timedelta(minutes=5),False)
                    authority=FencedAuthorityPort(AuthoritySnapshot('owner',True,()),core.notification_fence)
                    install_revocation_journal(owner,authority)
                    if phase=='revoke':
                        authority.replace(AuthoritySnapshot('owner',True,(replace(grant,revoked=True),)))
                    else:
                        self.assertTrue(is_revoked(owner,'upload-document','read'))
                        with self.assertRaises(PermissionError):authority.replace(AuthoritySnapshot('owner',True,(grant,)))
                finally:
                    owner.close();core.stop()


if __name__ == '__main__':
    unittest.main()
