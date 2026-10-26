"""Immutable C0 composition plus declared U01 presentation leaves only."""
from pathlib import Path
import hashlib,json,os,shutil,sys
ROOT=Path(__file__).resolve().parents[3]
SOURCE=ROOT/'.local/rc-a14-u09a7'
LEAVES=['web/features/target_role/feature.js','web/features/target_role/material-presentation.js']
def tree(root):
    rows={}
    for p in sorted(root.rglob('*')):
        if '__pycache__' in p.parts:continue
        name=str(p.relative_to(root))
        if p.is_symlink():rows[name]={'symlink':os.readlink(p)}
        elif p.is_file():rows[name]={'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
    return rows
if __name__=='__main__':
    if (Path.home()/'.control-plane/failover/STOP_REQUESTED').exists():raise RuntimeError('STOP_REQUESTED')
    label=sys.argv[1];dest=ROOT/'.local'/('u01-material-'+label)
    before=tree(SOURCE)
    shutil.copytree(SOURCE,dest,symlinks=True,ignore=shutil.ignore_patterns('__pycache__'))
    if label!='red':
        for leaf in LEAVES:shutil.copyfile(ROOT/leaf,dest/leaf)
    after=tree(dest)
    changed=[p for p in sorted(before.keys()|after.keys()) if before.get(p)!=after.get(p)]
    assert changed==([] if label=='red' else LEAVES),changed
    assert tree(SOURCE)==before
    report={'kind':'PROVISIONAL C0 composition plus declared U01 leaves; NOT unmodified I0 SHA',
      'input':json.loads((ROOT/'.local/rc-a14-u09a7.json').read_text()),'candidate':str(dest),
      'overlay':{p:{'before':before.get(p),'after':after[p]} for p in changed},
      'input_files':before,'working_files':after}
    out=ROOT/'tests/features/target_role/evidence/material-presentation'/('candidate-'+label+'.json')
    out.write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps({'status':'PASS','files':len(after),'changed':changed,'manifest':str(out)}))
