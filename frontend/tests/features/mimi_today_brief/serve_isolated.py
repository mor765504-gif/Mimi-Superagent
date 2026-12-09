"""Run the real I0 shell + U03 adapter with a temp Core DB on lane port 18330.

Only Feed/Goal/job sources below are fixtures, explicitly labelled in the shell.
No external credentials, calendar clients, sends or production state.
"""
import json
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]
I0=ROOT.parent/'I0'
sys.path.extend([str(ROOT),str(I0),str(ROOT/'.local/backend/core')])
from assisthub_core import store
from assisthub_core.tools.registry import ToolContext
from server.app import App,create_server
from server.features.mimi_today_brief.adapter import BriefAdapter,BoundCoreTools
from server.features.mimi_today_brief.feature import register
NOW=datetime(2026,10,25,23,30,tzinfo=timezone.utc)
AUTH={'authenticated':True,'principal':'isolated-owner','profile':'isolated-profile','allowed_sessions':[],'allowed_seats':[]}
class Source:
    def __init__(self,value): self.value=value
    def read(self,identity): return self.value

def main():
    with tempfile.TemporaryDirectory(prefix='u03-browser-') as directory:
        root=Path(directory)
        shutil.copyfile(I0/'index.html',root/'index.html')
        shutil.copytree(I0/'web',root/'web')
        shutil.copytree(ROOT/'web/features/mimi_today_brief',root/'web/features/mimi_today_brief',dirs_exist_ok=True)
        (root/'web/shared/tracking').mkdir(parents=True,exist_ok=True)
        shutil.copyfile(ROOT/'web/shared/tracking/schedule.js',root/'web/shared/tracking/schedule.js')
        (root/'web/shell/feature-registry.generated.js').write_text("export const featureEntries=[{id:'mimi_today_brief',owner:'U03',load:()=>import('../features/mimi_today_brief/feature.js')}];")
        with store.Store(root/'core.db',root/'blobs') as core:
            task=core.command('record_task',{'title':'隔离任务：90 分钟写作','due':'2026-10-26'},NOW)['task']
            core.command('update_task',{'task_id':task['task_id'],'estimate_minutes':90},NOW)
            core.command('record_waiting',{'subject':'隔离等待：导师回信','counterparty':'测试导师','expect_by':'2026-10-26'},NOW)
            core.command('record_event',{'title':'隔离会议','starts_at':'2026-10-26T09:00:00+08:00','ends_at':'2026-10-26T10:00:00+08:00'},NOW)
            core.command('plan_schedule',{'horizon_days':7},NOW)
            tools=BoundCoreTools({('isolated-owner','isolated-profile'):ToolContext(lambda:store.open_reader(core.db_path),{},now=lambda:NOW,command=core.command)})
            stamp=NOW.isoformat()
            adapter=BriefAdapter(tools,feed=Source({'status':'ok','as_of':stamp,'unread_count':2,'version':1,'items':[]}),
                goals=Source({'status':'ok','as_of':stamp,'items':[{'goal_id':'isolated-goal','title':'隔离目标','remaining_steps':2,'steps':[]}]}),
                job=Source({'status':'ok','as_of':stamp,'job_id':'isolated-job','job':{'id':'isolated-job','name':'早报（fixture）','schedule':'45 7 * * 1-5','timezone':'Asia/Shanghai','enabled':True,'last_output':'隔离早报输出，不会发送。'}}))
            app=App(root=root,fixture=True,services={'mimi_today_brief':adapter})
            app.set_auth_provider(lambda request:AUTH)
            register(app)
            server=create_server(app,18330)
            print(json.dumps({'url':'http://127.0.0.1:18330','mode':'FIXTURE UI + real isolated Core','task_id':task['task_id']}),flush=True)
            try: server.serve_forever()
            except KeyboardInterrupt: pass
            finally: server.server_close()
if __name__=='__main__':main()
