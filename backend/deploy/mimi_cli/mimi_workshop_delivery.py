"""Authorized local bare-Git CAS delivery of a native accepted candidate."""
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
from contextlib import closing

from mimi_orchestration.contracts import stable_id
from server.shared.workshop_control import WorkshopError


class NativeDelivery:
    def __init__(self, workshop, target=None, materials=None, github=None):
        from engineering.parallel_control.ui26_workshop_deliver import DeliveryMaterials, GithubMonitor
        if materials is not None and not isinstance(materials,DeliveryMaterials): raise ValueError('real_delivery_materials_required')
        if github is not None and not isinstance(github,GithubMonitor): raise ValueError('real_github_monitor_required')
        self.workshop=workshop; self.target=None; self.ref=None; self.materials=materials; self.github=github
        if target is not None:
            if set(target)!={'git_dir','target_ref'}: raise ValueError('delivery_target_invalid')
            path=Path(target['git_dir']).expanduser()
            if not path.is_absolute() or not path.is_dir() or path.resolve().stat().st_uid!=os.getuid(): raise ValueError('owned_bare_target_required')
            self.target=path.resolve(); self.ref=target['target_ref']
            if not isinstance(self.ref,str) or not self.ref.startswith('refs/heads/') or self._git('check-ref-format',self.ref).returncode:
                raise ValueError('delivery_ref_invalid')
            if self._git('rev-parse','--is-bare-repository').stdout.strip()!=b'true': raise ValueError('bare_target_required')
        with closing(sqlite3.connect(workshop.journal_path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS native_deliveries (id TEXT PRIMARY KEY, request TEXT NOT NULL, body TEXT NOT NULL)')

    def _git(self,*args,input=None):
        env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
        env.update(GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL=os.devnull,GIT_OPTIONAL_LOCKS='0')
        return subprocess.run(['git','-c','core.hooksPath='+os.devnull,'--git-dir',str(self.target),*args],
                              input=input,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15,check=False,env=env)

    def _ref(self, ref):
        r=self._git('rev-parse','--verify','--quiet',ref+'^{commit}')
        if r.returncode==1: return None
        value=r.stdout.decode('ascii','replace').strip()
        if r.returncode or not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})',value): raise WorkshopError(503,'TARGET_UNREADABLE','Target readback unavailable')
        return value

    def _target_identity(self):
        info=self.target.stat()
        return [str(self.target),info.st_dev,info.st_ino,self.ref]

    def _reconcile(self, payload, identity):
        if self.target is None: raise WorkshopError(503,'TARGET_UNCONFIGURED','Delivery target is not configured')
        run_id=payload.get('run_id')
        if not isinstance(run_id,str) or not run_id: raise WorkshopError(400,'RUN_ID_REQUIRED','Run id required')
        opid=stable_id('native-delivery',list(self.workshop.scope),run_id)
        request=json.dumps({k:payload.get(k) for k in ('task_id','request_key','run_id','op_id','target_ref','action_ref','expected_target_version')},sort_keys=True)
        with closing(sqlite3.connect(self.workshop.journal_path)) as db:
            row=db.execute('SELECT request,body FROM native_deliveries WHERE id=?',(opid,)).fetchone()
        if row is None: return dict(state='NOT_STARTED',delivered=False,run_id=run_id,reason='no_durable_intent')
        if row[0]!=request: raise WorkshopError(409,'REQUEST_CONFLICT','Delivery request changed')
        saved=json.loads(row[1])
        if saved.get('target_identity')!=self._target_identity(): raise WorkshopError(409,'TARGET_BINDING_CHANGED','Target configuration changed')
        _,tasks,attempts,_,results=self.workshop._read(identity)
        task=tasks.get(saved['task_id'])
        if not task or saved['attempt_id'] not in attempts or not any(r.get('result_id')==saved['result_id'] and r.get('attempt_id')==saved['attempt_id'] for r in results):
            raise WorkshopError(403,'DELIVERY_FORBIDDEN','Current authority cannot read the original task and result')
        if payload.get('session_id') is not None:
            desc=self.workshop.profiles.services[self.workshop.scope].validate_operation(self.workshop.profiles.ports[self.workshop.scope],task['ui26_turn_ref']['operation_id'])
            if payload['session_id']!=desc['effective_native_sid']: raise WorkshopError(403,'DELIVERY_FORBIDDEN','Session differs')
        observed=self._ref(self.ref); proof=self._ref(saved['marker'])
        success=saved['state']!='FAILED' and proof==saved['desired'] and observed==saved['desired']
        return dict(task_id=saved['task_id'],run_id=run_id,op_id=run_id,request_key=run_id,
            target_ref=self.ref,action_ref='local-bare-git-cas',expected_target_version=saved['target_before'],
            expected_version=saved['target_before'],desired_version=saved['desired'],observed_version=observed,
            state='SUCCEEDED' if success else 'FAILED' if saved['state']=='FAILED' else 'UNKNOWN',delivered=success,
            result_refs=[saved['marker']] if success else [],reason=None if success else 'readback_not_confirmed')

    def _candidate(self, payload, identity):
        acceptance=getattr(self.workshop,'acceptance',None)
        if acceptance is None: raise WorkshopError(503,'ACCEPTANCE_UNCONFIGURED','Acceptance is not configured')
        view=acceptance.call('workshop_accept.current',{'task_id':payload.get('task_id')},identity)
        if not view['accepted'] or view.get('acceptance_mode')!='git-head': raise WorkshopError(409,'CANDIDATE_NOT_ACCEPTED','Current Git candidate is not accepted')
        _,tasks,attempts,events,results=self.workshop._read(identity)
        task=tasks[view['task_id']]; result=self.workshop._result(task,attempts[view['attempt_id']],results,events)
        service=self.workshop.profiles.services[self.workshop.scope]; port=self.workshop.profiles.ports[self.workshop.scope]
        descriptor=service.validate_operation(port,task['ui26_turn_ref']['operation_id'])
        if payload.get('session_id') is not None:
            if payload['session_id'] != descriptor['effective_native_sid']:
                raise WorkshopError(403,'DELIVERY_FORBIDDEN','Session does not match current task authority')
        return view,result,descriptor['effective_native_sid']

    def call(self, operation, payload, identity):
        if operation=='delivery.reconcile':
            return self._reconcile(payload,identity)
        if operation=='delivery.resolve_artifact':
            _,tasks,attempts,events,results=self.workshop._read(identity)
            matches=[r for r in results if r.get('result_ref')==payload.get('output_ref')]
            if len(matches)!=1: raise WorkshopError(404,'ARTIFACT_NOT_FOUND','Authorized native result unavailable')
            item={'output_ref':matches[0]['result_ref']}
            if self.materials is not None:
                view,result,sid=self._candidate({'task_id':matches[0]['task_id']},identity)
                run_id=stable_id('native-delivery-run',list(self.workshop.scope),view['task_id'],view['attempt_id'],view['combined_sha'],result['result_id'])
                entries=self.materials.call('lookup',{'run_id':run_id,'session_id':sid},identity).get('items',[])
                found=[e for e in entries if e.get('output_ref')==item['output_ref']]
                if len(found)!=1: raise WorkshopError(404,'ARTIFACT_NOT_FOUND','Registered material unavailable')
                item=found[0]
            return {'task_id':matches[0]['task_id'],'item':item}
        view,result,session_id=self._candidate(payload,identity)
        items=[{'output_ref':result['result_ref'],'result_id':result['result_id'],'verification':result['verification']}]
        run_id=stable_id('native-delivery-run',list(self.workshop.scope),view['task_id'],view['attempt_id'],view['combined_sha'],result['result_id'])
        material_payload={'run_id':run_id,'session_id':session_id}
        if self.materials is not None:
            items=self.materials.call('lookup',material_payload,identity).get('items',[])
            if any(item.get('output_ref')!=result['result_ref'] for item in items):
                raise WorkshopError(403,'ARTIFACT_NOT_IN_DELIVERY','Material is not bound to current native result')
        if operation=='delivery.artifacts': return {'items':items}
        if operation=='delivery.runs': return {'run_id':run_id,'output_refs':[result['result_ref']],'evidence':view['evidence']}
        if operation=='delivery.preview' and payload.get('material_ref') is not None:
            if self.materials is None or payload['material_ref'] not in [item.get('material_ref') for item in items]:
                raise WorkshopError(403,'ARTIFACT_NOT_IN_DELIVERY','No authorized material preview is bound')
            return self.materials.call('original',dict(material_payload,material_ref=payload['material_ref']),identity)
        if operation.startswith('delivery.github_'):
            if self.github is None: raise WorkshopError(503,'GITHUB_MONITOR_UNCONFIGURED','GitHub monitoring is not configured')
            return self.github('refresh' if operation.endswith('refresh') else 'status',identity)
        if self.target is None:
            if operation=='delivery.preview': return dict(configured=False,task_id=view['task_id'],candidate_sha=view['combined_sha'],items=items,reason='TARGET_UNCONFIGURED')
            raise WorkshopError(503,'TARGET_UNCONFIGURED','Delivery target is not configured')
        target=self._ref(self.ref)
        common=dict(task_id=view['task_id'],run_id=run_id,op_id=run_id,request_key=run_id,target_ref=self.ref,
                    action_ref='local-bare-git-cas',expected_target_version=target,expected_version=target,
                    desired_version=view['combined_sha'],observed_version=target,output_refs=[result['result_ref']],
                    configured=True,delivered=False)
        if operation in ('delivery.describe','delivery.preview'):
            return dict(common,state='READY',candidate_sha=view['combined_sha'],file_manifest_sha=view['file_manifest_sha'],
                        impact={'operation':'compare_and_swap_ref','target':self.ref},items=items)
        expected={k:common[k] for k in ('request_key','run_id','op_id','target_ref','action_ref')}
        if any(payload.get(k)!=v for k,v in expected.items()) or not isinstance(payload.get('expected_target_version'),str):
            raise WorkshopError(409,'DELIVERY_BINDING_MISMATCH','Delivery request does not match host binding')
        opid=stable_id('native-delivery',list(self.workshop.scope),run_id)
        request=json.dumps({k:payload.get(k) for k in ('task_id','request_key','run_id','op_id','target_ref','action_ref','expected_target_version')},sort_keys=True)
        with closing(sqlite3.connect(self.workshop.journal_path,timeout=10)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT request,body FROM native_deliveries WHERE id=?',(opid,)).fetchone()
            if row:
                if row[0]!=request: raise WorkshopError(409,'REQUEST_CONFLICT','Delivery request changed')
                saved=json.loads(row[1]); db.commit()
            elif operation=='delivery.reconcile':
                return dict(common,state='NOT_STARTED',reason='no_durable_intent')
            else:
                if target != payload['expected_target_version']: raise WorkshopError(409,'TARGET_CHANGED','Target changed')
                if target != view['base_sha']: raise WorkshopError(409,'TARGET_BASE_MISMATCH','Target does not match accepted base')
                if self._git('cat-file','-e',view['combined_sha']+'^{commit}').returncode:
                    raise WorkshopError(409,'CANDIDATE_NOT_ON_TARGET','Accepted commit is absent from target')
                marker='refs/mimi-delivery/'+opid+'-'+secrets.token_hex(16)
                saved=dict(state='DISPATCHING',target_before=target,desired=view['combined_sha'],marker=marker,
                           target_identity=self._target_identity(),task_id=view['task_id'],attempt_id=view['attempt_id'],result_id=result['result_id'])
                db.execute('INSERT INTO native_deliveries VALUES (?,?,?)',(opid,request,json.dumps(saved))); db.commit()
                # Recheck current C1, acceptance, result, source and target at effect boundary.
                fresh_view,fresh_result,_=self._candidate(payload,identity)
                if (fresh_view['combined_sha']!=view['combined_sha'] or fresh_view['attempt_id']!=view['attempt_id']
                        or fresh_result!=result): raise WorkshopError(409,'CANDIDATE_CHANGED','Candidate or result changed')
                if self._ref(self.ref)!=target: raise WorkshopError(409,'TARGET_CHANGED','Target changed')
                script=('start\nupdate '+self.ref+' '+view['combined_sha']+' '+target+'\ncreate '+marker+' '+view['combined_sha']+'\nprepare\ncommit\n').encode()
                try:
                    applied=self._git('update-ref','--stdin',input=script)
                    saved['state']='APPLIED' if applied.returncode==0 else 'FAILED'
                except (OSError,subprocess.TimeoutExpired): saved['state']='UNKNOWN'
                db.execute('UPDATE native_deliveries SET body=? WHERE id=?',(json.dumps(saved),opid)); db.commit()
            if saved.get('target_identity')!=self._target_identity(): raise WorkshopError(409,'TARGET_BINDING_CHANGED','Target configuration changed')
            _,authorized,_,_,_=self.workshop._read(identity)
            if view['task_id'] not in authorized: raise WorkshopError(403,'DELIVERY_FORBIDDEN','Task authority was revoked')
            observed=self._ref(self.ref); proof=self._ref(saved['marker'])
            success=saved['state']!='FAILED' and proof==saved['desired'] and observed==saved['desired']
            return dict(common,state='SUCCEEDED' if success else 'FAILED' if saved['state']=='FAILED' else 'UNKNOWN',delivered=success,observed_version=observed,
                        expected_target_version=saved['target_before'],expected_version=saved['target_before'],
                        result_refs=[saved['marker']] if success else [],reason=None if success else 'readback_not_confirmed')
