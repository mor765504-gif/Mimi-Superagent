"""Symlink-preserving frozen composition; exactly one explicit U13 product overlay."""
from pathlib import Path
import hashlib,json,shutil,sys
ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'tests/features/gu_renderer/evidence/attempt5'
SOURCE=ROOT/'.local/rc-a14-attachment-leaves'
DEST=OUT/'working-copy'
LEAF='web/features/gu_renderer/feature.js'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
if (Path.home()/'.control-plane/failover/STOP_REQUESTED').exists():raise RuntimeError('STOP_REQUESTED')
mode=sys.argv[1]
if mode=='prepare':
    assert (SOURCE/LEAF).read_bytes()==(ROOT/LEAF).read_bytes(),'own baseline differs from frozen U13'
    shutil.copytree(SOURCE,DEST,symlinks=True,ignore=shutil.ignore_patterns('__pycache__'))
    info={'kind':'PROVISIONAL working composition, NOT Git commit or unmodified I0 HEAD',
      'input':json.loads((ROOT/'.local/rc-a14-attachment-leaves.json').read_text()),
      'source':str(SOURCE),'candidate':str(DEST),'copy':'shutil.copytree(symlinks=True); exclude __pycache__ only',
      'overlay':{},'baseline_product_sha256':sha(SOURCE/LEAF)}
    (OUT/'feature.before.js').write_bytes((SOURCE/LEAF).read_bytes())
    # Only relevant leaves, not another whole-tree inventory.
    relevant=[LEAF,'web/features/target_role/feature.js','web/features/target_role/material-presentation.js',
      'web/features/attachments/feature.js','web/shared/chat/send.js','web/shared/chat/session.js','web/shared/chat/stream.js',
      'web/shared/genui-state.js','web/shared/genui/blocks.js','web/shared/genui/renderer.js',
      'web/features/gu_actions/feature.js','web/shell/runtime.js','web/shell/feature-registry.generated.js']
    info['baseline_relevant']={name:sha(DEST/name) for name in relevant}
    info['readonly_test_inputs']={str(p):sha(p) for p in [ROOT.parent/'U01/tests/features/target_role/material-presentation-run.py',ROOT.parent/'U01/tests/features/target_role/material-presentation-browser.mjs',ROOT.parent/'U09/tests/features/attachments/a6_host.py']}
    (OUT/'candidate.json').write_text(json.dumps(info,indent=2)+'\n')
elif mode=='overlay':
    info=json.loads((OUT/'candidate.json').read_text());assert not info['overlay']
    shutil.copyfile(ROOT/LEAF,DEST/LEAF)
    info['overlay']={LEAF:{'before':info['baseline_product_sha256'],'after':sha(DEST/LEAF)}}
    (OUT/'candidate.json').write_text(json.dumps(info,indent=2)+'\n')
else:raise ValueError(mode)
print(json.dumps({'status':'PASS','mode':mode,'candidate':str(DEST),'overlay':info['overlay']}))
