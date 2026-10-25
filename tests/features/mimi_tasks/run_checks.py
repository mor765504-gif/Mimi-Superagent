"""Bounded local checks and durable command/exit evidence. No network/Git."""
import json
import os
import subprocess
from pathlib import Path

ROOT=Path(__file__).resolve().parents[3]
OUT=ROOT/'tests/features/mimi_tasks/evidence'
OUT.mkdir(parents=True,exist_ok=True)
checks=[
 ('core-new',['python3.11','-m','unittest','discover','-s','.local/backend/core/tests','-p','test_ui26_mimi_tasks.py']),
 ('adapter',['python3.11','-m','unittest','discover','-s','tests/features/mimi_tasks','-p','test_*.py']),
 ('client',['node','--test','tests/features/mimi_tasks/client.test.mjs']),
 ('affected-existing',['python3.11','-m','unittest','test_tasks','test_waiting',
   'test_day_plans.DayPlanAcceptanceTest.test_task_completion_marks_remaining_day_plans_done',
   'test_day_plans.LockedExceptionTest.test_completion_and_move_refusals_do_not_change_other_rows',
   'tests.test_subscription_reminders.Reminders.test_pause_and_cancel_have_version_and_idempotency_checks',
   'tests.test_subscription_reminders.Reminders.test_pause_then_resume_projects_once_and_send_receipt']),
]
env=dict(os.environ,PYTHONPATH=os.pathsep.join(str(ROOT/p) for p in ('.local/backend/core','.local/backend','.local/backend/core/tests')))
results=[]
for name,command in checks:
 if os.environ.get('U04_CHECK_ONLY') and name != os.environ['U04_CHECK_ONLY']:
  continue
 result=subprocess.run(command,cwd=ROOT,env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
 output=OUT/(name+'.log');output.write_text(result.stdout)
 results.append({'status':'PASS' if result.returncode==0 else 'FAIL','stage':name,'command':command,'cwd':str(ROOT),
                 'exit_status':result.returncode,'evidence':str(output.relative_to(ROOT))})
 print(name,result.returncode,flush=True)
record=OUT/'commands.json'
if os.environ.get('U04_CHECK_ONLY') and record.exists():
 old=json.loads(record.read_text()); results=[row for row in old if row['stage']!=os.environ['U04_CHECK_ONLY']]+results
record.write_text(json.dumps(results,indent=2))
raise SystemExit(any(row['exit_status'] for row in results))
