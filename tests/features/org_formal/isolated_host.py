"""Actual I0 host + U15 adapter, configured only with an isolated test registry."""
import argparse
from pathlib import Path
import shutil
import signal
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[3]
I0=ROOT.parent/'I0'
sys.path[:0]=[str(ROOT),str(I0)]
from server.app import App, create_server
from server.features.org_formal.feature import register


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--registry',required=True)
    parser.add_argument('--port',type=int,default=18450)
    parser.add_argument('--fixture',action='store_true')
    args=parser.parse_args()
    signal.signal(signal.SIGTERM, lambda signum, frame: sys.exit(0))
    if args.port not in (18450,18459):parser.error('Use U15 reserved ports')
    with tempfile.TemporaryDirectory(prefix='u15-shell-',dir=ROOT/'tests/features/org_formal') as tmp:
        shell=Path(tmp)
        shutil.copyfile(I0/'index.html',shell/'index.html')
        for name in ('shell','shared','styles'):
            shutil.copytree(I0/'web'/name,shell/'web'/name)
        shutil.copytree(ROOT/'web/features/org_formal',shell/'web/features/org_formal')
        (shell/'web/shell/feature-registry.generated.js').write_text("export const featureEntries=[{id:'org_formal',owner:'U15',load:()=>import('../features/org_formal/feature.js')}];\n")
        app=App(root=shell,fixture=args.fixture,services={'org_formal':dict(registry_path=args.registry,source_kind='fixture' if args.fixture else 'registry',source_id='isolated-test-file',registry_readers=['isolated-test-user'],instances=lambda auth:[dict(run_id='temporary-1',spawned_by='chief',seat='temp-worker',status='running')])})
        app.set_auth_provider(lambda req:dict(authenticated=True,principal='isolated-test-user',profile={'display_name':'隔离测试'},allowed_sessions=[],allowed_seats=['chief','worker','added','build']))
        register(app)
        app.features.append('org_formal')
        server=create_server(app,args.port)
        try:server.serve_forever()
        finally:server.server_close()

if __name__=='__main__':main()
