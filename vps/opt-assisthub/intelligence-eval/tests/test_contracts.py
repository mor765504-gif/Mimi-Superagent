import io,json,socket,unittest,urllib.error
from copy import deepcopy
from contracts import PRIMARY,FALLBACK,VALIDATOR,digest,validate_item
from provider import Provider,ProviderFailure

F={'fact_id':'assignment:a','id':'a','source_id':'s','kind':'assignment','title':'Report',
 'text':'Report\nSubmit draft 2026-10-01T12:00:00+00:00','due_at':'2026-10-02T13:55:00+00:00','submission_status':'Submitted for grading'}
P={'scope_key':'assignment:a','facts':[F]}
I={'kind':'task','title':'Report','task_type':'assignment','owner_kind':'unknown','owner':None,
 'state':'open','inferred_due_at':None,'starts_at':None,'ends_at':None,'urgency':'normal','importance':'normal',
 'reply_needed':False,'waiting_on':'none','significance':'normal','topic':'report','relationship':'none',
 'duplicate_of_key':None,'related_fact_ids':[],'confidence':0.95,'evidence':[{'fact_id':'assignment:a','quote':'Report'}]}

class Contracts(unittest.TestCase):
 def test_schema_rejects_authority_fields(self):
  for key in ('due_at','submission_status','source_id','content_hash','model'):
   i=deepcopy(I);i[key]='forged'
   with self.assertRaises(Exception): VALIDATOR.validate({'items':[i]})
 def test_accepts_grounded_assignment(self):
  self.assertEqual(validate_item(I,P)['status'],'accepted')
 def test_fabricated_quote_rejected(self):
  i=deepcopy(I);i['evidence'][0]['quote']='imaginary'
  self.assertEqual(validate_item(i,P)['status'],'rejected')
 def test_fabricated_id_rejected(self):
  i=deepcopy(I);i['evidence'][0]['fact_id']='assignment:fake'
  self.assertEqual(validate_item(i,P)['status'],'rejected')
 def test_ambiguous_title_held(self):
  p=deepcopy(P);p['facts'][0]['title']='Add submission'
  self.assertEqual(validate_item(I,p)['status'],'review')
 def test_unknown_identity_held(self):
  i=deepcopy(I);i['owner_kind']='user'
  self.assertIn('user_identity_unverified',validate_item(i,P)['reasons'])
 def test_guessed_mention_owner_held(self):
  i=deepcopy(I);i.update(owner_kind='other',owner='Name guessed from nearby acknowledgement')
  self.assertIn('named_owner_requires_review',validate_item(i,P)['reasons'])
 def test_naive_date_rejected(self):
  i=deepcopy(I);i['inferred_due_at']='2026-10-01T12:00:00'
  self.assertEqual(validate_item(i,P)['status'],'rejected')
 def test_date_inference_held(self):
  i=deepcopy(I);i['inferred_due_at']='2026-10-01T12:00:00+00:00'
  self.assertEqual(validate_item(i,P)['status'],'review')
 def test_explicit_timestamp_can_pass(self):
  i=deepcopy(I);i['inferred_due_at']='2026-10-01T12:00:00+00:00';i['evidence'][0]['quote']=F['text']
  self.assertEqual(validate_item(i,P)['status'],'accepted')
 def test_event_interval(self):
  i=deepcopy(I);i.update(kind='event',task_type='none',starts_at='2026-10-02T12:00:00+00:00',ends_at='2026-10-01T12:00:00+00:00')
  self.assertEqual(validate_item(i,P)['status'],'rejected')
 def test_semantic_link_requires_both_evidence(self):
  i=deepcopy(I);i.update(kind='relationship',relationship='duplicate',related_fact_ids=['message:missing'])
  self.assertEqual(validate_item(i,P)['status'],'rejected')
 def test_semantic_duplicate_held(self):
  p=deepcopy(P);p['canonical_tasks']=[{'canonical_key':'task:known','title':'Prepare report'}]
  i=deepcopy(I);i['duplicate_of_key']='task:known'
  self.assertIn('semantic_merge_requires_review',validate_item(i,p)['reasons'])
 def test_unknown_duplicate_rejected(self):
  i=deepcopy(I);i['duplicate_of_key']='task:invented'
  self.assertEqual(validate_item(i,P)['status'],'rejected')
 def test_explicit_event_admitted(self):
  i=deepcopy(I);i.update(kind='event',task_type='none',starts_at='2026-10-01T12:00:00+00:00')
  i['evidence'][0]['quote']=F['text']
  self.assertEqual(validate_item(i,P)['status'],'accepted')
 def test_large_chat_covers_every_fact(self):
  from worker import build_scopes
  facts=[{'kind':'message','chat_id':'c','id':str(x),'fact_id':'message:'+str(x),
    'timestamp':'2026-09-04T12:'+str(x).zfill(2),'chat_name':'Study group','text':'message '+str(x)} for x in range(81)]
  scopes=build_scopes(facts)
  self.assertEqual({f['fact_id'] for p in scopes.values() for f in p['facts']},{f['fact_id'] for f in facts})
 def test_source_revision_preserves_authority_changes(self):
  from worker import source_revision
  p=deepcopy(P);base=source_revision(p)
  p['as_of_date_utc']='2099-01-01';p['canonical_tasks']=[{'title':'generated'}]
  self.assertEqual(source_revision(p),base)
  for field,value in [('submission_status','unsubmitted'),('due_at','2099-01-01T00:00:00Z'),('content_hash','updated')]:
   changed=deepcopy(p);changed['facts'][0][field]=value
   self.assertNotEqual(source_revision(changed),base)
 def test_hash_stable(self):
  self.assertEqual(digest({'a':1,'b':2}),digest({'b':2,'a':1}))

