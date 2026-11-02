"""Owner-only isolated test of live source changes; ALWAYS rolls back."""
import os,sys,json
from copy import deepcopy
sys.path.insert(0,os.path.dirname(__file__))
import psycopg
from psycopg.rows import dict_row
from test_database import Database
from worker import persist
if os.environ.get('INTELLIGENCE_TEST_DATABASE')!='isolated':raise SystemExit('isolated branch required')
c=psycopg.connect(os.environ['DATABASE_URL'],row_factory=dict_row)
try:
 test=Database();test.c=c
 job,result,meta,f=test.fixture()
 assert persist(c,job,result,meta,True)=='succeeded'
 c.execute("UPDATE assignments SET submission_status='No submissions have been made yet',due_at='2026-11-01T12:00:00Z',title='Renamed by official source' WHERE id=%s",(f['id'],))
 row=c.execute('SELECT * FROM intelligence_task_brief WHERE assignment_id=%s',(f['id'],)).fetchone()
 assert row['status']=='active' and row['title']=='Renamed by official source'
 assert row['due_at'].isoformat()=='2026-11-01T12:00:00+00:00'
 c.execute('UPDATE assignments SET submission_status=NULL WHERE id=%s',(f['id'],))
 assert c.execute('SELECT status FROM intelligence_task_brief WHERE assignment_id=%s',(f['id'],)).fetchone()['status']=='candidate'
 print(json.dumps({'authority_transition':'PASS','submitted_to_unsubmitted':'active','unknown_status':'candidate','official_title_and_due_live':True,'fixtures':'rolled_back'}))
finally:
 c.rollback();c.close()
