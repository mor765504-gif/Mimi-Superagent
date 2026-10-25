"""No network binding: Chrome local-file modules and actual renderer/actions.

Snapshots are read from a real temporary Core Store. The HTTP fixture is read-only
and exists solely to test unsent form state under U03's real panel replacement.
"""
import sys
import json
import shutil
import subprocess
import tempfile
from pathlib import Path
from datetime import datetime, timezone
ROOT=Path(__file__).resolve().parents[3]; I0=ROOT.parent/'I0';U03=ROOT.parent/'U03'
sys.path[:0]=[str(ROOT),str(U03),str(I0),str(ROOT/'.local/backend/core'),str(ROOT/'.local/backend')]
from assisthub_core.store import Store,open_reader
from assisthub_core.tools.registry import ToolContext
from assisthub_core.ui26_task_restore import TrackingCore
from server.features.mimi_tasks.adapter import TasksAdapter
from server.features.mimi_today_brief.adapter import BriefAdapter,BoundCoreTools
AUTH={'authenticated':True,'principal':'isolated-owner','profile':'personal','allowed_sessions':[],'allowed_seats':[]}
NOW=datetime(2026,10,26,tzinfo=timezone.utc)
out=ROOT/'tests/features/mimi_tasks/evidence'
with tempfile.TemporaryDirectory(prefix='u04-file-browser-') as tmp:
 work=Path(tmp);site=work/'site';site.mkdir();(site/'web').mkdir()
 for name in ('shell','styles','shared'):shutil.copytree(I0/'web'/name,site/'web'/name)
 (site/'web/shared/tracking').mkdir(exist_ok=True)
 shutil.copy2(ROOT/'web/shared/tracking/waiting.js',site/'web/shared/tracking/waiting.js')
 shutil.copy2(U03/'web/shared/tracking/schedule.js',site/'web/shared/tracking/schedule.js')
 for source in (ROOT/'web/features/mimi_tasks',U03/'web/features/mimi_today_brief'):
  shutil.copytree(source,site/'web/features'/source.name)
 html=(I0/'index.html').read_text().replace('src="/web/shell/main.js"','src="./web/drafts.test.mjs"').replace('href="/web/','href="./web/')
 (site/'index.html').write_text(html)
 shutil.copy2(ROOT/'tests/features/mimi_tasks/drafts.test.mjs',site/'web/drafts.test.mjs')
 db=work/'core.db';store=Store(db,work/'blobs')
 try:
  store.conn.executescript((ROOT/'.local/backend/core/assisthub_core/ui26_schema_mimi_tasks.sql').read_text())
  for title in ('First task','Second task'):store.command('record_task',dict(title=title,due='2026-10-26'),NOW)
  binding=('isolated-owner','personal');core=TrackingCore({binding:store},clock=lambda:NOW)
  tracking=TasksAdapter(core).read(AUTH)
  context=ToolContext(lambda:open_reader(db),{},now=lambda:NOW,command=store.command)
  brief=BriefAdapter(core=BoundCoreTools({binding:context})).today(AUTH)
  (site/'web/models.js').write_text('export const auth='+json.dumps(AUTH)+';\nexport const tracking='+json.dumps(tracking)+';\nexport const brief='+json.dumps(brief)+';')
 finally:store.close()
 command=['/Applications/Google Chrome.app/Contents/MacOS/Google Chrome','--headless=new','--no-first-run','--no-default-browser-check','--disable-background-networking','--disable-component-update','--disable-sync','--disable-extensions','--password-store=basic','--use-mock-keychain','--allow-file-access-from-files','--user-data-dir='+str(work/'chrome'),'--dump-dom','--virtual-time-budget=8000',(site/'index.html').as_uri()]
 result=subprocess.run(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=45)
 (out/'file-browser-dom.html').write_text(result.stdout)
 (out/'file-browser-chrome.log').write_text(result.stderr)
 passed='id="u04-result" data-status="PASS"' in result.stdout
 from html import unescape
 import re
 match=re.search(r'<pre id="u04-result" data-status="(?:PASS|FAIL)">(.*?)</pre>',result.stdout,re.S)
 report=json.loads(unescape(match[1])) if match else {'status':'FAIL','error':'Browser result missing'}
 report.update(exit_status=result.returncode,evidence='file-browser-dom.html',scope='fixture reads; final draft rendering/actions only; no live or independent acceptance')
 (out/'file-browser-report.json').write_text(json.dumps(report,indent=2))
 print(json.dumps(report,indent=2))
 raise SystemExit(0 if passed and result.returncode==0 else 1)
