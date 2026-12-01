"""Focused meeting tests plus mandatory actual candidate text-browser proof."""
import json,os,subprocess,sys
from pathlib import Path
here=Path(__file__).resolve();repo=here.parents[4];frontend_root=str(here.parents[3])
if frontend_root not in sys.path:sys.path.insert(0,frontend_root)
py_path=os.environ.get('PYTHONPATH','')
if frontend_root not in [p for p in py_path.split(os.pathsep) if p]:os.environ['PYTHONPATH']=os.pathsep.join([frontend_root,py_path]) if py_path else frontend_root
sys.path.insert(0,str(repo/'frontend/tests/features/mcp_lifecycle'))
from fixture_support import output_directory
out=output_directory()
commands=[(['node','--test','--test-timeout=10000',str(here.with_name('frontend.test.mjs'))],20),([sys.executable,'-B','-m','unittest','discover','-s',str(here.parent),'-p','test_projection_meetings.py','-v'],10)]
for command,timeout in commands:subprocess.run(command,cwd=repo,check=True,timeout=timeout)
subprocess.run([sys.executable,'-B',str(here.with_name('join_fixture.py'))],cwd=repo,env=dict(os.environ,MCP_OUT=str(out/'browser')),check=True,timeout=130)
proof=json.loads((out/'browser/result.json').read_text());assert proof['status']=='PASS'
summary={'status':'PASS','tasks':proof['final']['tasks'],'intents':proof['final']['intents'],'durable_minutes':proof['generated']['minutes'],'receipt_created':proof['receipt']['status']=='created','idb_live':proof['idb']['live'],'watch_count':proof['final']['watches'],'source_unchanged_during_run':json.loads((out/'browser/source-state.json').read_text())['unchanged_during_run'],'native_generator':'synthetic','audio_host':'unconfigured'}
(out/'summary.json').write_text(json.dumps(summary,indent=2)+'\n');print('PASS focused meeting checks and actual candidate text join')
