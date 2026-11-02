import tempfile, unittest
from pathlib import Path
from assisthub_core.store import Store
from assisthub_core.groups import GroupsService
from assisthub_core.service_host import CoreServiceHost
from assisthub_core.memory_service import _writer_fence

class GroupTransactionTest(unittest.TestCase):
    def test_read_in_writer_transaction_does_not_commit_and_write_is_denied(self):
        with tempfile.TemporaryDirectory(prefix='groups300-') as tmp:
            root=Path(tmp);store=Store(root/'db',root/'blobs')
            try:
                CoreServiceHost(store,scopes={})
                _writer_fence(store)  # same setup used by the trusted finance factory
                groups=GroupsService(store); identity=dict(authenticated=True,principal='alice',profile='work',allowed_sessions=[])
                self.assertEqual(groups.call('list',{},identity),[])
                with store._lock:
                    store.conn.execute('BEGIN IMMEDIATE')
                    store.conn.execute("INSERT INTO finance_documents VALUES ('sentinel','r1')")
                    self.assertEqual(groups.call('list',{},identity),[])
                    self.assertTrue(store.conn.in_transaction)
                    with self.assertRaises(RuntimeError):groups.call('reserve',{},identity)
                    self.assertTrue(store.conn.in_transaction)
                    store.conn.execute('ROLLBACK')
                self.assertIsNone(store.conn.execute("SELECT 1 FROM finance_documents WHERE document_id='sentinel'").fetchone())
            finally:store.close()
if __name__=='__main__':unittest.main(verbosity=2)
