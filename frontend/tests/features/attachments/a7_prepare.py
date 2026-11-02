"""Build a labeled working candidate from C0's immutable archive, without Git."""
from pathlib import Path
import hashlib,json,os,shutil
ROOT=Path(__file__).resolve().parents[3]
SOURCE=ROOT/'.local/rc-a13-source'
DEST=ROOT/'.local/u09-a7-working-candidate-v3'
LEAF='web/features/attachments/feature.js'
def tree(root):
    result={}
    for path in sorted(root.rglob('*')):
        if '__pycache__' in path.parts:continue
        name=str(path.relative_to(root))
        if path.is_symlink():result[name]={'symlink':os.readlink(path)}
        elif path.is_file():result[name]={'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
    return result
if __name__=='__main__':
    if (Path.home()/'.control-plane/failover/STOP_REQUESTED').exists():raise RuntimeError('STOP_REQUESTED')
    before=tree(SOURCE)
    # Preserve archive symlinks verbatim, including intentionally dangling VPS links.
    shutil.copytree(SOURCE,DEST,symlinks=True,ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copyfile(ROOT/LEAF,DEST/LEAF)
    after=tree(DEST)
    assert before.keys()==after.keys()
    assert [p for p in before if before[p]!=after[p]]==[LEAF]
    assert tree(SOURCE)==before
    manifest={'kind':'WORKING_CANDIDATE; C0 archive plus one U09 leaf; not unmodified 51203',
        'input':json.loads((ROOT/'.local/rc-a13-source.json').read_text()),'path':str(DEST),
        'overlay':{LEAF:{'before':before[LEAF],'after':after[LEAF]}},'input_files':before,'working_files':after}
    out=ROOT/'tests/features/attachments/evidence/attempt7/working-candidate.json'
    out.write_text(json.dumps(manifest,indent=2)+'\n')
    print(json.dumps({'status':'PASS','files_and_symlinks':len(before),'changed':[LEAF],'manifest':str(out)}))
