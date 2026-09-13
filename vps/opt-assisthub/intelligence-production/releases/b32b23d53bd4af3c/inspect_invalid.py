import os,psycopg,json
from psycopg.rows import dict_row
with psycopg.connect(os.environ['DATABASE_URL'],row_factory=dict_row) as c:
 rows=c.execute('''select j.scope_key,e.result,j.input_payload from ai_extractions e join ai_processing_jobs j on j.id=e.job_id''').fetchall()
 for r in rows:
  for i in r['result']['items']:
   if r['scope_key'].startswith('assignment:') and i['title'].startswith(('Assessment 3 : Critical','Assessment 2: Peer','Assessment 3 : Group')):
    print(r['scope_key']); print('ITEM EVID',[(x['fact_id'],repr(x['quote'])) for x in i['evidence']]);
    facts={f['fact_id']:f for f in r['input_payload']['facts']};
    for x in i['evidence']: print('FACT',x['fact_id'],repr(facts[x['fact_id']]['text']),x['quote'] in facts[x['fact_id']]['text'])
