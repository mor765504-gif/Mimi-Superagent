"""Disposable actual I0 host + U03/U04 + isolated Core. No private stores."""
import sys
import shutil
import tempfile
import hashlib
import json
from pathlib import Path
from datetime import datetime, timezone
ROOT=Path(__file__).resolve().parents[3]
I0=ROOT.parent/'I0'; U03=ROOT.parent/'U03'
sys.path[:0]=[str(ROOT),str(U03),str(I0),str(ROOT/'.local/backend/core'),str(ROOT/'.local/backend')]
from server.app import App, create_server
from server.features.mimi_tasks.feature import register
from server.features.mimi_today_brief.feature import register as brief_register
from server.features.mimi_today_brief.adapter import BoundCoreTools
from assisthub_core.store import Store, open_reader
from assisthub_core.tools.registry import ToolContext
from assisthub_core.ui26_task_restore import TrackingCore

AUTH={'authenticated':True,'principal':'isolated-owner','profile':'personal','allowed_sessions':[],'allowed_seats':[]}
NOW=datetime(2026,10,26,tzinfo=timezone.utc)
with tempfile.TemporaryDirectory(prefix='u04-browser-') as tmp:
    work=Path(tmp); site=work/'site'; site.mkdir(); (site/'web').mkdir()
    shutil.copy2(I0/'index.html',site/'index.html')
    for name in ('shell','styles','shared'):
        shutil.copytree(I0/'web'/name,site/'web'/name,ignore=shutil.ignore_patterns('__pycache__'))
    for source in (ROOT/'web/features/mimi_tasks',U03/'web/features/mimi_today_brief'):
        shutil.copytree(source,site/'web/features'/source.name)
    (site/'web/shared/tracking').mkdir(exist_ok=True)
    shutil.copy2(ROOT/'web/shared/tracking/waiting.js',site/'web/shared/tracking/waiting.js')
    shutil.copy2(U03/'web/shared/tracking/schedule.js',site/'web/shared/tracking/schedule.js')
    (site/'web/shell/feature-registry.generated.js').write_text("""export const featureEntries = [
{id:'mimi_today_brief',owner:'U03',load:()=>import('../features/mimi_today_brief/feature.js')},
{id:'mimi_tasks',owner:'U04',load:()=>import('../features/mimi_tasks/feature.js')}
];""")
    db=work/'core.db'; store=Store(db,work/'blobs')
    store.conn.executescript((ROOT/'.local/backend/core/assisthub_core/ui26_schema_mimi_tasks.sql').read_text())
    for title in ('U04 task','Second task'):
        store.command('record_task',dict(title=title,due='2026-10-26'),NOW)
    store.command('record_waiting',dict(subject='Tutor reply',counterparty='Tutor',channel='email',expect_by='2026-10-28'),NOW)
    store.command('record_event',dict(title='Tutor meeting',starts_at='2026-10-28T10:00:00+08:00',ends_at='2026-10-28T11:00:00+08:00'),NOW)
    asset=store.command('record_subscription',dict(service_name='VPN',status='active',renewal_at='2026-11-02T00:00:00+08:00',source_ref='manual:test',request_key='asset'),NOW)['asset']
    store.command('manage_subscription_reminder',dict(action='create',asset_id=asset['asset_id'],lead_days=3,request_key='reminder'),NOW)
    identity=('isolated-owner','personal')
    core=TrackingCore({identity:store},clock=lambda:NOW)
    ctx=ToolContext(lambda:open_reader(db),{},now=lambda:NOW,command=store.command,owner_ref='isolated-owner',scope='personal')
    app=App(site,services={'ui26.task_core':core,'ui26.core_tools':BoundCoreTools({identity:ctx})})
    app.set_auth_provider(lambda request:AUTH)
    brief_register(app);register(app)
    app.features=['mimi_today_brief','mimi_tasks']
    sources = {str(p.relative_to(site)):hashlib.sha256(p.read_bytes()).hexdigest() for p in site.rglob('*') if p.is_file()}
    for p in [ROOT/'server/features/mimi_tasks/adapter.py', ROOT/'server/features/mimi_tasks/feature.py',
              ROOT/'.local/backend/core/assisthub_core/tasks.py',ROOT/'.local/backend/core/assisthub_core/ui26_task_restore.py',
              ROOT/'.local/backend/core/assisthub_core/ui26_schema_mimi_tasks.sql',U03/'server/features/mimi_today_brief/adapter.py',
              I0/'server/app.py', I0/'server/shared/transport.py']:
        sources[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest()
    evidence=ROOT/'tests/features/mimi_tasks/evidence'
    evidence.mkdir(parents=True,exist_ok=True)
    (evidence/'browser-source-manifest.json').write_text(json.dumps(sources,indent=2))
    server=create_server(app,18340)
    print('U04 isolated actual Core/I0/U03/U04 http://127.0.0.1:18340',flush=True)
    try: server.serve_forever()
    finally: server.server_close();store.close()
