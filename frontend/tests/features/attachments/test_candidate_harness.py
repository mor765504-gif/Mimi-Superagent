"""Focused Store integration for current candidate and original leaf initialization."""
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from isolated_host import MIGRATIONS

ROOT=Path(__file__).resolve().parents[3]


class CandidateHarnessTests(unittest.TestCase):
    def probe(self,candidate):
        env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1',
                 UI26_U09_CANDIDATE_ROOT=str(ROOT) if candidate else '',
                 UI26_U09_BACKEND_ROOT=str(ROOT.parent) if candidate else '')
        code="""
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch
import isolated_host
from assisthub_core import contracts, store as store_module
from isolated_host import Store,initialize_attachment_schema
with tempfile.TemporaryDirectory(prefix='u09-a4-schema-') as temp:
    root=Path(temp)
    if sys.argv[1] == 'registered':
        store=Store(root/'core.db',root/'blobs')
        receipt=initialize_attachment_schema(store)
    else:
        # Reproduce the pre-registration schema with the real first 24 migrations.
        previous=[(v,p) for v,p in store_module.MIGRATIONS if v<25]
        with patch.object(contracts,'SCHEMA_VERSION',24), patch.object(store_module,'MIGRATIONS',previous):
            store=Store(root/'core.db',root/'blobs')
        with patch.object(isolated_host,'MIGRATIONS',previous):
            receipt=initialize_attachment_schema(store)
    try:
        store.conn.execute("INSERT INTO ui26_attachment_uploads (principal,profile,session_id,request_key,original_name,declared_mime,content_sha256,bytes,status) VALUES ('owner','profile','session-a','stable','a.txt','text/plain','hash',1,'registered')")
        store.conn.commit()
        if receipt['mode']=='store_registered_migration':
            assert initialize_attachment_schema(store)==receipt
        assert store.conn.execute("SELECT request_key FROM ui26_attachment_uploads").fetchone()[0]=='stable'
        print(json.dumps(receipt))
    finally:
        store.close()
"""
        result=subprocess.run([sys.executable,'-c',code,'registered' if candidate else 'legacy'],
                              cwd=ROOT/'tests/features/attachments',env=env,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        return json.loads(result.stdout)
    def test_candidate_uses_registered_store_without_replaying_sql_or_losing_data(self):
        receipt=self.probe(True)
        self.assertEqual(receipt['mode'],'store_registered_migration')
        self.assertEqual(receipt['schema_version'],str(MIGRATIONS[-1][0]))
        self.assertEqual([row['version'] for row in receipt['scripts']],[25])
        print('CANDIDATE',json.dumps(receipt))
    def test_original_leaf_still_initializes_pending_fragment(self):
        receipt=self.probe(False)
        self.assertEqual(receipt['mode'],'legacy_leaf_pending_fragment')
        self.assertTrue(receipt['scripts'][0]['path'].endswith('ui26_schema_attachments.sql'))
        print('LEAF',json.dumps(receipt))
if __name__=='__main__':unittest.main()
