#!/usr/bin/env python3
"""Local-only replay on U13a4's frozen native input; no Git/SSH/provider.

The original run keeps all operations/assertions byte-identical to U13's saved
Git-free harness. The queue run replaces only its slider/click operations with
two queued values and a turn, retaining the original assertion expressions.
"""
import argparse
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile

OWN=Path(__file__).resolve().parents[3]
FIXED=OWN/'tests/features/gu_actions/evidence/attempt2'
OUT=Path(os.environ.get('UI26_U14_AWAIT_OUT',str(FIXED))).resolve()
STOP=Path('/Users/run176504/.control-plane/failover/STOP_REQUESTED')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def stopped():
    if STOP.exists():raise SystemExit('STOP_REQUESTED present')
def queue_harness(original):
    start=original.index(" await evaluate(`window.__firstApp=")
    end=original.index('\n await delay(300);',start)
    injection=(OWN/'tests/features/gu_actions/native-queue-injection.mjs').read_text()
    queued=original[:start]+injection+original[end:]
    click=" await evaluate(`document.querySelector('[data-act=\"gu-btn\"]').click();true`);"
    assert queued.count(click)==1
    queued=queued.replace(click," // Button was immediately queued above; no second click.")
    original_checks=[s for s in original.splitlines() if 'await check(' in s]
    assert all(s in queued for s in original_checks)
    return queued
def isolated_harness(text):
    # Command-local closed loopback proxy for every non-loopback Chrome request;
    # no host/system proxy changes, user profile, or external DNS resolution.
    marker="['--headless=new',"
    flags="'--proxy-server=http://127.0.0.1:1','--proxy-bypass-list=127.0.0.1;localhost;[::1]','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1','--disable-quic',"
    assert text.count(marker)==1
    result=text.replace(marker,marker+flags)
    assert result.replace(flags,'')==text
    return result
def prepare():
    stopped()
    OUT.mkdir(parents=True,exist_ok=True)
    if (OUT/'native-inputs.json').exists():raise SystemExit('preserve existing native-inputs.json')
    receipt=OWN.parent/'U13/tests/features/gu_renderer/evidence/attempt4/native-snapshot.json'
    source=Path(os.environ.get('UI26_U13_NATIVE_SNAPSHOT',json.loads(receipt.read_text())['snapshot']))
    root=Path(tempfile.mkdtemp(prefix='u14-a2-native-',dir='/tmp'))
    shutil.copytree(source,root,dirs_exist_ok=True)
    # Overlay the explicit hash-bound U13a4 consumer and this owner's current producer.
    frozen=FIXED/'inputs'
    for rel in ['web/shared/genui-state.js','web/features/gu_renderer/feature.js']:
        shutil.copyfile(frozen/rel,root/rel)
    shutil.copytree(frozen/'web/shared/genui',root/'web/shared/genui',dirs_exist_ok=True)
    for rel in ['web/features/gu_actions/feature.js','web/features/gu_actions/actions.js']:
        shutil.copyfile(OWN/rel,root/rel)
    original=(source/'tests/integration/ui26/native-browser-check.mjs').read_text()
    assert 'spawnSync(' not in original, 'Git-free source inventory required'
    (OUT/'native-original.mjs').write_text(original)
    queued=queue_harness(original)
    # Every existing check expression is retained exactly, never weakened.
    original_checks=[s for s in original.splitlines() if 'await check(' in s]
    assert all(s in queued for s in original_checks)
    (OUT/'native-queue.mjs').write_text(queued)
    inventory={}
    for p in sorted(root.rglob('*')):
        if p.is_file():
            assert p.name!='browser-session-token','unexpected credential material in code snapshot'
            inventory[str(p.relative_to(root))]=sha(p)
    # Hash list excludes itself and mutable test harness. Both are tracked separately.
    (root/'snapshot-inventory.json').write_text(json.dumps(sorted(k for k in inventory if k not in {'snapshot-inventory.json','tests/integration/ui26/native-browser-check.mjs'})))
    inventory['snapshot-inventory.json']=sha(root/'snapshot-inventory.json')
    result={'root':str(root),'source_snapshot':str(source),'source_receipt_sha256':sha(receipt),
        'inputs':inventory,'original_harness_sha256':sha(OUT/'native-original.mjs'),
        'queue_harness_sha256':sha(OUT/'native-queue.mjs'),'original_assertions':len(original_checks),
        'consumer_sha256':sha(root/'web/features/gu_renderer/feature.js'),
        'producer_sha256':sha(root/'web/features/gu_actions/feature.js'),
        'boundary':'Real Core + imported native Session/AIAgent/U01/U13/U14, local synthetic model HTTP leaf; not final candidate'}
    (OUT/'native-inputs.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k!='inputs'},indent=2))
def run(mode,label):
    stopped();receipt=json.loads((OUT/'native-inputs.json').read_text());root=Path(receipt['root'])
    for rel,expected in receipt['inputs'].items():
        if rel=='tests/integration/ui26/native-browser-check.mjs':continue
        assert sha(root/rel)==expected,('source drift',rel)
    assert re.fullmatch(r'[a-z0-9-]+',label)
    evidence=OUT/('native-'+label)
    if evidence.exists():raise SystemExit('preserve existing evidence: '+str(evidence))
    original=OUT/'native-original.mjs'
    assert sha(original)==receipt['original_harness_sha256']
    harness=OUT/('native-'+label+'-isolated.mjs')
    text=original.read_text()
    if mode=='queue':
        text=queue_harness(text)
    with harness.open('x') as stream:stream.write(isolated_harness(text))
    shutil.copyfile(harness,root/'tests/integration/ui26/native-browser-check.mjs')
    env={k:os.environ[k] for k in ('PATH','LANG','LC_ALL','TZ','TMPDIR') if k in os.environ}
    for key in ('UI26_PYTHON','CHROME_BIN'):
        if key in os.environ:env[key]=os.environ[key]
    env.update(UI26_NATIVE_ROOT=str(root/'native'),UI26_EVIDENCE_DIR=str(evidence))
    cmd=['node','tests/integration/ui26/native-browser-check.mjs']
    with (OUT/('native-'+label+'.log')).open('x') as log:
        result=subprocess.run(cmd,cwd=root,env=env,stdout=log,stderr=subprocess.STDOUT)
    entry={'command':cmd,'cwd':str(root),'exit':result.returncode,'evidence':str(evidence),
        'harness_sha256':sha(harness),'inputs_manifest_sha256':sha(OUT/'native-inputs.json'),
        'network_confinement':'Chrome closed loopback proxy for non-loopback, DNS deny, QUIC off; unchanged loopback native fake-model host'}
    (OUT/('native-'+label+'-command.json')).write_text(json.dumps(entry,indent=2)+'\n')
    stopped();print(json.dumps(entry));raise SystemExit(result.returncode)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['prepare','original','queue']);p.add_argument('--label');a=p.parse_args()
    prepare() if a.mode=='prepare' else run(a.mode,a.label or a.mode)
