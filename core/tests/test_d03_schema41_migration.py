"""Schema-only real Store tests. All records and references are synthetic."""
import hashlib, json, os, signal, sqlite3, subprocess, sys, tempfile, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT/'core'),str(ROOT)]
from assisthub_core import contracts, store as sm
from assisthub_core.store import Store, MIGRATIONS, _split_sql_statements
assert Path(sm.__file__).resolve() == ROOT/'core/assisthub_core/store.py', sm.__file__
mode = sys.argv[1] if len(sys.argv)>1 and sys.argv[1]=='crash' else 'test'

def seed(c):
 c.execute("INSERT INTO finance_documents VALUES ('legacy','r0')")
 c.execute("INSERT INTO finance_revisions VALUES ('legacy','r0','[]')")
 c.execute("INSERT INTO enterprise_transcript_revisions VALUES ('d','manual',1,'[]')")
 c.execute("INSERT INTO derived_materials VALUES ('task','attempt','legacy')")
 c.execute("INSERT INTO ui26_notifications VALUES ('n','p','profile','dedupe','intent','ref','channel','target','outbox','key','source','title','time','reserved')")

def fullref():
 scoped=json.dumps(['principal','profile','old-session','upload','a'*64],ensure_ascii=False,sort_keys=True,separators=(',',':'))
 payload={'source_ref':{'surface':'ui26-attachments','session_id':'old-session','request_key':'upload'},'revision':'upload','sha256':'a'*64,'mime':'application/pdf','original_name':'tiny.pdf','blob_ref':'blob:ui26-attachments/'+hashlib.sha256(scoped.encode('utf-8')).hexdigest(),'fetched_at':'2026-01-01T00:00:00Z','locators':[],'kind':'original'}
 from adapters.capability_contracts import MaterialRef
 return MaterialRef.from_dict(payload).to_dict()

def insert_finance(c):
 from assisthub_core.enterprise_finance.jobs import validate_sourced_result
 from assisthub_core.enterprise_finance.answers import evidence_digest
 cell={'document_id':'doc','revision':'r1','page':1,'table':1,'row':1,'column':1,'text':'42','verification_status':'unverified'}
 facts=[dict(id='fact',payload=dict(value='42',currency='USD',unit='ones',period='2026'),sources=[cell])]
 result=dict(type='sourced-evidence/1',job_key='job',document_id='doc',revision='r1',attempt=1,facts=facts)
 evidence=validate_sourced_result(result,'job',1,'doc','r1',[cell])
 c.execute("INSERT INTO finance_documents VALUES ('doc','r1')")
 c.execute("INSERT INTO finance_revisions VALUES ('doc','r1',?)",(json.dumps([cell]),))
 c.execute("INSERT INTO finance_jobs VALUES ('job','doc','r1',1,'complete',?)",(json.dumps(result),))
 c.execute("INSERT INTO finance_attempts VALUES ('job',1,'complete')")
 intent=json.dumps({'upload_key':'upload','material':fullref(),'pages':[1]},sort_keys=True,separators=(',',':'))
 c.execute("INSERT INTO finance_initial_import_receipts VALUES ('customer','principal','profile','request',?,'doc','r1','job',1,?)",(intent,evidence_digest(evidence)))
 return intent

def verify_evidence(c):
 from assisthub_core.enterprise_finance.jobs import validate_sourced_result
 from assisthub_core.enterprise_finance.answers import evidence_digest
 cells=json.loads(c.execute("SELECT cells_json FROM finance_revisions WHERE document_id='doc' AND revision='r1'").fetchone()[0])
 result=json.loads(c.execute("SELECT result_json FROM finance_jobs WHERE job_key='job'").fetchone()[0])
 evidence=validate_sourced_result(result,'job',1,'doc','r1',cells)
 assert evidence_digest(evidence)==c.execute("SELECT evidence_digest FROM finance_initial_import_receipts").fetchone()[0]
 assert cells[0]['page']==1 and cells[0]['text']=='42'

def old_database(db, blob):
 # Published v38 fixture, applying the same registered SQL with no monkeypatch.
 c=sqlite3.connect(db,isolation_level=None)
 c.execute('PRAGMA foreign_keys=ON');c.execute('BEGIN IMMEDIATE')
 for version,path in MIGRATIONS:
  if version<=38:
   for stmt in _split_sql_statements(path.read_text()): c.execute(stmt)
 c.execute("INSERT INTO schema_meta VALUES ('schema_version','38')")
 c.execute("INSERT INTO schema_meta VALUES ('sqlite_version',?)",(sqlite3.sqlite_version,))
 seed(c);c.execute('COMMIT');c.close()

