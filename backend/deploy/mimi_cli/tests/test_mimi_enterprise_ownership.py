"""Real C1 route authority; the native SessionDB interface is controlled."""
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from assisthub_core.store import Store
from assisthub_core.ui26_profiles import NativeReadback, ProfileError
from server.shared.transport import ApiError
from server.shared.profiles_host import ProfilesHost
from deploy.mimi_cli.mimi_enterprise_ownership import C1NativeSessionOwnership
from deploy.mimi_cli.ui26_finance_action_journal import NativeFinanceActionJournal


class NativeDB:
    def __init__(self):
        self.conn=sqlite3.connect(':memory:',check_same_thread=False)
        self.conn.row_factory=sqlite3.Row
        self.conn.execute('PRAGMA foreign_keys=ON')
        self.conn.execute('CREATE TABLE sessions(id TEXT PRIMARY KEY,source TEXT,user_id TEXT,profile_name TEXT)')
        self.conn.execute('CREATE TABLE messages(id INTEGER PRIMARY KEY,session_id TEXT,role TEXT,content TEXT)')
        self.lock=threading.RLock()
    def _execute_write(self, fn):
        with self.lock:
            try:
                value=fn(self.conn); self.conn.commit(); return value
            except BaseException:
                self.conn.rollback(); raise
    def _read_all(self, sql, args=()):
        with self.lock: return self.conn.execute(sql,args).fetchall()


