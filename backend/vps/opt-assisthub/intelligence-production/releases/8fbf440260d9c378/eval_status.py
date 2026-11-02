import os,json
import psycopg
from psycopg.rows import dict_row
with psycopg.connect(os.environ['DATABASE_URL'],row_factory=dict_row) as c:
 for label,q in {
 'jobs':'SELECT scope_key,status,last_error FROM ai_processing_jobs ORDER BY created_at LIMIT 30',
 'extractions':'SELECT model,provider_model,jsonb_array_length(result->\'items\') items FROM ai_extractions',
 'candidates':'SELECT kind,validation_status,validation_reasons,payload FROM task_candidates LIMIT 12'
 }.items(): print(json.dumps({label:c.execute(q).fetchall()},default=str))
