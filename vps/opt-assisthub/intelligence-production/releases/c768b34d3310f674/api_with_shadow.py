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
from ra_summary import ra_brief
from operations_http import calendar_subscription, make_handler

original_brief = api.secretary_brief


def brief(limit=20):
    result = original_brief(limit)
    result['background_intelligence'] = {'status':'unavailable','counts':None,'suggestions':[],
                                         'shadow_only':True,'label':'后台处理状态暂不可用'}
    result['ra'] = {'available':False,'status':'unavailable','coverage':None,
                    'error_type':'database_unavailable','outbound_actions_enabled':False}
    try:
        with psycopg.connect(os.environ['SHADOW_DATABASE_URL'], row_factory=dict_row, connect_timeout=10) as conn:
            conn.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY')
            conn.execute("SET LOCAL statement_timeout='10s'")
            if conn.execute('SELECT current_user AS role').fetchone()['role'] != 'assisthub_shadow_query':
                raise ValueError('dedicated_shadow_query_role_required')
            # Separate savepoints keep a domain failure from hiding the other.
            try:
                with conn.transaction():
                    result['background_intelligence'] = shadow_brief(conn, min(max(int(limit),1),5))
            except Exception:
                pass
            result['ra'] = ra_brief(conn, include_selected=True, limit=min(max(int(limit),1),5))
    except Exception:
        pass
    result['background_intelligence']['generation_enabled'] = os.environ.get('INTELLIGENCE_SHADOW_ENABLED') == 'true'
    result['calendar'] = calendar_subscription(api.PUBLIC_BASE_URL)
    return result


api.secretary_brief = brief

if __name__ == '__main__':
    ThreadingHTTPServer((os.environ.get('ASSISTHUB_HOST','127.0.0.1'),
                        int(os.environ.get('ASSISTHUB_PORT','8787'))),make_handler(api)).serve_forever()
