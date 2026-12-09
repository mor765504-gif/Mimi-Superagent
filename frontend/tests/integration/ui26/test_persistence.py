"""Synthetic schema20 -> actual registered migrations -> reopen and IPC checks."""
import os
from datetime import datetime, timezone
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[3]
BACKEND=Path(os.environ.get('UI26_BACKEND', ROOT.parent/'backend')).resolve()
sys.path[:0]=[str(ROOT),str(BACKEND),str(BACKEND/'core')]
from assisthub_core import store,contracts
from assisthub_core.memory_service import bind_host_memory,MemoryService
from assisthub_core.core_protocol import CoreClient,CoreError
from isolated_host import build,SELECTOR,MEMORY_GRANT


class PersistenceChecks(unittest.TestCase):
    def test_prior_schema20_migrates_preserving_rows_tombstones_and_reopen(self):
        with tempfile.TemporaryDirectory(prefix='u26-migrate-',dir='/tmp') as directory:
            root=Path(directory).resolve();db=root/'core.db';blobs=root/'blobs'
            # Construct the actual previous Store schema, not a copied SQL model.
            with patch.object(contracts,'SCHEMA_VERSION',20),patch.object(store,'MIGRATIONS',store.MIGRATIONS[:20]):
                previous=store.Store(db,blobs)
                guard=bind_host_memory(previous,provision=True)
                memory=MemoryService(previous,{'old':dict(owner_ref='owner',scope='shared:preferences',read=True,write=True)},lambda:datetime.now(timezone.utc),recovery_guard=guard)
                task=previous.command('record_task',dict(title='Schema20 retained row',request_key='old-task'))['task']
                remembered=memory.call('upsert_context',dict(subject_key='forgotten',summary='Erase this plaintext',request_key='old-remember',expected_version=0,expected_scope_revision='0'),'old')
                forgotten=memory.call('withdraw_context',dict(subject_key='forgotten',request_key='old-forget',expected_version=1,expected_scope_revision='1'),'old')
                self.assertTrue(forgotten['applied'])
                before=memory.call('get_memory_snapshot',{},'old')
                self.assertTrue(before['tombstones']);self.assertEqual(before['facts'],[])
                self.assertEqual(previous.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],'20')
                guard.retire();previous.close()
            upgraded=store.Store(db,blobs)
            self.assertEqual(upgraded.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],str(contracts.SCHEMA_VERSION))
            self.assertEqual(upgraded.conn.execute('SELECT title FROM tasks WHERE task_id=?',(task['task_id'],)).fetchone()[0],'Schema20 retained row')
            guard=bind_host_memory(upgraded)
            memory=MemoryService(upgraded,{'old':dict(owner_ref='owner',scope='shared:preferences',read=True,write=True)},lambda:datetime.now(timezone.utc),recovery_guard=guard)
            after=memory.call('get_memory_snapshot',{},'old');self.assertEqual(after,before)
            tables={row[0] for row in upgraded.conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertIn('mimi_goals',tables);self.assertIn('chat_feedback',tables)
            self.assertNotIn('ui26_flag_decisions',tables);self.assertNotIn('ui26_workshop_holds',tables)
            with self.assertRaises(store.WriterLockError):store.Store(db,blobs)
            guard.retire();upgraded.close()
            reopened=store.Store(db,blobs)
            self.assertEqual(reopened.conn.execute('SELECT title FROM tasks WHERE task_id=?',(task['task_id'],)).fetchone()[0],'Schema20 retained row')
            reopened.close()

    def test_real_owner_socket_registry_and_service_group_rejection(self):
        from assisthub_core.server import CoreServer
        with tempfile.TemporaryDirectory(prefix='u26-ipc-',dir='/tmp') as directory:
            root=Path(directory).resolve();root.chmod(0o700)
            server=CoreServer(root/'core.db',root/'blobs',root/'service.sock',host_socket_path=root/'host.sock',service_scopes={})
            cleanup=None
            try:
                app,cleanup=build(server.services,ROOT,root)
                server.start()
                client=CoreClient(root/'host.sock');unprivileged=CoreClient(root/'service.sock')
                request=dict(selector=SELECTOR,operation='get',args={})
                self.assertEqual(client.call('ui26_preferences',request)['version'],0)
                self.assertEqual(client.call('gu_renderer',dict(selector=SELECTOR,operation='history',args=dict(session_id='session-a'))),[])
                for domain in ('ui26_preferences','ui26_connections','gu_renderer','ui26_chat_feedback','ui26_routines'):
                    with self.assertRaises(CoreError) as error:unprivileged.call(domain,request)
                    self.assertEqual(error.exception.code,'SERVICE_REJECTED')
                app.test_boundary['identities'].clear()
                with self.assertRaises(CoreError) as error:client.call('ui26_preferences',request)
                self.assertEqual(error.exception.code,'SERVICE_REJECTED')
            finally:
                if cleanup:cleanup()
                server.stop()

if __name__=='__main__':unittest.main()
