#!/usr/bin/env python3
"""Replay I0's native browser assertions on a hash-bound source snapshot, no Git.

Only the model HTTP leaf is synthetic. No business or native handler is replaced.
The source() Git inventory in I0's harness is replaced by byte inventory; the
assertion/operation body stays byte-identical. The sole product overlay is U13.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

OWN=Path(__file__).resolve().parents[3]
OUT=OWN/'tests/features/gu_renderer/evidence/attempt4'
I0=OWN.parent/'I0'
STOP=Path.home()/'.control-plane/failover/STOP_REQUESTED'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def stopped():
    if STOP.exists():raise SystemExit('STOP_REQUESTED present')

def prepare():
    stopped()
    if (OUT/'native-snapshot.json').exists():raise SystemExit('preserve existing snapshot receipt before preparing another run')
    root=Path(tempfile.mkdtemp(prefix='u13-a4-candidate-',dir='/tmp'))
    manifest={}
    def copy_tree(src,dst):
        for p in sorted(src.rglob('*')):
            rel=p.relative_to(src)
            if any(v in {'.git','.local','__pycache__','node_modules','.venv'} for v in rel.parts):continue
            if not p.is_file() or p.is_symlink():continue
            if p.suffix not in {'.py','.js','.mjs','.html','.css','.json','.md','.xml','.txt','.sql','.yaml','.yml','.sh'} and p.name!='.ui26-isolated-native':continue
            target=dst/rel;target.parent.mkdir(parents=True,exist_ok=True)
            before=sha(p);shutil.copyfile(p,target)
            if sha(target)!=before or sha(p)!=before:raise RuntimeError('producer drift: '+str(p))
            manifest[str(p)]={'copy':str(target.relative_to(root)),'sha256':before}
    for name in ('web','server','contracts','prompts'):
        copy_tree(I0/name,root/name)
    for name in ('index.html','package.json','docs/worklines/index.json','tools/run-ui26-model.py'):
        p=I0/name;dst=root/name;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(p,dst)
        manifest[str(p)]={'copy':name,'sha256':sha(p)}
    copy_tree(I0/'tests/integration/ui26',root/'tests/integration/ui26')
    for name in ('core','deploy','adapters','engineering','bridge'):
        copy_tree(I0/'.local/backend'/name,root/'.local/backend'/name)
    copy_tree(I0/'.local/i0-attempt7/native-final',root/'native')
    candidate=json.loads((I0/'contracts/common/i0-attempt7-candidate.json').read_text())
    for group,base in [('ui',I0),('backend',I0/'.local/backend')]:
        for name,expected in candidate['repos'][group]['working_files'].items():
            # Only runtime inputs actually consumed by this bounded journey.
            if str(base/name) in manifest:
                assert manifest[str(base/name)]['sha256']==expected,('frozen candidate drift',name)
    for name,expected in candidate['native']['patched_files'].items():
        assert sha(root/'native'/name)==expected,('native drift',name)
    original=(root/'tests/integration/ui26/native-browser-check.mjs').read_text()
    start=original.index('async function sources() {')
    end=original.index('\nconst sourceBefore=',start)
    adapted=original[:start]+'''async function sources() {
 const inventory=JSON.parse(await readFile('snapshot-inventory.json','utf8'));
 const files={};for(const file of inventory)files[file]=createHash('sha256').update(await readFile(path.join(root,file))).digest('hex');
 return {snapshot:files};
}'''+original[end:]
    # Keep every original operation and assertion verbatim.
    assert adapted[adapted.index('\nconst sourceBefore='):]==original[end:]
    harness=root/'tests/integration/ui26/native-browser-check.mjs';harness.write_text(adapted)
    inventory=sorted(str(p.relative_to(root)) for p in root.rglob('*') if p.is_file())
    (root/'snapshot-inventory.json').write_text(json.dumps(inventory))
    for src,item in manifest.items():
        assert sha(Path(src))==item['sha256'],('producer drift during snapshot',src)
    result={'snapshot':str(root),'inputs':manifest,'candidate_sha256':sha(I0/'contracts/common/i0-attempt7-candidate.json'),
        'original_harness_sha256':hashlib.sha256(original.encode()).hexdigest(),'adapted_harness_sha256':sha(harness),
        'adaptation':'Git source inventory only; entire assertion/operation body byte-identical',
        'baseline_feature_sha256':sha(root/'web/features/gu_renderer/feature.js')}
    OUT.mkdir(parents=True,exist_ok=True);(OUT/'native-snapshot.json').write_text(json.dumps(result,indent=2)+'\n')
    print(root)

def run(mode):
    stopped();snapshot=json.loads((OUT/'native-snapshot.json').read_text());root=Path(snapshot['snapshot'])
    source=OWN/'web/features/gu_renderer/feature.js' if mode=='green' else OUT/'feature.before.js'
    if mode=='red':assert sha(source)==snapshot['baseline_feature_sha256']
    shutil.copyfile(source,root/'web/features/gu_renderer/feature.js')
    env={k:os.environ[k] for k in ('PATH','LANG','LC_ALL','TZ','TMPDIR') if k in os.environ}
    evidence=OUT/('native-'+mode)
    if evidence.exists():raise SystemExit('preserve existing '+str(evidence)+' before another run')
    env.update(UI26_NATIVE_ROOT=str(root/'native'),UI26_EVIDENCE_DIR=str(evidence))
    cmd=['node','tests/integration/ui26/native-browser-check.mjs']
    with (OUT/('native-'+mode+'.log')).open('w') as log:
        result=subprocess.run(cmd,cwd=root,env=env,stdout=log,stderr=subprocess.STDOUT)
    entry={'command':cmd,'cwd':str(root),'environment':env,'exit':result.returncode,
        'product_overlay_sha256':sha(root/'web/features/gu_renderer/feature.js'),'evidence':str(evidence)}
    (OUT/('native-'+mode+'-command.json')).write_text(json.dumps(entry,indent=2)+'\n')
    stopped();print(json.dumps(entry));raise SystemExit(result.returncode)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['prepare','red','green']);a=p.parse_args()
    prepare() if a.mode=='prepare' else run(a.mode)
