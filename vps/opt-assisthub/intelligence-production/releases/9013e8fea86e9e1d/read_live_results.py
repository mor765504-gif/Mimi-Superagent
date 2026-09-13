import os,json
import psycopg
from psycopg.rows import dict_row
with psycopg.connect(os.environ['DATABASE_URL'],row_factory=dict_row) as c:
 c.execute('SET TRANSACTION READ ONLY')
 rows=c.execute('''SELECT j.scope_key,e.id,e.model,e.input_hash,e.usage,e.result,
  (SELECT jsonb_agg(jsonb_build_object('kind',t.kind,'status',t.validation_status,'reasons',t.validation_reasons,'index',t.item_index)) FROM task_candidates t WHERE t.extraction_id=e.id) validation
 FROM ai_extractions e JOIN ai_processing_jobs j ON j.id=e.job_id ORDER BY j.scope_key''').fetchall()
 print(json.dumps(rows,default=str))
