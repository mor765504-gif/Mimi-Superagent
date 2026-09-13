"""Existing private API plus separately authenticated read-only shadow state."""
import os
import sys
from pathlib import Path
from http.server import ThreadingHTTPServer
import psycopg
from psycopg.rows import dict_row

sys.path.insert(0, os.environ.get('ASSISTHUB_API_DIRECTORY', str(Path(__file__).parent/'app')))
import assisthub_api as api
from shadow_summary import shadow_brief

original_brief = api.secretary_brief


def brief(limit=20):
    result = original_brief(limit)
    try:
        with psycopg.connect(os.environ['SHADOW_DATABASE_URL'], row_factory=dict_row, connect_timeout=10) as conn:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            conn.execute("SET LOCAL statement_timeout='10s'")
            if conn.execute('SELECT current_user AS role').fetchone()['role'] != 'assisthub_shadow_query':
                raise ValueError('dedicated_shadow_query_role_required')
            result['background_intelligence'] = shadow_brief(conn, min(max(int(limit),1),5))
    except Exception:
        result['background_intelligence'] = {'status':'unavailable','counts':None,'suggestions':[],
                                             'shadow_only':True,'label':'后台处理状态暂不可用'}
    result['background_intelligence']['generation_enabled'] = os.environ.get('INTELLIGENCE_SHADOW_ENABLED') == 'true'
    return result


api.secretary_brief = brief

if __name__ == '__main__':
    ThreadingHTTPServer((os.environ.get('ASSISTHUB_HOST','127.0.0.1'),
                        int(os.environ.get('ASSISTHUB_PORT','8787'))),api.Handler).serve_forever()