def lift_fixture(db, version):
 # Synthetic published 39/40 state, using exact proposed SQL; no registry edits.
 c=sqlite3.connect(db,isolation_level=None);c.execute('PRAGMA foreign_keys=ON');c.execute('BEGIN IMMEDIATE')
 for v in range(39,version+1):
  for stmt in _split_sql_statements((ROOT/f'core/assisthub_core/schema_v{v}.sql').read_text()): c.execute(stmt)
 c.execute("UPDATE schema_meta SET value=? WHERE key='schema_version'",(str(version),));c.execute('COMMIT');c.close()

class Composition(unittest.TestCase):
 def setUp(self):
  self.t=tempfile.TemporaryDirectory();self.addCleanup(self.t.cleanup);self.db=Path(self.t.name)/'db';self.blobs=Path(self.t.name)/'blobs'
 def open(self):return Store(self.db,self.blobs)
 def test_00_published_38_sql_baseline(self):
  self.assertEqual(contracts.SCHEMA_VERSION,41);old_database(self.db,self.blobs)
  with sqlite3.connect(self.db) as c:
   self.assertEqual(c.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],'38')
   self.assertIsNone(c.execute("SELECT name FROM sqlite_master WHERE name='finance_initial_import_receipts'").fetchone())
 def test_fresh_and_38_39_40_upgrades_reopen_no_backfill(self):
  for ver in (None,38,39,40):
   with self.subTest(version=ver), tempfile.TemporaryDirectory() as t:
    self.db=Path(t)/'db';self.blobs=Path(t)/'blobs'
    if ver:
     old_database(self.db,self.blobs)
     if ver>38:lift_fixture(self.db,ver)
    s=self.open();c=s.conn
    self.assertEqual(c.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],'41')
    if ver:
     self.assertEqual(c.execute("SELECT current_revision FROM finance_documents WHERE document_id='legacy'").fetchone()[0],'r0')
     self.assertEqual(c.execute("SELECT relation FROM derived_materials WHERE task='task'").fetchone()[0],'legacy')
     self.assertEqual(c.execute("SELECT outbox_id FROM ui26_notifications WHERE notification_id='n'").fetchone()[0],'outbox')
     self.assertEqual(c.execute("SELECT count(*) FROM enterprise_transcript_revisions WHERE transcript_id='manual'").fetchone()[0],1)
    for table in ('enterprise_asr_transcript_receipts','schedule_native_admissions','finance_initial_import_receipts'):
     self.assertEqual(c.execute('SELECT count(*) FROM '+table).fetchone()[0],0)
    c.execute('BEGIN IMMEDIATE'); intent=insert_finance(c);c.execute('COMMIT');s.close()
    s=self.open();r=s.conn.execute('SELECT intent_json FROM finance_initial_import_receipts').fetchone()[0]
    self.assertEqual(json.loads(r)['material'],fullref());self.assertEqual(r,intent);verify_evidence(s.conn);s.close()
 def test_constraints_and_full_material_are_immutable(self):
  s=self.open();self.addCleanup(s.close);c=s.conn;self.assertEqual(c.execute('PRAGMA foreign_keys').fetchone()[0],1);c.execute('BEGIN IMMEDIATE');insert_finance(c);c.execute('COMMIT')
  for sql in ("UPDATE finance_initial_import_receipts SET intent_json='{}'", "DELETE FROM finance_initial_import_receipts", "INSERT OR REPLACE INTO finance_initial_import_receipts SELECT * FROM finance_initial_import_receipts", "DELETE FROM finance_documents WHERE document_id='doc'", "DELETE FROM finance_revisions WHERE document_id='doc'", "DELETE FROM finance_jobs WHERE job_key='job'", "DELETE FROM finance_attempts WHERE job_key='job'"):
   with self.subTest(sql=sql),self.assertRaises(sqlite3.IntegrityError):c.execute(sql)
  with self.assertRaises(sqlite3.IntegrityError):c.execute("INSERT INTO finance_initial_import_receipts VALUES ('x','p','f','k','{}','missing','r','missing',1,?)",('b'*64,))
  c.execute("INSERT INTO enterprise_transcript_revisions VALUES ('d','tr',1,'[]')")
  c.execute("INSERT INTO enterprise_asr_transcript_receipts VALUES ('store','attempt','task','attempt','d','tr',0,1,?,'{}',?,?,'[]','unknown')",('1'*64,'2'*64,'3'*64))
  for stmt in ('DELETE FROM enterprise_asr_transcript_receipts', "UPDATE enterprise_asr_transcript_receipts SET evidence_json='bad'", 'INSERT OR REPLACE INTO enterprise_asr_transcript_receipts SELECT * FROM enterprise_asr_transcript_receipts', "DELETE FROM enterprise_transcript_revisions WHERE transcript_id='tr'"):
   with self.subTest(stmt=stmt),self.assertRaises(sqlite3.IntegrityError):c.execute(stmt)
  with self.assertRaises(sqlite3.IntegrityError):
   c.execute("INSERT INTO enterprise_asr_transcript_receipts VALUES ('store','bad','task','bad','d','missing',0,1,?,'{}',?,?,'[]','unknown')",('1'*64,'2'*64,'3'*64))
  c.execute("INSERT INTO jobs(kind,input_version,payload_json,state,attempts,max_attempts,run_after,updated_at) VALUES ('schedule_reminder','x','{}','queued',0,5,'t','t')")
  jid=c.execute('SELECT last_insert_rowid()').fetchone()[0]
  c.execute("INSERT INTO schedule_native_admissions VALUES (?,?,?,?,?,?,?,?,?,?,?,?, 'new',NULL)",(jid,'key','event',1,'selector','customer','principal','session',1,'channel','cid','task'))
  for stmt in ('DELETE FROM schedule_native_admissions', "UPDATE schedule_native_admissions SET session='other'", 'INSERT OR REPLACE INTO schedule_native_admissions SELECT * FROM schedule_native_admissions'):
   with self.subTest(stmt=stmt),self.assertRaises(sqlite3.IntegrityError):c.execute(stmt)
  with self.assertRaises(sqlite3.IntegrityError):c.execute('DELETE FROM jobs WHERE id=?',(jid,))
 def test_late_collision_rolls_back_pending_migrations_and_version(self):
  for v,collision,absent in ((38,'finance_initial_import_receipts','enterprise_asr_transcript_receipts'),(39,'finance_initial_import_receipts','schedule_native_admissions'),(40,'finance_initial_import_receipts',None)):
   with self.subTest(version=v),tempfile.TemporaryDirectory() as t:
    self.db=Path(t)/'db';self.blobs=Path(t)/'blobs';old_database(self.db,self.blobs)
    if v>38:lift_fixture(self.db,v)
    with sqlite3.connect(self.db) as c:c.execute('CREATE TABLE finance_initial_import_receipts (collision TEXT)')
    with self.assertRaises(sqlite3.OperationalError):self.open()
    with sqlite3.connect(self.db) as c:
     self.assertEqual(c.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],str(v))
     self.assertEqual(c.execute("SELECT current_revision FROM finance_documents WHERE document_id='legacy'").fetchone()[0],'r0')
     if absent:self.assertIsNone(c.execute('SELECT name FROM sqlite_master WHERE name=?',(absent,)).fetchone())
     c.execute('DROP TABLE finance_initial_import_receipts')
    s=self.open();self.assertEqual(s.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0],'41');s.close()
 def test_kill_before_and_after_commit(self):
  for phase in ('pre','post'):
   with self.subTest(phase=phase), tempfile.TemporaryDirectory() as t:
    db=Path(t)/'db';blob=Path(t)/'blobs'
    child=subprocess.Popen([sys.executable,'-I','-B',__file__,'crash',str(db),str(blob),phase],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=os.environ.copy())
    try:
     marker=child.stdout.readline();self.assertEqual(marker.strip(),'ready')
     os.kill(child.pid,signal.SIGKILL);out,err=child.communicate(timeout=10);self.assertEqual(child.returncode,-signal.SIGKILL,err)
     s=Store(db,blob)
     try:
      counts=[s.conn.execute('SELECT count(*) FROM '+n).fetchone()[0] for n in ('finance_documents','finance_revisions','finance_jobs','finance_attempts','finance_initial_import_receipts')]
      self.assertEqual(counts,[0]*5 if phase=='pre' else [1]*5)
      if phase=='post':
       self.assertEqual(json.loads(s.conn.execute('SELECT intent_json FROM finance_initial_import_receipts').fetchone()[0])['material'],fullref());verify_evidence(s.conn)
     finally:s.close()
    finally:
     if child.poll() is None:child.kill();child.communicate()

if __name__=='__main__':
 if mode=='crash':
  s=Store(sys.argv[2],sys.argv[3]);s.conn.execute('BEGIN IMMEDIATE');insert_finance(s.conn)
  if sys.argv[4]=='post':s.conn.execute('COMMIT')
  print('ready',flush=True);signal.pause()
 else:unittest.main(verbosity=2)
