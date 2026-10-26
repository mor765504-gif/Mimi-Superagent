"""Controlled negative: exact native pin without U22 call-site installation."""
from pathlib import Path
import subprocess,sys,tempfile,os,json
LAB=Path(__file__).resolve().parents[4]
BACKEND=LAB/'.local/backend'
source=(BACKEND/'tests/ui26/routines_guard/test_native_hooks.py').read_text()
source=source.replace("BACKEND = Path(__file__).resolve().parents[3]",'BACKEND = Path('+repr(str(BACKEND))+')')
source=source.replace('        hooks.patch_native(cls.source, apply=True)','        # Exact upstream caller: no U22 hook installation.')
with tempfile.TemporaryDirectory(prefix='u22-unwired-negative-') as temp:
 path=Path(temp)/'test_unwired.py';path.write_text(source)
 command=[sys.executable,'-m','unittest','discover','-s',temp,'-p','test_unwired.py','-k','test_native_lifecycle_result_failure_replay_restart_tick','-v']
 reply=subprocess.run(command,capture_output=True,text=True,timeout=30,
    env={'PATH':os.environ['PATH'],'PYTHONDONTWRITEBYTECODE':'1',
         'PYTHONPATH':str(Path(__file__).parent/'deps')})
 out=Path(__file__).parent
 (out/'unwired-negative.log').write_text(reply.stdout+reply.stderr)
 (out/'unwired-negative.json').write_text(json.dumps({'command':command,'exit':reply.returncode,
    'input':'exact pinned Hermes without U22 patches; same Core candidate; real native worker body',
    'expected':'native execution completed, projection missing at assertion run_count == 1'},indent=2)+'\n')
 print(reply.stderr[-1800:]);raise SystemExit(reply.returncode)
