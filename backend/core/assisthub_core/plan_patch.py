"""Minimal identity-preserving patch; CAS writes require the Store transaction."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from . import day_plans, planner_state

FIELDS = ('task_id','plan_date','minutes','status')


def diff_plan(existing, candidate, basis_hash):
    remaining = {p['plan_id']:dict(p) for p in existing}
    inserts, updates = [], []
    # Exact IDs (retained locks/history) and exact business identities first.
    pending=[]
    for entry in sorted(candidate,key=lambda p:(p.get('plan_id') not in remaining, p['plan_date'],p['task_id'],p.get('plan_id',''))):
        entry=dict(entry)
        match=entry.get('plan_id')
        if match not in remaining:
            match=next((key for key,p in remaining.items()
                        if (p['task_id'],p['plan_date'])==(entry['task_id'],entry['plan_date'])),None)
        if match is None:
            pending.append(entry)
            continue
        old=remaining.pop(match)
        if any(old[k]!=entry[k] for k in FIELDS):
            updates.append(dict(entry,plan_id=match))
    # Reuse an existing task assignment ID for necessary cross-day movement.
    for entry in pending:
        match=next((key for key,p in remaining.items() if p['task_id']==entry['task_id']
                    and p['status']=='planned'),None)
        if match:
            remaining.pop(match)
            updates.append(dict(entry,plan_id=match))
        else:
            inserts.append(entry)
    retirements=sorted(remaining)
    return {'basis_hash':basis_hash,'inserts':inserts,'updates':updates,'retirements':retirements,
            'unplaced':[], 'change_reasons':(['assignment_changed'] if inserts or updates or retirements else [])}


def apply_plan_patch(conn, patch, now):
    """Re-read and compare inside an existing transaction, before the first write.

    Patch is an internal host-computed value; never accept it as model/tool args.
    This function neither begins nor commits the transaction.
    """
    if not conn.in_transaction:
        raise ValueError('apply_plan_patch requires existing Store transaction')
    stamp=now.astimezone(timezone.utc).isoformat()
    if not (datetime.fromisoformat(patch['evaluated_at']) <= now < datetime.fromisoformat(patch['valid_until'])):
        return {'applied':False,'reason':'stale_time'}
    current=planner_state.read_snapshot_basis(conn,patch['policy'],patch['horizon_days'])
    if planner_state.snapshot_fingerprint(current)!=patch['basis_hash']:
        return {'applied':False,'reason':'stale_basis'}
    previous=current['previous']
    if patch.get('noop'):
        return {'applied':False,'reason':'no_change','plan_run_id':previous['plan_run_id'] if previous else None,
                'blocks_made':0,'day_plans_made':0,'superseded_blocks':0,'superseded_day_plans':0,
                'changed_locked_days':[], 'lock_conflicts':patch.get('lock_conflicts',[]), 'unplaced':patch['unplaced'],'deferred':patch['deferred'],
                'horizon_end':patch['horizon_end']}
    run_id=uuid.uuid4().hex
    for entry in patch['inserts']:
        day_plans.insert(conn,entry['task_id'],entry['plan_date'],entry['minutes'],entry['status'],run_id,now)
    for entry in patch['updates']:
        conn.execute('UPDATE day_plans SET task_id=?,plan_date=?,minutes=?,status=?,plan_run_id=?,updated_at=? '
                     'WHERE plan_id=?',tuple(entry[k] for k in FIELDS)+(run_id,stamp,entry['plan_id']))
    for plan_id in patch['retirements']:
        conn.execute("UPDATE day_plans SET status='moved',updated_at=? WHERE plan_id=?",(stamp,plan_id))
    for event_id in patch['legacy_retirements']:
        conn.execute("DELETE FROM events WHERE event_id=? AND kind='WORK_BLOCK' AND status='planned' "
                     "AND source='planner'",(event_id,))
    post=planner_state.read_snapshot_basis(conn,patch['policy'],patch['horizon_days'])
    metadata=dict(patch['run_policy'],planner_basis_hash=planner_state.snapshot_fingerprint(post),
                  valid_until=patch['valid_until'],next_time_trigger=patch['next_time_trigger'],
                  deferred=patch['deferred'])
    conn.execute('INSERT INTO plan_runs (plan_run_id,started_at,horizon_start,horizon_end,blocks_made,'
                 'unplaced_json,policy_json) VALUES (?,?,?,?,0,?,?)',
                 (run_id,stamp,stamp,patch['horizon_end'],json.dumps(patch['unplaced'],ensure_ascii=False),
                  json.dumps(metadata,ensure_ascii=False)))
    return {'applied':True,'reason':None,'plan_run_id':run_id,'blocks_made':0,
            'day_plans_made':len(patch['inserts']),'day_plans_updated':len(patch['updates']),
            'superseded_blocks':len(patch['legacy_retirements']),'superseded_day_plans':len(patch['retirements']),
            'changed_locked_days':patch['changed_locked_days'],'lock_conflicts':patch['lock_conflicts'],
            'unplaced':patch['unplaced'],
            'deferred':patch['deferred'],'horizon_end':patch['horizon_end']}