class Transport(unittest.TestCase):
 def setup_provider(self,outcomes):
  self.calls=[]
  def opener(req,timeout):
   body=json.loads(req.data); self.calls.append(body)
   value=outcomes.pop(0)
   if isinstance(value,Exception): raise value
   return io.BytesIO(json.dumps(value).encode())
  return Provider('https://provider.example','test-key',opener=opener)
 def response(self,model=PRIMARY):
  return {'status':'completed','model':model,'output_text':'{"items":[]}','id':'r'}
 def test_exact_request(self):
  p=self.setup_provider([self.response()]);p.extract(P)
  self.assertEqual(self.calls[0]['model'],PRIMARY);self.assertIs(self.calls[0]['store'],False)
  self.assertTrue(self.calls[0]['text']['format']['strict']);self.assertNotIn('tools',self.calls[0])
 def test_fallback_only_eligible(self):
  for code in (429,500,502,503,599):
   p=self.setup_provider([urllib.error.HTTPError('x',code,'error',{},None),self.response(FALLBACK)])
   _,meta=p.extract(P);self.assertEqual(meta['model'],FALLBACK)
   self.assertEqual([x['model'] for x in self.calls],[PRIMARY,FALLBACK])
   self.assertTrue(all(x['store'] is False for x in self.calls))
 def test_no_fallback_noneligible_http(self):
  for code in (301,400,401,403,404,408,422,600):
   p=self.setup_provider([urllib.error.HTTPError('x',code,'error',{},None)])
   with self.assertRaises(ProviderFailure):p.extract(P)
   self.assertEqual(len(self.calls),1)
 def test_timeout_fallback(self):
  for err in (TimeoutError(),urllib.error.URLError(socket.timeout())):
   p=self.setup_provider([err,self.response(FALLBACK)]);p.extract(P)
   self.assertEqual(len(self.calls),2)
 def test_no_fallback_dns_tls_or_connection_failure(self):
  p=self.setup_provider([urllib.error.URLError('DNS failed')])
  with self.assertRaises(ProviderFailure):p.extract(P)
  self.assertEqual(len(self.calls),1)
 def test_no_fallback_bad_schema_or_incomplete(self):
  for result in ({'status':'incomplete'}, {'status':'completed','output_text':'{"wrong":true}'},
                 {'status':'completed','output_text':'garbage'},
                 {'status':'completed','output':[{'content':[{'type':'refusal'}]}]}):
   p=self.setup_provider([result])
   with self.assertRaises(ProviderFailure):p.extract(P)
   self.assertEqual(len(self.calls),1)
 def test_reject_wrong_provider_model(self):
  p=self.setup_provider([self.response('some-other-model')])
  with self.assertRaises(ProviderFailure):p.extract(P)
 def test_nonfinite_json_rejected(self):
  p=self.setup_provider([{'status':'completed','output_text':'{"items":[],"extra":NaN}'}])
  with self.assertRaises(ProviderFailure):p.extract(P)
 def test_bounded_fallback(self):
  p=self.setup_provider([TimeoutError(),TimeoutError()])
  with self.assertRaises(ProviderFailure):p.extract(P)
  self.assertEqual(len(self.calls),2)

if __name__=='__main__':unittest.main()
