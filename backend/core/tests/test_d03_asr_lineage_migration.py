"""Private schema/atomicity fixture; not a trusted host or production bridge."""
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from assisthub_core import contracts
from assisthub_core.store import Store, MIGRATIONS, _split_sql_statements
from assisthub_core.enterprise_meetings.transcript import Segment, save_revision_result
from assisthub_core.enterprise_meetings.transcript_repository import SQLiteTranscriptRepository

ROOT = Path(__file__).parent

def baseline(path, version):
    c = sqlite3.connect(path, isolation_level=None)
    c.execute('PRAGMA foreign_keys=ON'); c.execute('BEGIN IMMEDIATE')
    for v, p in MIGRATIONS:
        if v <= version:
            for s in _split_sql_statements(p.read_text()): c.execute(s)
    c.execute("INSERT INTO schema_meta VALUES ('schema_version',?)", (str(version),))
    c.execute("INSERT INTO schema_meta VALUES ('sqlite_version',?)", (sqlite3.sqlite_version,))
    if version >= 36: c.execute("INSERT INTO enterprise_transcript_revisions VALUES ('d','manual',1,'[]')")
    c.execute('COMMIT'); c.close()

# A deterministic fake authorized intent for schema/transaction tests only.
def write(s, *, store='store1', attempt='a', task='task', domain='d', transcript='t', expected=0,
          digest='1'*64, original='2'*64, completion='3'*64, fail=None):
    c = s.conn
    with s._lock:
        c.execute('BEGIN IMMEDIATE')
        try:
            row = c.execute('SELECT domain_id,task_ref,transcript_id,expected_revision,intent_sha256,revision FROM enterprise_asr_transcript_receipts WHERE store_id=? AND attempt_id=?',(store,attempt)).fetchone()
            if row:
                if tuple(row[:5]) != (domain,task,transcript,expected,digest): raise ValueError('intent conflict')
                c.commit(); return row[5]
            saved = save_revision_result(SQLiteTranscriptRepository(c, domain), transcript, expected, (Segment('tail',0,1000),), version='c-m/1.0')
            if saved['outcome'] != 'success': raise ValueError('revision conflict')
            if fail == 'between': raise RuntimeError('injected')
            if fail == 'crash_between': os._exit(41)
            c.execute('INSERT INTO enterprise_asr_transcript_receipts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
              (store,attempt,task,attempt,domain,transcript,expected,expected+1,digest,'{"kind":"original"}',original,completion,'["fixture:evidence"]','unknown'))
            if fail == 'crash_both': os._exit(42)
            c.commit()
            if fail == 'crash_committed': os._exit(43)
            return expected+1
        except BaseException:
            c.rollback(); raise

