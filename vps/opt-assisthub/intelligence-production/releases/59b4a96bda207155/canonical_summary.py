import os,psycopg,json
from psycopg.rows import dict_row
with psycopg.connect(os.environ['DATABASE_URL'],row_factory=dict_row) as c:
 for q in ["select count(*) count from tasks", "select count(*) count from task_intelligence", "select ti.canonical_key,t.title,t.status,ti.evidence_fact_ids,ti.evidence_source_ids from task_intelligence ti join tasks t on t.id=ti.task_id order by ti.canonical_key", "select count(*) count from intelligence_events"]:
  print(json.dumps(c.execute(q).fetchall(),default=str))
