"""Focused Store integration for current candidate and original leaf initialization."""
import json
import os
from pathlib import Path
import subprocess
import unittest
ROOT=Path(__file__).resolve().parents[3]
PYTHON='/private/tmp/ui26-u09-runtime/bin/python'
class CandidateHarnessTests(unittest.TestCase):
    def probe(self,candidate):
        env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',
                 UI26_U09_CANDIDATE_ROOT=str(ROOT/'.local/rc-a10/I0') if candidate else '',
                 UI26_U09_BACKEND_ROOT=str(ROOT/'.local/rc-a10/I0/.local/backend') if candidate else '')
        code="""
import json
import tempfile
from pathlib import Path
from isolated_host import Store,initialize_attachment_schema
with tempfile.TemporaryDirectory(prefix='u09-a4-schema-') as temp:
    root=Path(temp)
    store=Store(root/'core.db',root/'blobs')
    try:
        receipt=initialize_attachment_schema(store)
        store.conn.execute("INSERT INTO ui26_attachment_uploads (principal,profile,session_id,request_key,original_name,declared_mime,content_sha256,bytes,status) VALUES ('owner','profile','session-a','stable','a.txt','text/plain','hash',1,'registered')")
        store.conn.commit()
        if receipt['mode']=='store_registered_migration':
            assert initialize_attachment_schema(store)==receipt
        assert store.conn.execute("SELECT request_key FROM ui26_attachment_uploads").fetchone()[0]=='stable'
        print(json.dumps(receipt))
    finally:
        store.close()
"""
        result=subprocess.run([PYTHON,'-c',code],cwd=ROOT/'tests/features/attachments',env=env,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        return json.loads(result.stdout)
    def test_candidate_uses_registered_store_without_replaying_sql_or_losing_data(self):
        receipt=self.probe(True)
        self.assertEqual(receipt['mode'],'store_registered_migration')
        self.assertEqual(receipt['schema_version'],'35')
        self.assertEqual([row['version'] for row in receipt['scripts']],[25])
        print('CANDIDATE',json.dumps(receipt))
    def test_original_leaf_still_initializes_pending_fragment(self):
        receipt=self.probe(False)
        self.assertEqual(receipt['mode'],'legacy_leaf_pending_fragment')
        self.assertTrue(receipt['scripts'][0]['path'].endswith('ui26_schema_attachments.sql'))
        print('LEAF',json.dumps(receipt))
if __name__=='__main__':unittest.main()
