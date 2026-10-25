#!/usr/bin/env python3
"""Disposable I0 + U15 + U16 application. No network except owned loopback port.

--apply-u15-request applies the exact integration request to the disposable copy
only. It never changes U15's checkout; evidence must disclose this condition.
"""
import argparse
from datetime import datetime, timedelta, timezone
import importlib.util
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading

ROOT = Path(__file__).resolve().parents[3]
I0, U15 = ROOT.parent/'I0', ROOT.parent/'U15'
for path in (I0, U15, ROOT, ROOT/'.local/backend', ROOT/'.local/backend/core'):
    sys.path.insert(0, str(path))
from server.app import App, create_server
from engineering.parallel_control.ui26_org_actual import OrgActual, FileObservations, iso
from assisthub_core.store import Store


def load(path, name, app):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    module.register(app)


def prepare(root, apply_request):
    shutil.copy(I0/'index.html', root/'index.html')
    shutil.copytree(I0/'web', root/'web')
    shutil.copytree(U15/'web/features/org_formal', root/'web/features/org_formal', dirs_exist_ok=True)
    shutil.copytree(ROOT/'web/features/org_actual', root/'web/features/org_actual', dirs_exist_ok=True)
    if apply_request:
        subprocess.run(['patch', '-p1', '-i', str(ROOT/'tests/features/org_actual/U15-request.patch')], cwd=root, check=True)
    (root/'web/shell/feature-registry.generated.js').write_text("export const featureEntries = [\n"
        "{id:'org_formal',owner:'U15',load:()=>import('../features/org_formal/feature.js')},\n"
        "{id:'org_actual',owner:'U16',load:()=>import('../features/org_actual/feature.js')}];\n")
    now = datetime.now(timezone.utc)
    registry = root/'seats.json'
    registry.write_text(json.dumps({'metadata': {'evidence': 'isolated test registry, not production'}, 'seats': [
        {'id': 'run', 'name': '测试操作者', 'parent': None, 'layer': 'apex', 'status': 'active'},
        {'id': 'mimi', 'name': '秘秘', 'parent': 'run', 'layer': 'middle', 'status': 'active', 'purpose': '保留原有形象与交互'},
        {'id': 'c0', 'name': '总控', 'parent': 'run', 'layer': 'middle', 'status': 'active'},
        {'id': 'sec', 'name': '网安', 'parent': 'run', 'layer': 'support', 'status': 'active', 'called_via': ['mimi']}]}))
    observations=root/'events.jsonl'
    observations.write_text(''.join(json.dumps({'event_id': 'fixture-call-'+str(n), 'run_id':'fixture-observation-run', 'call_id':str(n),
        'occurred_at':iso(now-timedelta(days=1)), 'caller_seat_id':'c0', 'seat_id':'sec'})+'\n' for n in range(7))+
        json.dumps({'run_id':'fixture-running', 'seat':'sec', 'spawned_by':'c0', 'started':iso(now-timedelta(minutes=10)), 'ended':None, 'calls':[]})+'\n')
    coverage=root/'coverage.json'
    coverage.write_text(json.dumps({'source_id':'isolated-fixture-observations', 'synced_at':iso(now), 'evidence_ref':'test-seeded-scan',
        'intervals':[{'start':iso(now-timedelta(days=10)), 'end':iso(now), 'evidence_ref':'test-seeded-window'}]}))
    store=Store(root/'core.sqlite', root/'blobs')
    db=store.conn
    db.executescript((ROOT/'.local/backend/core/assisthub_core/ui26_schema_org_actual.sql').read_text())
    service=OrgActual.from_store(store,registry,FileObservations(observations,source_id='isolated-fixture-observations',coverage_path=coverage),
        readers=['isolated-test-owner'],writers=['isolated-test-owner'],source_id='isolated-test-registry')
    service.publish([{'proposal_id':'create-transcribe', 'kind':'设新岗位', 'text':'隔离应用测试：设立转写岗位，可撤销。',
        'operations':[{'op':'create_seat','seat':{'id':'zhuanxie','name':'转写','parent':'mimi','layer':'core','status':'active','entry':None}}]}])
    app=App(root=root,services={'org_actual':service,'org_formal':{'registry_path':registry,'source_id':'isolated-test-registry',
        'source_kind':'registry','registry_readers':['isolated-test-owner']}})
    app.set_auth_provider(lambda request:{'authenticated':True,'principal':'isolated-test-owner','profile':{'display_name':'隔离应用测试'},
        'allowed_sessions':[],'allowed_seats':['run','mimi','c0','sec','zhuanxie']})
    load(U15/'server/features/org_formal/feature.py','server.features.org_formal.feature',app)
    load(ROOT/'server/features/org_actual/feature.py','server.features.org_actual.feature',app)
    return app,store


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=18460, choices=(18460,18469))
    parser.add_argument('--apply-u15-request', action='store_true')
    parser.add_argument('--smoke', action='store_true', help='Run action smoke and shut down this disposable server')
    args=parser.parse_args()
    with tempfile.TemporaryDirectory(prefix='ui26-u16-app-') as directory:
        root=Path(directory)
        app,store=prepare(root,args.apply_u15_request)
        server=create_server(app,args.port)
        print(json.dumps({'url':f'http://127.0.0.1:{args.port}','data_root':str(root),
            'evidence_level':'isolated_real_application_seeded_fixture_observations','u15_request_applied_to_disposable_copy':args.apply_u15_request}),flush=True)
        try:
            if args.smoke:
                evidence=ROOT/'tests/features/org_actual/evidence'
                files=[ROOT/'web/features/org_actual/feature.js',ROOT/'server/features/org_actual/feature.py',
                       ROOT/'.local/backend/engineering/parallel_control/ui26_org_actual.py',
                       ROOT/'.local/backend/core/assisthub_core/ui26_schema_org_actual.sql',
                       ROOT/'tests/features/org_actual/U15-request.patch',
                       I0/'server/app.py',I0/'web/shell/runtime.js',I0/'web/shell/prototype.js',
                       U15/'server/features/org_formal/feature.py',U15/'server/features/org_formal/registry.py',
                       U15/'web/features/org_formal/feature.js']
                (evidence/'candidate.json').write_text(json.dumps({'base_feature_head':'1eb30df113b71fed9813f75b9e5d3c063b3d916c',
                    'uncommitted_source':True,'u15_patch_applied_only_to_disposable_copy':args.apply_u15_request,
                    'source_sha256':{str(f):hashlib.sha256(f.read_bytes()).hexdigest() for f in files}},indent=2)+'\n')
                thread=threading.Thread(target=server.serve_forever,daemon=True)
                thread.start()
                try:
                    result=subprocess.run(['node',str(ROOT/'tests/features/org_actual/isolated_smoke.mjs'),str(args.port)],
                                          cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
                    (evidence/'isolated-final-smoke.json').write_text(result.stdout)
                    print(json.dumps({'smoke_exit_status':result.returncode,'evidence':str(evidence/'isolated-final-smoke.json')}),flush=True)
                finally:
                    server.shutdown();thread.join(timeout=5)
                if result.returncode:
                    raise SystemExit(result.returncode)
            else:
                server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close();store.close()

if __name__=='__main__':
    main()
