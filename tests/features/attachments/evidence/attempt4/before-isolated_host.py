"""Mount actual I0 app + U09, isolated Core and trusted synthetic fixture identity.

No Hermes, no external services, no private data. This is NOT live acceptance.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[3]
I0=ROOT.parent/'I0'
sys.path[:0]=[str(ROOT),str(I0),str(ROOT/'.local/backend'),str(ROOT/'.local/backend/core')]
from adapters.multimodal.ui26_materials import AttachmentMaterials
from assisthub_core.store import Store
from assisthub_core.service_host import CoreServiceHost
from server.features.attachments.feature import register
from server.app import App,create_server,Request

AUTH=dict(authenticated=True,principal='isolated-owner',profile='isolated-u09',
          allowed_sessions=['session-a'],allowed_seats=[])

class IsolatedHost:
    def __init__(self,port=18390):
        self.temp=tempfile.TemporaryDirectory(prefix='ui26-u09-')
        self.root=Path(self.temp.name).resolve()
        stage=self.root/'staging';stage.mkdir(mode=0o700)
        self.store=Store(self.root/'core.db',self.root/'blobs')
        self.store.conn.executescript((ROOT/'.local/backend/core/assisthub_core/ui26_schema_attachments.sql').read_text())
        with patch.dict(os.environ,{'ASSISTHUB_MATERIAL_STAGING_DIR':str(stage),'ASSISTHUB_MATERIAL_MAX_BYTES':'1048576'}):
            self.core=CoreServiceHost(self.store,scopes={})
        self.service=AttachmentMaterials(self.core,registry_root=self.root/'registry',
            allowed_mimes=['application/pdf','image/png','audio/wav','text/plain'])
        static=self.root/'static';static.mkdir()
        # Copy only the actual fixed shell and direct dependencies. No shared edits.
        for relative in ['index.html','web/styles','web/shell','web/shared/ui','web/shared/http.js']:
            source=I0/relative;target=static/relative;target.parent.mkdir(parents=True,exist_ok=True)
            if source.is_dir():shutil.copytree(source,target)
            else:shutil.copy2(source,target)
        for relative in ['web/features/attachments','web/shared/materials']:
            target=static/relative;target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copytree(ROOT/relative,target)
        (static/'web/shell/feature-registry.generated.js').write_text(
            "export const featureEntries=[{id:'attachments',owner:'U09',load:()=>import('../features/attachments/feature.js')}];\n")
        self.app=App(root=static,fixture=True,services={'attachments':self.service})
        self.app.set_auth_provider(lambda request:dict(AUTH))
        register(self.app);self.app.features.append('attachments')
        self.server=create_server(self.app,port)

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
