"""Actual App/Core with disposable synthetic state; no native/provider bindings."""
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import sys
from datetime import datetime, timezone
ROOT = Path(__file__).resolve().parents[3]
REPO = ROOT.parent
sys.path[:0] = [str(ROOT), str(REPO/'backend'), str(REPO/'backend/core')]
from server.app import App, create_server
from server.features.mimi_tasks.feature import register as tasks
from server.features.mimi_goals.feature import register as goals
from assisthub_core.store import Store
from assisthub_core.ui26_task_restore import TrackingCore
from assisthub_core.goals import GoalsService
AUTH = dict(authenticated=True, principal='daily-synthetic', profile='daily-local', allowed_sessions=[], allowed_seats=[])
with TemporaryDirectory(prefix='daily-localization-') as tmp:
    root=Path(tmp);site=root/'site';site.mkdir()
    for name in ['shell','shared','styles','assets','features/mimi_tasks','features/mimi_goals']:
        shutil.copytree(ROOT/'web'/name,site/'web'/name)
    (site/'index.html').write_text((ROOT/'index.html').read_text().replace('/web/shell/main.js','/web/boot.js'))
    (site/'web/boot.js').write_text((Path(__file__).with_name('boot.js')).read_text())
    store=Store(root/'core.db',root/'blobs')
    now=datetime(2026,11,4,tzinfo=timezone.utc)
    store.command('record_task',dict(title='名字',request_key='seed'),now)
    store.command('record_event',dict(title='Schedule 名字',starts_at='2026-11-05T10:00:00+08:00',ends_at='2026-11-05T11:00:00+08:00'),now)
    app=App(site,services={'ui26.task_core':TrackingCore({('daily-synthetic','daily-local'):store},clock=lambda:now),'mimi_goals':GoalsService(store)})
    app.set_auth_provider(lambda request:AUTH)
    tasks(app);goals(app)
    server=create_server(app,18268)
    print('DAILY_ACTUAL_APP_CORE http://127.0.0.1:18268',flush=True)
    try:server.serve_forever()
    finally:server.server_close();store.close()
