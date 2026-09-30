"""Real AF_UNIX Core/default identity and durable authorization; no external IO."""
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from assisthub_core import contracts
from assisthub_core.core_protocol import CoreClient,CoreError
from assisthub_core.server import CoreServer
from assisthub_core.store import Store,MIGRATIONS
from assisthub_core.service_host import environment_scopes
from assisthub_core.p34 import SignedP34Client,digest,load_service_key

IDENTITY={'owner':'owner','chat':'chat','profile':'default','scope':'default'}
KEY=b'x'*32


class P34SocketTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir='/tmp');self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()
        self.server=CoreServer(self.root/'db',self.root/'blobs',self.root/'sock',
            service_scopes={'default':{k:v for k,v in IDENTITY.items() if k!='scope'}},p34_key=KEY)
        self.server.start();self.addCleanup(lambda:self.server.stop())
        self.client=CoreClient(self.root/'sock');self.port=SignedP34Client(self.client,KEY)

    def register(self,text='first',message='message'):
        return self.port.call('register_turn',{'identity':IDENTITY,'message_id':message,'input_hash':digest(text)})['event_key']

    def test_live_identity_authenticated_only_and_unsigned_business_denied(self):
        self.assertEqual(self.port.call('identity'),IDENTITY)
        self.assertEqual(self.port.identity('default'),{k:v for k,v in IDENTITY.items() if k!='scope'})
        with self.assertRaises(CoreError):self.client.call('p34',{'scope':'default','operation':'identity','args':{}})
        with self.assertRaises(CoreError):SignedP34Client(self.client,b'y'*32).call('identity')
        with self.assertRaises(CoreError):SignedP34Client(self.client,KEY,clock=lambda:0).call('identity')
        with self.assertRaises(CoreError):self.client.research('create_research_request',{'operation':'inspect_github','request_key':'fake','payload':{}},scope='default')
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM research_requests').fetchone()[0],0)

    def test_turn_operation_binding_conflicts_cancel_and_restart(self):
        event=self.register();self.assertEqual(event,self.register())
        with self.assertRaises(CoreError):self.register('changed')
        for field in ('scope','owner','chat','profile'):
            with self.subTest(field=field),self.assertRaises(CoreError):
                self.port.call('register_turn',{'identity':dict(IDENTITY,**{field:'other'}),'message_id':'other','input_hash':digest('x')})
        args={'event_key':event,'tool':'inspect_github','arguments_hash':digest({'repo':'a/b'})}
        first=self.port.call('authorize',args);self.assertTrue(first['created'])
        self.assertFalse(self.port.call('authorize',args)['created'])
        with self.assertRaises(CoreError):self.port.call('authorize',dict(args,arguments_hash=digest({'repo':'c/d'})))
        with self.assertRaises(CoreError):self.port.call('authorize',dict(args,tool='execute_approved_action'))
        self.port.call('cancel_turn',{'event_key':event})
        self.server.stop()
        self.server=CoreServer(self.root/'db',self.root/'blobs',self.root/'sock',
            service_scopes={'default':{k:v for k,v in IDENTITY.items() if k!='scope'}},p34_key=KEY)
        self.server.start()
        self.assertTrue(self.port.call('read_turn',{'event_key':event})['cancelled'])
        with self.assertRaises(CoreError):self.port.call('authorize',args)
        self.assertEqual(self.server.store.conn.execute('SELECT count(*) FROM p34_operations').fetchone()[0],1)

    def test_saved_reader_grant_cannot_write_or_select_other_domain(self):
        event=self.register();key=self.port.call('authorize',{'event_key':event,'tool':'get_research_result','arguments_hash':digest({'execution_id':'x'})})['request_key']
        for domain,op,args in (('research','create_research_request',{'operation':'research_public','request_key':key,'payload':{}}),
                ('resources','start_ebook_request',{'query':{},'request_key':key}),('learning','query_records',{})):
            with self.subTest(domain=domain),self.assertRaises(CoreError):self.port.business(domain,op,args,key)

    def test_missing_or_changed_default_identity_fails_closed(self):
        self.server.services.scopes.clear()
        with self.assertRaises(CoreError):self.port.call('identity')
        self.server.services.scopes['default']={'owner':'owner','chat':'chat','profile':'frugal'}
        with self.assertRaises(CoreError):self.port.call('identity')
        self.server.services.p34=None
        with self.assertRaises(CoreError):self.port.call('identity')


class P34MigrationTests(unittest.TestCase):
    def test_v15_rows_and_definitions_survive_atomic_v16_upgrade(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td);db=root/'db'
            with sqlite3.connect(db) as conn:
                for version,path in MIGRATIONS:
                    if version<=15:conn.executescript(path.read_text())
                conn.execute("INSERT INTO schema_meta VALUES('schema_version','15')")
                conn.execute("INSERT INTO tasks(task_id,title,status,origin,version,created_at,updated_at) VALUES('t','fixture','open','manual',1,'now','now')")
                conn.execute("INSERT INTO day_plans VALUES('p','t','2026-09-30',30,'locked','r','now','now')")
                tables=dict(conn.execute("SELECT name,sql FROM sqlite_master WHERE type='table'"))
                rows={name:conn.execute('SELECT * FROM '+name).fetchall() for name in tables if name!='schema_meta'}
            with Store(db,root/'blobs') as store:
                self.assertEqual(store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],'16')
                for name,sql in tables.items():
                    self.assertEqual(store.conn.execute('SELECT sql FROM sqlite_master WHERE name=?',(name,)).fetchone()[0],sql)
                    if name!='schema_meta':self.assertEqual([tuple(r) for r in store.conn.execute('SELECT * FROM '+name)],rows[name])
                self.assertEqual(store.conn.execute('PRAGMA foreign_key_check').fetchall(),[])
                self.assertEqual(store.conn.execute('PRAGMA integrity_check').fetchone()[0],'ok')

    def test_environment_default_requires_owner_and_chat(self):
        with patch.dict(os.environ,{'DEFAULT_OWNER_ID':'owner','DEFAULT_CHAT_ID':'chat'},clear=True):
            self.assertEqual(environment_scopes()['default'],{k:v for k,v in IDENTITY.items() if k!='scope'})
        with patch.dict(os.environ,{'DEFAULT_OWNER_ID':'owner'},clear=True):self.assertNotIn('default',environment_scopes())

    def test_private_key_layout_rejects_bad_mode_and_symlink(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as td:
            root=Path(td).resolve();key=root/'key';key.write_bytes(KEY);key.chmod(0o600)
            self.assertEqual(load_service_key(key),KEY)
            key.chmod(0o644)
            with self.assertRaises(ValueError):load_service_key(key)
            key.chmod(0o600);(root/'link').symlink_to(key)
            with self.assertRaises(OSError):load_service_key(root/'link')