class C1JournalTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir='/private/tmp'); root=Path(self.tmp.name)
        self.store=Store(root/'db',root/'blobs'); self.db=NativeDB(); self.port=object()
        self.identity=dict(authenticated=True,principal='owner',profile='default')
        self.host=ProfilesHost(SimpleNamespace(store=self.store), selectors={('owner','default'):'s'},
            identity_for=lambda s:self.identity if s=='s' else None,
            scopes={('owner','default'):dict(bindings={'mimi':'default'},config_revision='1',
                native_port=self.port,clients={'default':object()},issuer_id='test',issuer_key=b'x'*32)})
        svc=self.host.services[('owner','default')]
        r=svc.reserve('mimi','key'); a=svc.mark_native_attempt(self.port,r['route_id'],r['revision'])
        self.route=svc.complete_native(self.port,NativeReadback(a['route_id'],a['attempt_id'],a['native_sid'],'default','created'),a['revision'])
        self.sid=self.route['native_sid']
        self.db._execute_write(lambda c:c.execute('INSERT INTO sessions VALUES (?,?,?,?)',(self.sid,'api_server',None,None)))
        self.db._execute_write(lambda c:c.execute('INSERT INTO messages VALUES (?,?,?,?)',(1,self.sid,'user','actual user event')))
        self.owner=C1NativeSessionOwnership(self.host,self.db,'owner','default')
        self.journal=NativeFinanceActionJournal(self.owner); self.journal.install(self.identity)
        self.ref=dict(source_ref=dict(surface='ui26-attachments',session_id=self.sid,request_key='upload'),
            revision='upload',sha256='a'*64,mime='application/pdf',original_name='a.pdf',blob_ref='blob:fixture',
            fetched_at='2026-01-01T00:00:00Z',locators=[],kind='original')
    def tearDown(self):
        self.db.conn.close(); self.store.close(); self.tmp.cleanup()
    def record(self):
        return self.journal.record(self.identity,session_id=self.sid,action='read',request_id='r',customer='local',
            generation=self.owner.generation(self.identity,self.sid),material=self.ref,pages=[1],document_id='doc')
    def test_owned_message_journal_and_revoke(self):
        self.assertEqual(self.owner.message(self.identity,self.sid,'1')['content'],'actual user event')
        action=self.record(); self.assertEqual(self.journal.read(self.identity,session_id=self.sid,action_id=action)['intent']['document_id'],'doc')
        with self.assertRaises((ApiError, PermissionError)): self.owner.message(dict(self.identity,principal='foreign'),self.sid,'1')
        self.host.services[('owner','default')].revoke(self.port,self.route['route_id'],self.route['revision'])
        with self.assertRaises((ProfileError, ApiError, PermissionError)): self.journal.read(self.identity,session_id=self.sid,action_id=action)
    def test_inbox_locked_message_checks_route_seat_and_current_body(self):
        identity = dict(self.identity, allowed_sessions=[self.sid], allowed_seats=['mimi'])
        generation = self.owner.generation(identity, self.sid)
        with self.owner.hold(identity, self.sid, generation):
            row = self.owner.inbox_message_locked(identity, self.sid, 'mimi', generation, '1')
            self.assertEqual(row['content'], 'actual user event')
            with self.assertRaises(PermissionError):
                self.owner.inbox_message_locked(identity, self.sid, 'other', generation, '1')
        self.db._execute_write(lambda c: c.execute("UPDATE messages SET content='updated' WHERE id=1"))
        with self.owner.hold(identity, self.sid, generation):
            self.assertEqual(self.owner.inbox_message_locked(identity, self.sid, 'mimi', generation, '1')['content'], 'updated')
        self.host.services[('owner','default')].revoke(self.port,self.route['route_id'],self.route['revision'])
        with self.assertRaises((ProfileError, ApiError, PermissionError)):
            with self.owner.hold(identity, self.sid, generation):
                self.owner.inbox_message_locked(identity, self.sid, 'mimi', generation, '1')

    def test_inbox_locked_read_with_real_native_session_db(self):
        from hermes_state import SessionDB
        native = SessionDB(Path(self.tmp.name) / 'native-real.db')
        try:
            native.create_session(self.sid, 'api_server', user_id='owner', profile_name='default')
            mid = str(native.append_message(self.sid, 'assistant', 'native original'))
            owner = C1NativeSessionOwnership(self.host, native, 'owner', 'default')
            identity = dict(self.identity, allowed_sessions=[self.sid], allowed_seats=['mimi'])
            generation = owner.generation(identity, self.sid)
            with owner.hold(identity, self.sid, generation):
                self.assertEqual(owner.inbox_message_locked(identity, self.sid, 'mimi', generation, mid)['content'], 'native original')
            with self.assertRaises(PermissionError):
                with owner.hold(identity, self.sid, generation):
                    owner.inbox_message_locked(dict(identity, allowed_sessions=[]), self.sid, 'mimi', generation, mid)
        finally:
            native.close()

    def test_revoke_after_capture_before_record_denies(self):
        original=self.host.capture_authority
        def revoke_after_capture(identity,sid):
            fence=original(identity,sid)
            self.host.services[('owner','default')].revoke(self.port,self.route['route_id'],self.route['revision'])
            return fence
        with patch.object(self.host,'capture_authority',side_effect=revoke_after_capture):
            with self.assertRaises((ProfileError, ApiError, PermissionError)): self.record()
        self.assertEqual(self.db._read_all('SELECT * FROM ui26_finance_actions'),[])

    def test_record_holds_c1_fence_until_native_transaction_finishes(self):
        entered=threading.Event(); release=threading.Event(); revoked=threading.Event(); errors=[]
        execute=self.db._execute_write
        def delayed(fn):
            def inner(conn):
                result=fn(conn); entered.set()
                if not release.wait(3): raise RuntimeError('test timed out')
                return result
            return execute(inner)
        self.db._execute_write=delayed
        def record():
            try: self.record()
            except BaseException as exc: errors.append(exc)
        def revoke():
            try:
                self.host.services[('owner','default')].revoke(self.port,self.route['route_id'],self.route['revision'])
                revoked.set()
            except BaseException as exc: errors.append(exc)
        worker=threading.Thread(target=record); worker.start()
        self.assertTrue(entered.wait(3))
        other=threading.Thread(target=revoke); other.start()
        self.assertFalse(revoked.wait(.1))
        release.set(); worker.join(3); other.join(3)
        self.assertFalse(worker.is_alive()); self.assertFalse(other.is_alive())
        self.assertEqual(errors,[]); self.assertTrue(revoked.is_set())