class Candidate(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(); self.addCleanup(self.t.cleanup)
        self.db=Path(self.t.name)/'db'; self.blobs=Path(self.t.name)/'blobs'
    def open(self): return Store(self.db,self.blobs)
    def counts(self,s):
        return (s.conn.execute("SELECT count(*) FROM enterprise_transcript_revisions WHERE transcript_id='t'").fetchone()[0],s.conn.execute('SELECT count(*) FROM enterprise_asr_transcript_receipts').fetchone()[0])
    def test_fresh_upgrade_reopen_and_no_backfill(self):
        self.assertEqual(contracts.SCHEMA_VERSION,42); self.assertEqual(MIGRATIONS[-1][0],42)
        self.assertEqual(MIGRATIONS[38][0],39)
        for v in (None,35,36,37,38,39,40):
            with self.subTest(version=v), tempfile.TemporaryDirectory() as d:
                self.db=Path(d)/'db'; self.blobs=Path(d)/'blobs'
                if v: baseline(self.db,v)
                s=self.open()
                self.assertEqual(s.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],'42')
                self.assertEqual(self.counts(s),(0,0))
                if v and v >= 36: self.assertEqual(s.conn.execute("SELECT count(*) FROM enterprise_transcript_revisions WHERE transcript_id='manual'").fetchone()[0],1)
                self.assertEqual(write(s),1); self.assertEqual(write(s),1)
                with self.assertRaisesRegex(ValueError,'intent conflict'): write(s,digest='4'*64)
                with self.assertRaisesRegex(ValueError,'intent conflict'): write(s,expected=1)
                s.close(); s=self.open(); self.assertEqual(write(s),1); self.assertEqual(self.counts(s),(1,1)); s.close()
    def test_fk_immutability_replay_identity_and_expected_revision(self):
        s=self.open(); self.addCleanup(s.close); c=s.conn; write(s)
        for sql in ("UPDATE enterprise_asr_transcript_receipts SET evidence_json='x'", "DELETE FROM enterprise_asr_transcript_receipts", "DELETE FROM enterprise_transcript_revisions WHERE transcript_id='t'", "INSERT OR REPLACE INTO enterprise_asr_transcript_receipts SELECT * FROM enterprise_asr_transcript_receipts", "INSERT OR REPLACE INTO enterprise_transcript_revisions VALUES ('d','t',1,'[]')"):
            with self.subTest(sql=sql), self.assertRaises(sqlite3.IntegrityError): c.execute(sql)
        with self.assertRaises(sqlite3.IntegrityError):
            c.execute("INSERT INTO enterprise_asr_transcript_receipts SELECT 'store1','other',task_ref,'other',domain_id,'missing',expected_revision,revision,intent_sha256,original_material_json,original_sha256,completion_sha256,evidence_json,speaker_status FROM enterprise_asr_transcript_receipts")
        with self.assertRaises(sqlite3.IntegrityError):
            c.execute("INSERT INTO enterprise_asr_transcript_receipts SELECT store_id,'a',task_ref,'DIFFERENT',domain_id,'other',0,1,intent_sha256,original_material_json,original_sha256,completion_sha256,evidence_json,speaker_status FROM enterprise_asr_transcript_receipts")
        with self.assertRaisesRegex(ValueError,'revision conflict'): write(s,attempt='new',expected=0)
        self.assertEqual(write(s,store='store2',attempt='a',transcript='other'),1)
        self.assertEqual(self.counts(s),(1,2))
    def test_migration_collision_leaves_v38_and_retry_works(self):
        baseline(self.db, 38)
        with sqlite3.connect(self.db) as c:
            c.execute('CREATE TABLE enterprise_asr_transcript_receipts (collision TEXT)')
        with self.assertRaises(sqlite3.OperationalError): self.open()
        with sqlite3.connect(self.db) as c:
            self.assertEqual(c.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0], '38')
            self.assertEqual(c.execute("SELECT segments_json FROM enterprise_transcript_revisions WHERE transcript_id='manual'").fetchone()[0], '[]')
            c.execute('DROP TABLE enterprise_asr_transcript_receipts')
        s=self.open(); self.assertEqual(write(s),1); s.close()

    def test_between_writes_rolls_back(self):
        s=self.open(); self.addCleanup(s.close)
        with self.assertRaisesRegex(RuntimeError,'injected'): write(s,fail='between')
        self.assertEqual(self.counts(s),(0,0)); self.assertEqual(write(s),1)
    def test_process_crashes_between_both_and_after_commit(self):
        s=self.open(); s.close()
        for phase,code,expected in [('crash_between',41,(0,0)),('crash_both',42,(0,0)),('crash_committed',43,(1,1))]:
            with self.subTest(phase=phase):
                p=subprocess.run([sys.executable,'-B',str(Path(__file__).resolve()),'child',str(self.db),str(self.blobs),phase],stdin=subprocess.DEVNULL,check=False)
                self.assertEqual(p.returncode,code)
                s=self.open(); self.assertEqual(self.counts(s),expected); s.close()
        s=self.open(); self.assertEqual(write(s),1); self.assertEqual(self.counts(s),(1,1)); s.close()

if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='child':
        s=Store(sys.argv[2],sys.argv[3]); write(s,fail=sys.argv[4])
    else: unittest.main(verbosity=2)
