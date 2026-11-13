"""Publish bounded synthetic summaries/screenshots only, never raw logs/config/session stores."""
import hashlib,json,shutil,sys
from pathlib import Path
source,dest=map(Path,sys.argv[1:3]);dest.mkdir(parents=True,exist_ok=True)
def read(path):
 try:
  if path.stat().st_size>4*1024*1024:return {}
  return json.loads(path.read_text())
 except (OSError,ValueError):return {}
summary={}
for case in ('join','conversation'):
 folder=source/case;result=read(folder/'result.json');home=read(folder/'home.json') or read(folder/'cold-home-metrics.json');receipts=read(folder/'global-receipts.json');business=read(folder/'business-readback.json');resources=home.get('resources',[])
 summary[case]={'fixture_exit_code':read(source/(case+'-exit.json')).get('exit_code'),'completed_result':bool(result),'browser_assertion_status':result.get('status'),'mounted':home.get('mounted',[]),'js_decoded_bytes':sum(x.get('bytes',0) for x in resources if x.get('name','').endswith('.js')),'group_operation_states':[x.get('state') for x in business.get('dispatch_receipts',[])],'synthetic_send_count':len(business.get('posts',[])),'approval_receipt_present':bool(receipts.get('approvalReceipt',{}).get('receipt')),'notification_delivered':any(x.get('delivered') for x in receipts.get('delivered',{}).get('items',[])),'mcp_task_count':receipts.get('mcp',{}).get('task_count')}
 for name in ('cold-home.png','desktop-home.png','desktop-finance.png','failure.png'):
  p=folder/name
  if p.is_file() and not p.is_symlink() and p.stat().st_size<=2*1024*1024:shutil.copyfile(p,dest/(case+'-'+name))
# Meeting fixture emits only a bounded public summary; never forward arbitrary fields.
meeting=read(source/'meetings/summary.json')
meeting_summary={'fixture_exit_code':read(source/'meetings-exit.json').get('exit_code'),
                 'completed_result':bool(meeting),
                 'browser_assertion_status':meeting.get('status') if meeting.get('status') in ('PASS','FAIL') else None}
for key in ('tasks','intents','durable_minutes','idb_live','watch_count'):
 value=meeting.get(key);meeting_summary[key]=value if type(value) is int and value>=0 else None
for key in ('receipt_created','source_unchanged_during_run'):
 value=meeting.get(key);meeting_summary[key]=value if type(value) is bool else None
summary['meetings']=meeting_summary
(dest/'synthetic-summary.json').write_text(json.dumps(summary,indent=2)+'\n')
# Relative names + digests describe the uncommitted tested checkout without private configuration.
repo=Path(__file__).resolve().parents[4]
paths=[repo/'frontend/web/shell/runtime.js',repo/'frontend/web/shell/main.js',repo/'frontend/web/features/target_role/feature.js',repo/'frontend/web/features/groups/feature.js',repo/'backend/core/assisthub_core/server.py',repo/'backend/core/assisthub_core/tools/authority.py',repo/'backend/deploy/mimi_cli/enterprise_service.py']
paths += [repo/'backend/core/tests'/name for name in ('test_invocation_authority.py','test_finance_operation_authority.py','test_authority_closure.py')]
paths+=list((repo/'frontend/tests/features/meeting_authority').glob('*.py'))+list((repo/'frontend/tests/features/meeting_authority').glob('*.mjs'))
paths+=list((repo/'frontend/tests/features/mcp_lifecycle').glob('*.py'))+list((repo/'frontend/tests/features/mcp_lifecycle').glob('*.mjs'))
(dest/'source-digests.json').write_text(json.dumps({str(p.relative_to(repo)):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths if p.is_file()},indent=2)+'\n')
