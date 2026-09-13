import os,psycopg,json
from psycopg.rows import dict_row
with psycopg.connect(os.environ['DATABASE_URL'],row_factory=dict_row) as c:
 rows=c.execute('''select distinct on (j.scope_key) j.scope_key,e.result,(select jsonb_agg(jsonb_build_object('kind',t.kind,'status',t.validation_status,'reasons',t.validation_reasons,'index',t.item_index)) from task_candidates t where t.extraction_id=e.id) validation,e.processed_at from ai_extractions e join ai_processing_jobs j on j.id=e.job_id where j.prompt_version='assisthub-intelligence-v1.0.2' order by j.scope_key,e.processed_at desc''').fetchall()
 print(json.dumps(rows,default=str))
