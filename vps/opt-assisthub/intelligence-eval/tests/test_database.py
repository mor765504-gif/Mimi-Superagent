"""Integration tests against an explicitly configured isolated database; all fixtures roll back."""
import os,unittest,uuid
from copy import deepcopy
from datetime import datetime,timezone,timedelta
import psycopg
from psycopg.types.json import Jsonb
from contracts import PROMPT_VERSION,digest
from worker import connect,read_facts,read_scopes,enqueue,claim,persist,fail,promote_validated,reserve_budget
from provider import ProviderFailure
from compute_policy import BudgetExceeded
from test_contracts import I

@unittest.skipUnless(os.environ.get('INTELLIGENCE_TEST_DATABASE')=='isolated','isolated test database required')
class Database(unittest.TestCase):
 def setUp(self):
  self.c=connect();self.c.execute("SET LOCAL statement_timeout='10s'")
 def tearDown(self):
  self.c.rollback();self.c.close()
 def fixture(self):
  scopes=read_scopes(self.c)
  p=next(p for p in scopes.values() if p['scope_key'].startswith('assignment:') and
    p['facts'][0].get('submission_status')=='Submitted for grading')
  # Find focus independent of lexical fact ordering.
  f=next(f for f in p['facts'] if f['fact_id']==p['scope_key'])
  job=self.c.execute('''INSERT INTO ai_processing_jobs(scope_key,input_hash,prompt_version,input_payload,
   status,attempts,lease_token,lease_until) VALUES(%s,%s,%s,%s,'running',1,gen_random_uuid(),now()+interval '240 seconds')
   RETURNING *''',(p['scope_key'],digest(p),PROMPT_VERSION+'-fixture-'+uuid.uuid4().hex,Jsonb(p))).fetchone()
  i=deepcopy(I);i['title']=f['title'];i['evidence']=[{'fact_id':f['fact_id'],'quote':f['title']}]
  result={'items':[i]}
  meta={'model':'gpt-5.6-terra','provider_model':'gpt-5.6-terra','response_id':'TEST_FIXTURE_NOT_LLM',
   'attempts':[{'outcome':'injected_test_fixture'}],'usage':{}}
  return job,result,meta,f
 def test_raw_write_denied(self):
  for table in ('assignments','wa_messages','sources','announcements','courses'):
   with self.assertRaises(psycopg.errors.InsufficientPrivilege):
    with self.c.transaction(): self.c.execute('UPDATE '+table+' SET id=id WHERE false')
 def test_schema_creation_denied(self):
  with self.assertRaises(psycopg.errors.InsufficientPrivilege):
   with self.c.transaction(): self.c.execute('CREATE TABLE should_never_exist(id int)')
 def test_extraction_update_delete_denied(self):
  for command in ('UPDATE ai_extractions SET confidence=0 WHERE false','DELETE FROM ai_extractions WHERE false'):
   with self.assertRaises(psycopg.errors.InsufficientPrivilege):
    with self.c.transaction(): self.c.execute(command)
 def test_scope_excludes_test_and_keeps_real(self):
  f=read_facts(self.c)
  self.assertEqual(len([x for x in f if x['kind']=='assignment']),23)
  self.assertEqual(len([x for x in f if x['kind']=='message']),12)
  self.assertNotIn('integration-test',str(f))
 def test_enqueue_idempotent(self):
  enqueue(self.c);self.assertEqual(enqueue(self.c),0)
 def test_no_clock_only_reextraction(self):
  from unittest.mock import patch
  from worker import read_scopes
  enqueue(self.c)
  scopes=read_scopes(self.c)
  for payload in scopes.values(): payload['as_of_date_utc']='2099-01-01'
  with patch('worker.read_scopes',return_value=scopes):
   self.assertEqual(enqueue(self.c),0)
 def test_no_self_generated_reextraction(self):
  from unittest.mock import patch
  from worker import read_scopes
  enqueue(self.c)
  scopes=read_scopes(self.c)
  for payload in scopes.values():
   payload['canonical_tasks']=[{'canonical_key':'test','title':'Already extracted work'}]
  with patch('worker.read_scopes',return_value=scopes):
   self.assertEqual(enqueue(self.c),0)
 def test_fact_change_still_enqueues(self):
  from unittest.mock import patch
  from worker import read_scopes
  enqueue(self.c)
  scopes=read_scopes(self.c)
  focus=next(iter(scopes.values()))
  focus['facts']=deepcopy(focus['facts'])
  focus['facts'][0]['text']+=' new source content'
  with patch('worker.read_scopes',return_value=scopes):
   self.assertEqual(enqueue(self.c),1)
 def test_claim_skip_locked(self):
  eligible=self.c.execute("SELECT count(*) n FROM ai_processing_jobs WHERE status='pending' AND attempts<4 AND available_at<=now()").fetchone()['n']
  if eligible<2: self.skipTest('requires two queued jobs; run after enqueue, before drain')
  a=claim(self.c)
  with connect() as other:
   b=claim(other)
   self.assertIsNotNone(a);self.assertIsNotNone(b);self.assertNotEqual(a['id'],b['id'])
   other.rollback()
 def test_success_atomic_authority_provenance(self):
  job,result,meta,f=self.fixture()
  result['items'][0]['state']='open' # model disagrees with submitted fact
  before=read_facts(self.c)
  prior=self.c.execute('SELECT count(*) n FROM task_intelligence WHERE canonical_key=%s',(job['scope_key'],)).fetchone()['n']
  self.assertEqual(persist(self.c,job,result,meta,True),'succeeded')
  row=self.c.execute('SELECT * FROM intelligence_task_brief WHERE assignment_id=%s',(f['id'],)).fetchone()
  self.assertEqual(row['status'],'completed')
  self.assertEqual(str(row['due_at']),f['due_at'])
  self.assertEqual(row['submission_status'],'Submitted for grading')
  self.assertEqual(row['input_hash'],job['input_hash'])
  self.assertTrue(row['evidence_source_ids']);self.assertTrue(row['evidence_fact_ids'])
  self.assertEqual(read_facts(self.c),before)
  self.assertEqual(persist(self.c,job,result,meta,True),'lease_lost')
 def test_lease_fencing(self):
  job,result,meta,f=self.fixture()
  self.c.execute("UPDATE ai_processing_jobs SET lease_token=gen_random_uuid() WHERE id=%s",(job['id'],))
  self.assertEqual(persist(self.c,job,result,meta,True),'lease_lost')
 def test_expired_lease_no_commit(self):
  job,result,meta,f=self.fixture()
  self.c.execute("UPDATE ai_processing_jobs SET lease_until=now()-interval '1 second' WHERE id=%s",(job['id'],))
  self.assertEqual(persist(self.c,job,result,meta,True),'lease_lost')
 def test_source_changed_obsolete(self):
  job,result,meta,f=self.fixture();job['input_hash']='0'*64
  self.assertEqual(persist(self.c,job,result,meta,True),'obsolete')
  self.assertIsNone(self.c.execute('SELECT id FROM ai_extractions WHERE job_id=%s',(job['id'],)).fetchone())
 def test_retry_backoff_and_terminal(self):
  job,result,meta,f=self.fixture();fail(self.c,job,ProviderFailure('timeout',True))
  row=self.c.execute('SELECT * FROM ai_processing_jobs WHERE id=%s',(job['id'],)).fetchone()
  self.assertEqual(row['status'],'pending');self.assertGreater(row['available_at'],datetime.now(timezone.utc))

 def test_failed_reservation_counts_toward_budget(self):
  from unittest.mock import patch
  job,result,meta,f=self.fixture()
  self.c.execute('''INSERT INTO ai_budget_reservations
   (request_key,job_id,route,model,estimated_input_tokens,estimated_output_tokens,
    estimated_usd,status,actual_usd,settled_at)
   VALUES(%s,%s,'canonical_extraction','gpt-5.6-terra',1,1,3.00,'failed',3.00,now())''',
   ('failed-budget-'+uuid.uuid4().hex,job['id']))
  with patch.dict(os.environ,{'ASSISTHUB_COMPUTE_BUDGET_ENFORCED':'true'}):
   with self.assertRaises(BudgetExceeded):
    reserve_budget(self.c,job,job['input_payload'])
 def test_final_lease_exhaustion(self):
  job,result,meta,f=self.fixture()
  self.c.execute("UPDATE ai_processing_jobs SET attempts=4,lease_until=now()-interval '1 second' WHERE id=%s",(job['id'],))
  claim(self.c)
  self.assertEqual(self.c.execute('SELECT status FROM ai_processing_jobs WHERE id=%s',(job['id'],)).fetchone()['status'],'failed')
 def test_review_not_promoted(self):
  job,result,meta,f=self.fixture();result['items'][0]['owner_kind']='user'
  prior=self.c.execute('SELECT count(*) n FROM task_intelligence WHERE canonical_key=%s',(job['scope_key'],)).fetchone()['n']
  persist(self.c,job,result,meta,True)
  self.assertEqual(self.c.execute('SELECT count(*) n FROM task_intelligence WHERE canonical_key=%s',(job['scope_key'],)).fetchone()['n'],prior)
 def test_staged_promotion_and_replay(self):
  from unittest.mock import patch
  job,result,meta,f=self.fixture()
  prior=self.c.execute('SELECT count(*) n FROM task_intelligence WHERE canonical_key=%s',(job['scope_key'],)).fetchone()['n']
  persist(self.c,job,result,meta,False)
  with patch('worker.PROMPT_VERSION',job['prompt_version']):
   self.assertEqual(promote_validated(self.c),1)
   self.assertEqual(promote_validated(self.c),1)
  self.assertEqual(self.c.execute('SELECT count(*) n FROM task_intelligence WHERE canonical_key=%s',(job['scope_key'],)).fetchone()['n'],max(prior,1))
 def test_duplicate_key_does_not_create_two_tasks(self):
  job,result,meta,f=self.fixture();result['items'].append(deepcopy(result['items'][0]))
  prior=self.c.execute('SELECT count(*) n FROM task_intelligence WHERE canonical_key=%s',(job['scope_key'],)).fetchone()['n']
  persist(self.c,job,result,meta,True)
  self.assertEqual(self.c.execute('SELECT count(*) n FROM task_intelligence WHERE canonical_key=%s',(job['scope_key'],)).fetchone()['n'],prior+1 if prior==0 else prior)

if __name__=='__main__':unittest.main()
