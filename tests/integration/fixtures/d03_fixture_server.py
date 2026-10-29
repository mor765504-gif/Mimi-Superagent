"""Synthetic identity and content for the D03 local Core/App browser test."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import json
import hashlib
from urllib.parse import urlparse, parse_qs
from assisthub_core.enterprise_meetings.action_repository import encode
import threading

from assisthub_core.server import CoreServer
from assisthub_core.core_protocol import CoreClient
from assisthub_core.enterprise_finance.repository import SQLiteRepository
from assisthub_core.enterprise_auth.grants import AuthoritySnapshot, Grant
from deploy.mimi_cli.enterprise_binding import HostBinding, TrustedProjection
from deploy.mimi_cli.enterprise_service import bind_enterprise
from server.app import App, create_server
from server.features.enterprise_finance.feature import HostFinance, register as finance_register
from server.features.enterprise_meetings.feature import register as meeting_register
from server.features.enterprise_access.feature import HostAccess, register as access_register

ROOT = Path(__file__).resolve().parents[3]
NOW = datetime(2026, 10, 28, tzinfo=timezone.utc)

# The test page mounts the actual registered feature and actual domain modules.
# The normal index and main.js boot; fixture code drives only visible UI controls.
BROWSER_SCRIPT = (ROOT / 'tests/integration/fixtures/d03_vertical_browser.js').read_text()
PAGE = (ROOT / 'index.html').read_text().replace('</body>', '<p>FIXTURE: synthetic identity and data</p><pre id="u21-result"></pre><script type="module">' + BROWSER_SCRIPT + '</script></body>')

class Fixture:
    def __init__(self, state):
        state = Path(state)
        self.core = CoreServer(state/'core.db', state/'blobs', state/'public.sock', host_socket_path=state/'host.sock')
        binding = HostBinding('synthetic-domain', 'synthetic-user', 'synthetic-session', 1)
        grants = tuple(Grant('synthetic-domain','synthetic-user','owner',kind,obj,a,NOW+timedelta(days=1),False) for kind,obj in [('transcript','t'),('financial_document','d'),('enterprise','context')] for a in ('read','write'))
        proposal = hashlib.sha256(encode(['t', 1, {'text':'synthetic proposed action','segmentIndexes':[0]}]).encode('utf-8')).hexdigest()
        grants += tuple(Grant('synthetic-domain','synthetic-user','owner','meeting_action',proposal,a,NOW+timedelta(days=1),False) for a in ('read','write'))
        self.checkpoints = []
        source = type('Source', (), {})()
        source.current = lambda: TrustedProjection(binding,'owner',AuthoritySnapshot('synthetic-user',True,grants))
        @contextmanager
        def context(selector):
            yield (source,binding) if selector == 'synthetic-selector' else None
        cell = dict(document_id='synthetic-domain:d',revision='r1',page=1,table=1,row=1,column=1,text='synthetic cell',verification_status='unverified')
        SQLiteRepository(self.core.store).create_revision('synthetic-domain:d',None,'r1',[cell])
        def list_materials(customer):
            with self.core.store._lock:
                row = self.core.store.conn.execute('SELECT current_revision FROM finance_documents WHERE document_id=?', (customer+':d',)).fetchone()
            return [dict(document_id='d', revision=row[0], title='Synthetic statement')] if row else []
        bind_enterprise(self.core.services, context, clock=lambda: NOW, material_listing=list_materials, finance_key=lambda customer, document: customer+':'+document, minutes_generator=lambda snapshot: {'decisions':[], 'disagreements':[], 'unresolved':[], 'actions':[{'text':'synthetic proposed action','segment_indices':[0]}]})
        self.core.start()
        client = CoreClient(state/'host.sock')
        self.app = App(root=ROOT, services={'enterprise_access':HostAccess(client.call,lambda _: 'synthetic-selector'), 'enterprise_meetings':{'client':client,'selectors':{('synthetic-user','synthetic-profile'):'synthetic-selector'}},'enterprise_finance':HostFinance(client.call,lambda _: 'synthetic-selector')})
        self.app.set_auth_provider(lambda _: {'authenticated':True,'principal':'synthetic-user','profile':'synthetic-profile'})
        finance_register(self.app); meeting_register(self.app); access_register(self.app)
        self.http = create_server(self.app,0)
        base = self.http.RequestHandlerClass
        fixture = self
        class Handler(base):
            def do_GET(self):
                if self.path.startswith('/d03-checkpoint?'):
                    name = parse_qs(urlparse(self.path).query)['name'][0]
                    with fixture.core.store._lock:
                        count = fixture.core.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0]
                    fixture.checkpoints.append({'name': name, 'tasks': count})
                    self.send_bytes(200, json.dumps({'tasks':count}).encode(), 'application/json')
                elif self.path == '/':
                    self.send_bytes(200, PAGE.encode(), 'text/html; charset=utf-8')
                else: super().do_GET()
        self.http.RequestHandlerClass = Handler
        self.thread=threading.Thread(target=self.http.serve_forever,daemon=True); self.thread.start()
    def close(self):
        self.http.shutdown(); self.http.server_close(); self.thread.join(); self.core.stop()
