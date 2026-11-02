import os,psycopg,json
from psycopg.rows import dict_row
with psycopg.connect(os.environ['DATABASE_URL'],row_factory=dict_row) as c:
 for q in ["select prompt_version,status,count(*) from ai_processing_jobs group by 1,2 order by 1,2", "select j.scope_key,j.prompt_version,j.status,e.processed_at,e.id from ai_processing_jobs j left join ai_extractions e on e.job_id=j.id order by j.scope_key,e.processed_at", "select validation_status,count(*) from task_candidates group by 1"]:
  print(json.dumps(c.execute(q).fetchall(),default=str))
