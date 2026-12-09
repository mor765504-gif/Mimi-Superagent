"""Synthetic native-store interface with real Core UDS and policy.

The SQLite fixture is not Hermes SessionDB. Real c075 is independently tested.
"""
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
import threading
import unittest
from datetime import datetime, timedelta, timezone

from assisthub_core.core_protocol import CoreClient, CoreError
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot, Grant
from deploy.mimi_cli.finance_import_factory import bind_finance_import
from deploy.mimi_cli.ui26_finance_action_journal import NativeFinanceActionJournal, NativeFinanceActionHost
from deploy.mimi_cli.ui26_finance_approval import UI26FinanceTypedApprovalProvider, UI26FinanceApprovalProvider
from deploy.mimi_cli.ui26_host import NativeSessionOwnership

spec = importlib.util.spec_from_file_location('_native_wire_fixture', Path(__file__).with_name('test_ui26_native_material.py'))
wire = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wire)


class SyntheticNativeStore:
    """Only the serialized owner interface and sessions table, not Hermes."""
    def __init__(self):
        self.lock = threading.RLock()
        self.conn = sqlite3.connect(':memory:', check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute('PRAGMA foreign_keys=ON')
        self.conn.execute('CREATE TABLE sessions(id TEXT PRIMARY KEY,source TEXT,user_id TEXT,profile_name TEXT)')
        self.conn.execute("INSERT INTO sessions VALUES ('chat','api_server','alice','work')")
        self.conn.commit()

    def _execute_write(self, fn):
        with self.lock:
            try:
                value = fn(self.conn)
                self.conn.commit()
                return value
            except BaseException:
                self.conn.rollback()
                raise

    def _read_all(self, sql, args=()):
        with self.lock:
            return self.conn.execute(sql, args).fetchall()

    def close(self):
        self.conn.close()

    def delete_session(self, session_id):
        return self._execute_write(lambda c: c.execute('DELETE FROM sessions WHERE id=?',(session_id,)).rowcount)


class PortableFinanceActionTests(unittest.TestCase):
    setUp = wire.UI26NativeWireTests.setUp
    configure = wire.UI26NativeWireTests.configure
    selection = wire.UI26NativeWireTests.selection
    signed = wire.UI26NativeWireTests.signed
    open_source = wire.UI26NativeWireTests.open_source
    upload = wire.UI26NativeWireTests.upload

    def setup_native(self):
        self.db = SyntheticNativeStore()
        self.addCleanup(self.db.close)
        self.ownership = NativeSessionOwnership({('alice', 'work'): self.db})
        self.journal = NativeFinanceActionJournal(self.ownership)
        self.journal.install(self.identity)
        self.journal.install(self.identity)

    def test_journal_owner_delete_and_conflict(self):
        self.setup_native()
        ref=dict(source_ref=dict(surface='ui26-attachments',session_id='chat',request_key='upload1'),
                 revision='upload1',sha256='a'*64,mime='application/pdf',original_name='a.pdf',
                 blob_ref='blob:test',fetched_at='2026-01-01T00:00:00Z',locators=[],kind='original')
        action=self.journal.record(self.identity,session_id='chat',action='read',request_id='r',customer='customer',
                                   generation=1,material=ref,pages=[1],document_id='doc')
        with self.assertRaises(sqlite3.IntegrityError):
            self.db._execute_write(lambda c:c.execute('DELETE FROM ui26_finance_actions WHERE action_id=?',(action,)))
        self.assertEqual(self.db.delete_session('chat'),1)
        self.assertEqual(self.db._read_all('SELECT * FROM ui26_finance_actions'),[])
        with self.assertRaises(PermissionError):
            self.journal.read(self.identity,session_id='chat',action_id=action)

    def test_conflicting_table_is_not_replaced(self):
        self.db = SyntheticNativeStore()
        self.addCleanup(self.db.close)
        self.db._execute_write(lambda c:c.execute('CREATE TABLE ui26_finance_actions(wrong TEXT)'))
        journal=NativeFinanceActionJournal(NativeSessionOwnership({('alice','work'):self.db}))
        with self.assertRaises(ValueError): journal.install(self.identity)
        self.assertEqual([r['name'] for r in self.db._read_all('PRAGMA table_info(ui26_finance_actions)')],['wrong'])
        self.assertEqual(self.db._read_all("SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'ui26_finance_actions_%'"),[])

    def test_actual_uds_typed_approvals_and_denials(self):
        self.setup_native(); self.configure(); self.server.start()
        source,native,policy,snapshot=self.open_source()
        ref=self.upload()
        stable=json.dumps(['customer','alice','work',ref],sort_keys=True,separators=(',',':'))
        doc='upload-'+hashlib.sha256(stable.encode()).hexdigest()[:32]
        grant=Grant('customer','alice','reader','financial_document',doc,'write',
                    datetime.now(timezone.utc)+timedelta(minutes=5),False)
        from deploy.mimi_cli.enterprise_service import FINANCE
        coarse = tuple(Grant('customer','alice','reader','enterprise_finance',op,'execute',
            datetime.now(timezone.utc)+timedelta(minutes=5),False) for op in FINANCE)
        policy.replace(AuthoritySnapshot('alice',True,snapshot.grants+(grant,)+coarse))
        native_source=self.server.services.material_authority.ui26_native_source
        provider=UI26FinanceTypedApprovalProvider(source=native_source,session_for=lambda _:source,
            signer_for=lambda _:self.signer,host_for=lambda _:'synthetic-host',store_epoch_for=lambda _:'synthetic-epoch')
        service,port=bind_finance_import(self.server.services,bindings=self.bindings,materials=self.materials,
            native_provider=provider,native_action_journal=self.journal)
        client=CoreClient(self.host)
        def rpc(op,args,selector=None):
            return client.call('enterprise_finance',dict(selector=selector or native['selector'],operation=op,args=args))
        rid=rpc('import_prepare',dict(upload_key='upload1',request_key='r',pages=[1]))['payload']['request_id']
        host=NativeFinanceActionHost(core=client,journal=self.journal,session_for=lambda _:source,signer_for=lambda _:self.signer)
        def admit(op,identity=None):
            return host.admit(selector=native['selector'],operation=op,request_id=rid,identity=identity or self.identity)
        packet=admit('import_approve_read')
        before=len(self.db._read_all('SELECT * FROM ui26_finance_actions'))
        unconfigured=NativeFinanceActionHost(core=client,journal=self.journal,session_for=lambda _:source,signer_for=lambda _:None)
        with self.assertRaises(PermissionError):
            unconfigured.admit(selector=native['selector'],operation='import_approve_read',request_id=rid,identity=self.identity)
        self.assertEqual(len(self.db._read_all('SELECT * FROM ui26_finance_actions')),before)
        for identity in (dict(self.identity,principal='mallory'),dict(self.identity,profile='other')):
            with self.assertRaises(PermissionError): admit('import_approve_read',identity)
        def approve(op,action): return rpc(op,dict(request_id=rid,authenticated_action=action))
        wrong_challenge=dict(packet,payload=dict(packet['payload'],challenge=dict(epoch='wrong',nonce='wrong')))
        with self.assertRaises(CoreError): approve('import_approve_read',wrong_challenge)
        for field,value in (('pages',[2]),('generation',2),('customer','other'),('action','processing')):
            altered=dict(packet,payload=dict(packet['payload'],intent=dict(packet['payload']['intent'],**{field:value})))
            with self.subTest(field=field),self.assertRaises(CoreError): approve('import_approve_read',altered)
        self.generation=2
        with self.assertRaises(CoreError): approve('import_approve_read',packet)
        self.generation=1
        self.db._execute_write(lambda c:c.execute("UPDATE sessions SET profile_name='other'"))
        with self.assertRaises(CoreError): approve('import_approve_read',packet)
        self.db._execute_write(lambda c:c.execute("UPDATE sessions SET profile_name='work'"))
        legacy=UI26FinanceApprovalProvider(source=native_source,session_for=lambda _:source,signer_for=lambda _:self.signer,
            selection_for=lambda *args:self.selection('read'),host_for=lambda _:'host',store_epoch_for=lambda _:'epoch')
        for unavailable in (legacy,None):
            port.provider=unavailable
            with self.assertRaises(CoreError): approve('import_approve_read',packet)
        port.provider=provider
        self.assertEqual(approve('import_approve_read',packet)['payload']['state'],'AWAITING_PROCESSING')
        with self.assertRaises(CoreError): approve('import_approve_read',packet)
        with self.assertRaises(CoreError): approve('import_approve_processing',packet)
        processing=admit('import_approve_processing')
        self.assertNotEqual(packet['payload']['action_id'],processing['payload']['action_id'])
        self.assertEqual(approve('import_approve_processing',processing)['payload']['state'],'APPROVED')
        # Coarse commit revoke preserves accepted pending approvals and zero effects.
        admitted = snapshot.grants+(grant,)+coarse
        policy.replace(AuthoritySnapshot('alice',True,tuple(g for g in admitted if g.object_id!='import_commit')))
        effects=[]
        with self.assertRaises(PermissionError):
            with port.effect_context(native['selector'],request_id=rid):effects.append('parser')
        self.assertEqual(effects,[])
        self.assertEqual(port._requests[rid]['state'],'APPROVED')
        policy.replace(AuthoritySnapshot('alice',True,admitted))
        # An actual typed approval returns from its native provider after revoke.
        # No proof/state/result is released and preparation is retained.
        rid=rpc('import_prepare',dict(upload_key='upload1',request_key='wait-revoke',pages=[1]))['payload']['request_id']
        packet=admit('import_approve_read')
        request_read=provider.request_read
        def returning_after_revoke(**kwargs):
            proof=request_read(**kwargs)
            policy.replace(AuthoritySnapshot('alice',True,tuple(g for g in admitted if g.object_id!='import_approve_read')))
            return proof
        provider.request_read=returning_after_revoke
        with self.assertRaises(CoreError):approve('import_approve_read',packet)
        self.assertEqual(port._requests[rid]['state'],'AWAITING_READ')
        self.assertIsNone(port._requests[rid]['read'])
        self.assertEqual(effects,[])
        policy.replace(AuthoritySnapshot('alice',False,snapshot.grants+(grant,)))
        with self.assertRaises(CoreError): rpc('import_status',dict(request_id=rid))


if __name__ == '__main__':
    unittest.main()
