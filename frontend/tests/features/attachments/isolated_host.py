"""Mount actual I0 app + U09, isolated Core and trusted synthetic fixture identity.

No Hermes, no external services, no private data. This is NOT live acceptance.
"""
import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[3]
sys.dont_write_bytecode=True
CANDIDATE=os.environ.get('UI26_U09_CANDIDATE_ROOT')
BACKEND_SELECTION=os.environ.get('UI26_U09_BACKEND_ROOT')
if bool(CANDIDATE) != bool(BACKEND_SELECTION):
    raise ValueError('Explicit candidate and backend roots must be selected together')
LEGACY_LAYOUT=(ROOT.parent/'I0'/'index.html').is_file() and (ROOT/'.local/backend/core').is_dir()
I0=Path(CANDIDATE).resolve() if CANDIDATE else ROOT.parent/'I0' if LEGACY_LAYOUT else ROOT
BACKEND=Path(BACKEND_SELECTION).resolve() if BACKEND_SELECTION else ROOT/'.local/backend' if LEGACY_LAYOUT else ROOT.parent
sys.path[:0]=[str(I0 if CANDIDATE else ROOT),str(I0),str(BACKEND),str(BACKEND/'core')]
from adapters.multimodal.ui26_materials import AttachmentMaterials
from assisthub_core.store import Store, MIGRATIONS
from assisthub_core.service_host import CoreServiceHost
from server.features.attachments.feature import register
from server.app import App,create_server,Request

AUTH=dict(authenticated=True,principal='isolated-owner',profile='isolated-u09',
          allowed_sessions=['session-a'],allowed_seats=[])

def initialize_attachment_schema(store):
    """Use Store-owned migrations; apply the pending fragment only on old leaves."""
    registered=[(version,path) for version,path in MIGRATIONS
                if 'CREATE TABLE ui26_attachment_uploads' in path.read_text()]
    present=store.conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='ui26_attachment_uploads'").fetchone()
    schema_version=store.conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()[0]
    if registered:
        if not present:
            raise AssertionError('Registered attachment migration did not create its table')
        mode='store_registered_migration'
        scripts=[dict(version=v,path=str(p),sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for v,p in registered]
    else:
        if CANDIDATE:
            raise AssertionError('Final candidate must register its own attachment migration')
        if present:
            raise AssertionError('Unregistered attachment table already exists')
        fragment=BACKEND/'core/assisthub_core/ui26_schema_attachments.sql'
        store.conn.executescript(fragment.read_text())
        mode='legacy_leaf_pending_fragment'
        scripts=[dict(path=str(fragment),sha256=hashlib.sha256(fragment.read_bytes()).hexdigest())]
    return dict(mode=mode,schema_version=schema_version,scripts=scripts)

class IsolatedHost:
    def __init__(self,port=18390):
        self.temp=tempfile.TemporaryDirectory(prefix='ui26-u09-')
        self.root=Path(self.temp.name).resolve()
        stage=self.root/'staging';stage.mkdir(mode=0o700)
        self.store=Store(self.root/'core.db',self.root/'blobs')
        self.schema_initialization=initialize_attachment_schema(self.store)
        with patch.dict(os.environ,{'ASSISTHUB_MATERIAL_STAGING_DIR':str(stage),'ASSISTHUB_MATERIAL_MAX_BYTES':'1048576'}):
            self.core=CoreServiceHost(self.store,scopes={})
        self.service=AttachmentMaterials(self.core,registry_root=self.root/'registry',
            allowed_mimes=['application/pdf','image/png','audio/wav','text/plain'])
        legacy_static=LEGACY_LAYOUT and not CANDIDATE
        static=self.root/'static' if legacy_static else I0
        if legacy_static:
            self._legacy_static(static)
        # Match I0 create_application's normal bootstrap for complete candidates.
        # Synthetic boundary services/auth remain explicitly labelled separately.
        self.app=App(root=static,fixture=not bool(CANDIDATE),services={'attachments':self.service})
        self.app.set_auth_provider(lambda request:dict(AUTH))
        register(self.app);self.app.features.append('attachments')
        self.server=create_server(self.app,port)

    def _legacy_static(self,static):
        static.mkdir()
        # Copy only the actual fixed shell and direct dependencies. No shared edits.
        for relative in ['index.html','web/styles','web/shell','web/shared/ui','web/shared/http.js']:
            source=I0/relative;target=static/relative;target.parent.mkdir(parents=True,exist_ok=True)
            if source.is_dir():shutil.copytree(source,target)
            else:shutil.copy2(source,target)
        for relative in ['web/features/attachments','web/features/library','web/shared/materials']:
            if not (ROOT/relative).exists():
                continue
            target=static/relative;target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copytree(ROOT/relative,target)
        (static/'web/shell/feature-registry.generated.js').write_text(
            "export const featureEntries=[{id:'attachments',owner:'U09',load:()=>import('../features/attachments/feature.js')}];\n")

    def close(self):
        self.server.server_close();self.store.close();self.temp.cleanup()

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--port',type=int,default=18390)
    args=parser.parse_args()
    if args.port not in (18390,18399):parser.error('U09 ports only')
    host=IsolatedHost(args.port)
    print(f'FIXTURE shell/auth; REAL isolated Core/registry http://127.0.0.1:{args.port}',flush=True)
    try:host.server.serve_forever()
    except KeyboardInterrupt:pass
    finally:host.close()
