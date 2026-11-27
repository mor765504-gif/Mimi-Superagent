"""Authorized local bare-Git CAS delivery of a native accepted candidate."""
import base64
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import sqlite3
import subprocess
from contextlib import closing

from mimi_orchestration.contracts import stable_id
from server.shared.workshop_control import WorkshopError

_MISSING_ERROR_CODES = frozenset({
    'upload_not_found',
    'original_not_available',
    'artifact_original_unavailable',
    'artifact_file_missing',
    'file_missing',
})
_INTEGRITY_ERROR_CODES = frozenset({
    'original_integrity_failed',
    'artifact_original_binding_changed',
    'artifact_sha256_mismatch',
})


def _check_allowed_sessions(identity, session_id):
    if isinstance(identity, dict) and identity.get('allowed_sessions') is not None:
        allowed = identity['allowed_sessions']
        if isinstance(allowed, (list, tuple, set, frozenset)):
            if (len(allowed) > 0 or not identity.get('profile')) and session_id not in allowed:
                raise WorkshopError(403, 'DELIVERY_FORBIDDEN', 'Session is not in allowed_sessions')


def _translate_material_error(exc):
    if isinstance(exc, WorkshopError):
        raise exc
    if isinstance(exc, FileNotFoundError):
        raise WorkshopError(404, 'ARTIFACT_FILE_MISSING', 'Artifact original file is missing') from exc
    code = str(getattr(exc, 'code', '') or '').strip()
    lower = code.lower()
    if lower in _MISSING_ERROR_CODES:
        raise WorkshopError(404, 'ARTIFACT_FILE_MISSING', 'Artifact original file is missing') from exc
    if lower in _INTEGRITY_ERROR_CODES:
        raise WorkshopError(409, 'ARTIFACT_SHA256_MISMATCH', 'Artifact content SHA-256 verification failed') from exc
    status = getattr(exc, 'status', None)
    if isinstance(status, int) and code:
        raise WorkshopError(status, code.upper(), str(exc)) from exc
    raise exc


def _verify_original_payload(original, expected_ref):
    if not isinstance(original, dict):
        raise WorkshopError(404, 'ARTIFACT_FILE_MISSING', 'Artifact original content is unavailable')
    if isinstance(original.get('content_base64'), str):
        try:
            raw = base64.b64decode(original['content_base64'], validate=True)
        except Exception as exc:
            raise WorkshopError(409, 'ARTIFACT_SHA256_MISMATCH', 'Artifact base64 payload is corrupt') from exc
    elif isinstance(original.get('content'), str):
        raw = original['content'].encode('utf-8')
    elif isinstance(original.get('text'), str):
        raw = original['text'].encode('utf-8')
    else:
        raise WorkshopError(404, 'ARTIFACT_FILE_MISSING', 'Artifact original content is unavailable')
    expected_bytes = original.get('bytes')
    if expected_bytes is None and isinstance(expected_ref, dict):
        expected_bytes = expected_ref.get('bytes')
    if expected_bytes is not None and len(raw) != int(expected_bytes):
        raise WorkshopError(409, 'ARTIFACT_SHA256_MISMATCH', 'Artifact byte length mismatch')
    computed = hashlib.sha256(raw).hexdigest()
    declared = (expected_ref.get('sha256') if isinstance(expected_ref, dict) else None) or original.get('sha256')
    if isinstance(declared, str) and declared.strip():
        norm = declared.strip().lower().removeprefix('sha256:')
        if not re.fullmatch(r'[0-9a-f]{64}', norm) or computed != norm:
            raise WorkshopError(409, 'ARTIFACT_SHA256_MISMATCH', 'Artifact content SHA-256 verification failed')
    return {**original, 'bytes': len(raw), 'sha256': computed}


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
        desc=self.workshop.profiles.services[self.workshop.scope].validate_operation(self.workshop.profiles.ports[self.workshop.scope],task['ui26_turn_ref']['operation_id'])
        _check_allowed_sessions(identity,desc['effective_native_sid'])
        if payload.get('session_id') is not None:
            if payload['session_id']!=desc['effective_native_sid']: raise WorkshopError(403,'DELIVERY_FORBIDDEN','Session differs')
        observed=self._ref(self.ref); proof=self._ref(saved['marker'])
        success=saved['state']!='FAILED' and proof==saved['desired'] and observed==saved['desired']
        return dict(task_id=saved['task_id'],run_id=run_id,op_id=run_id,request_key=run_id,
            target_ref=self.ref,action_ref='local-bare-git-cas',expected_target_version=saved['target_before'],
            expected_version=saved['target_before'],desired_version=saved['desired'],observed_version=observed,
            state='SUCCEEDED' if success else 'FAILED' if saved['state']=='FAILED' else 'UNKNOWN',delivered=success,
            result_refs=[saved['marker']] if success else [],reason=None if success else 'readback_not_confirmed')

    def _check_missing_acceptance_inputs(self, acceptance):
        root = getattr(acceptance, 'root', None)
        inputs = getattr(acceptance, 'inputs', None)
        if not isinstance(root, Path) or not isinstance(inputs, list):
            return
        for rel in inputs:
            target = root / rel
            if not target.exists() and not target.is_symlink():
                raise WorkshopError(404, 'ARTIFACT_FILE_MISSING', f'Accepted artifact file is missing: {rel}')

    def _workspace_artifacts(self, view, result):
        acceptance = getattr(self.workshop, 'acceptance', None)
        root = getattr(acceptance, 'root', None)
        inputs = getattr(acceptance, 'inputs', None)
        head = view.get('combined_sha')
        if not isinstance(root, Path) or not isinstance(inputs, list) or not isinstance(head, str) or not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', head):
            return None
        env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
        env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_OPTIONAL_LOCKS='0')
        discovered = []
        for rel_input in inputs:
            candidate_path = root / rel_input
            if not candidate_path.exists():
                raise WorkshopError(404, 'ARTIFACT_FILE_MISSING', f'Accepted artifact file is missing: {rel_input}')
            if candidate_path.is_file():
                discovered.append(candidate_path)
            elif candidate_path.is_dir():
                for dirpath, dirnames, filenames in os.walk(candidate_path, topdown=True, followlinks=False):
                    dirnames[:] = sorted(d for d in dirnames if d != '.git')
                    discovered.extend(Path(dirpath) / fn for fn in sorted(filenames))
        items = []
        for idx, file_path in enumerate(discovered):
            if file_path.is_symlink() or not file_path.is_file() or root not in file_path.resolve().parents:
                raise WorkshopError(404, 'ARTIFACT_FILE_MISSING', 'Accepted artifact file is invalid or missing')
            rel = file_path.relative_to(root).as_posix()
            blob_proc = subprocess.run(
                ['git', '-C', str(root), 'show', f'{head}:{rel}'],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=10, check=False, env=env,
            )
            if blob_proc.returncode != 0:
                raise WorkshopError(404, 'ARTIFACT_FILE_MISSING', f'Committed artifact blob unavailable: {rel}')
            expected_sha = hashlib.sha256(blob_proc.stdout).hexdigest()
            disk_bytes = file_path.read_bytes()
            actual_sha = hashlib.sha256(disk_bytes).hexdigest()
            if len(disk_bytes) != len(blob_proc.stdout) or actual_sha != expected_sha:
                raise WorkshopError(409, 'ARTIFACT_SHA256_MISMATCH', f'Artifact content SHA-256 verification failed for {rel}')
            guessed_mime, _ = mimetypes.guess_type(file_path.name)
            mime = guessed_mime or 'application/octet-stream'
            out_ref = result['result_ref'] if idx == 0 else f"{result['result_ref']}#{rel}"
            mat_ref = {
                'source_ref': {'provider': 'native_workshop', 'task_id': view['task_id'], 'path': rel},
                'revision': head,
                'sha256': expected_sha,
                'bytes': len(disk_bytes),
                'mime': mime,
                'original_name': file_path.name,
                'blob_ref': f'git:{head}:{rel}',
                'kind': 'original',
            }
            items.append({
                'name': file_path.name,
                'output_ref': out_ref,
                'result_id': result['result_id'],
                'verification': result['verification'],
                'sha256': expected_sha,
                'bytes': len(disk_bytes),
                'material_ref': mat_ref,
                '_raw_bytes': disk_bytes,
            })
        return items

    def _candidate(self, payload, identity):
        acceptance=getattr(self.workshop,'acceptance',None)
        if acceptance is None: raise WorkshopError(503,'ACCEPTANCE_UNCONFIGURED','Acceptance is not configured')
        try:
            view=acceptance.call('workshop_accept.current',{'task_id':payload.get('task_id')},identity)
        except WorkshopError as exc:
            if exc.code == 'ACCEPTANCE_INPUT_INVALID':
                self._check_missing_acceptance_inputs(acceptance)
            raise
        if not view['accepted'] or view.get('acceptance_mode')!='git-head':
            self._check_missing_acceptance_inputs(acceptance)
            raise WorkshopError(409,'CANDIDATE_NOT_ACCEPTED','Current Git candidate is not accepted')
        _,tasks,attempts,events,results=self.workshop._read(identity)
        task=tasks[view['task_id']]; result=self.workshop._result(task,attempts[view['attempt_id']],results,events)
        service=self.workshop.profiles.services[self.workshop.scope]; port=self.workshop.profiles.ports[self.workshop.scope]
        descriptor=service.validate_operation(port,task['ui26_turn_ref']['operation_id'])
        _check_allowed_sessions(identity,descriptor['effective_native_sid'])
        if payload.get('session_id') is not None:
            if payload['session_id'] != descriptor['effective_native_sid']:
                raise WorkshopError(403,'DELIVERY_FORBIDDEN','Session does not match current task authority')
        return view,result,descriptor['effective_native_sid']

    def call(self, operation, payload, identity):
        if operation=='delivery.reconcile':
            return self._reconcile(payload,identity)
        if operation=='delivery.resolve_artifact':
            out_ref = payload.get('output_ref') if isinstance(payload, dict) else None
            if not isinstance(out_ref, str) or not out_ref.strip():
                raise WorkshopError(400, 'OUTPUT_REF_REQUIRED', 'output_ref is required')
            req_ver_raw = payload.get('version') if payload.get('version') is not None else payload.get('revision')
            req_ver = None
            if req_ver_raw is not None:
                req_ver_s = str(req_ver_raw).strip()
                if re.fullmatch(r'r(?:[0-9]+|[0-9a-fA-F]{40}|[0-9a-fA-F]{64})', req_ver_s):
                    req_ver_s = req_ver_s[1:]
                req_ver = req_ver_s or None
            req_res_id = payload.get('result_id')
            req_att_id = payload.get('attempt_id')
            _,tasks,attempts,events,results=self.workshop._read(identity)
            matches=[
                r for r in results
                if r.get('result_ref')==out_ref or (isinstance(r.get('result_ref'), str) and out_ref.startswith(r['result_ref'] + '#'))
            ]
            if req_res_id is not None:
                matches = [r for r in matches if r.get('result_id') == req_res_id]
            if req_att_id is not None:
                matches = [r for r in matches if r.get('attempt_id') == req_att_id]
            if req_ver is not None and len(matches) > 1:
                def _ver_matches(row, idx):
                    candidates = {
                        str(row.get('version') or '').strip(),
                        str(row.get('revision') or '').strip(),
                        str(row.get('combined_sha') or '').strip(),
                        str(row.get('result_id') or '').strip(),
                        f'v{idx + 1}',
                        str(idx + 1),
                    }
                    candidates.discard('')
                    return req_ver in candidates
                matches = [r for idx, r in enumerate(matches) if _ver_matches(r, idx)]
            if not matches:
                raise WorkshopError(404,'ARTIFACT_NOT_FOUND','Authorized native result unavailable')
            task_ids = {r.get('task_id') for r in matches if r.get('task_id')}
            if len(task_ids) != 1:
                raise WorkshopError(404,'ARTIFACT_NOT_FOUND','Authorized native result unavailable')
            task_id = next(iter(task_ids))
            view,result,sid=self._candidate({'task_id':task_id,'session_id':payload.get('session_id')},identity)
            if len(matches) > 1:
                current_match = [r for r in matches if r.get('result_id') == result.get('result_id')]
                if len(current_match) == 1:
                    matched = current_match[0]
                else:
                    raise WorkshopError(404,'ARTIFACT_NOT_FOUND','Ambiguous artifact version; specify version or result_id')
            else:
                matched = matches[0]

            is_historical = result.get('result_id') != matched.get('result_id')
            if is_historical:
                if matched.get('valid') is False or matched.get('verified') is False or matched.get('draft') is True:
                    raise WorkshopError(409, 'CANDIDATE_NOT_ACCEPTED', 'Historical artifact draft is not accepted')
                hist_ver = matched.get('version') or matched.get('revision') or matched.get('combined_sha') or matched.get('result_id')
                hist_sha = matched.get('sha256') or matched.get('capsule_sha256')
                if isinstance(hist_sha, str):
                    hist_sha = hist_sha.strip().lower().removeprefix('sha256:')
                if req_ver is not None:
                    allowed_vers = {
                        str(matched.get('version') or '').strip(),
                        str(matched.get('revision') or '').strip(),
                        str(matched.get('combined_sha') or '').strip(),
                        str(matched.get('result_id') or '').strip(),
                    }
                    allowed_vers.discard('')
                    if allowed_vers and req_ver not in allowed_vers:
                        raise WorkshopError(409, 'ARTIFACT_VERSION_MISMATCH', 'Requested artifact version does not match historical record')
                item = {
                    'output_ref': out_ref,
                    'result_id': matched.get('result_id'),
                    'attempt_id': matched.get('attempt_id'),
                    'historical': True,
                    'superseded_by': result.get('result_id'),
                }
                if hist_ver is not None:
                    item['version'] = str(hist_ver)
                if isinstance(hist_sha, str) and re.fullmatch(r'[0-9a-f]{64}', hist_sha):
                    item['sha256'] = hist_sha
                if isinstance(matched.get('material_ref'), dict):
                    item['material_ref'] = dict(matched['material_ref'])
                hist_sha_commit = matched.get('combined_sha') or (matched.get('revision') if isinstance(matched.get('revision'), str) and re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})', matched['revision']) else None)
                if self.materials is not None and hist_sha_commit:
                    hist_run_id = stable_id('native-delivery-run', list(self.workshop.scope), view['task_id'], matched.get('attempt_id'), hist_sha_commit, matched.get('result_id'))
                    try:
                        entries = self.materials.call('lookup', {'run_id': hist_run_id, 'session_id': sid}, identity).get('items', [])
                    except Exception as exc:
                        _translate_material_error(exc)
                    found = [e for e in entries if e.get('output_ref') == out_ref]
                    if len(found) == 1:
                        item = {**found[0], 'historical': True, 'superseded_by': result.get('result_id')}
                return {'task_id': task_id, 'session_id': sid, 'item': item}

            item={'output_ref':result['result_ref'], 'result_id': result.get('result_id')}
            if matched.get('capsule_sha256'):
                item['sha256'] = matched['capsule_sha256']
            if matched.get('version') or matched.get('revision'):
                item['version'] = str(matched.get('version') or matched.get('revision'))
            elif view.get('combined_sha'):
                item['version'] = str(view['combined_sha'])
            if self.materials is not None:
                run_id=stable_id('native-delivery-run',list(self.workshop.scope),view['task_id'],view['attempt_id'],view['combined_sha'],result['result_id'])
                try:
                    entries=self.materials.call('lookup',{'run_id':run_id,'session_id':sid},identity).get('items',[])
                except Exception as exc:
                    _translate_material_error(exc)
                found=[e for e in entries if e.get('output_ref')==out_ref]
                if len(found)!=1: raise WorkshopError(404,'ARTIFACT_NOT_FOUND','Registered material unavailable')
                item=found[0]
            else:
                ws_items = self._workspace_artifacts(view, result)
                if ws_items is not None:
                    public_ws = [{k: v for k, v in e.items() if k != '_raw_bytes'} for e in ws_items]
                    found = [e for e in public_ws if e.get('output_ref') == out_ref]
                    if len(found) != 1:
                        raise WorkshopError(404, 'ARTIFACT_NOT_FOUND', 'Workspace artifact unavailable')
                    item = found[0]
            return {'task_id':task_id,'session_id':sid,'item':item}
        view,result,session_id=self._candidate(payload,identity)
        ws_raw_items = None
        items=[{'output_ref':result['result_ref'],'result_id':result['result_id'],'verification':result['verification']}]
        run_id=stable_id('native-delivery-run',list(self.workshop.scope),view['task_id'],view['attempt_id'],view['combined_sha'],result['result_id'])
        material_payload={'run_id':run_id,'session_id':session_id}
        if self.materials is not None:
            try:
                items=self.materials.call('lookup',material_payload,identity).get('items',[])
            except Exception as exc:
                _translate_material_error(exc)
            if any(item.get('output_ref')!=result['result_ref'] for item in items):
                raise WorkshopError(403,'ARTIFACT_NOT_IN_DELIVERY','Material is not bound to current native result')
        else:
            ws_raw_items = self._workspace_artifacts(view, result)
            if ws_raw_items:
                items = [{k: v for k, v in entry.items() if k != '_raw_bytes'} for entry in ws_raw_items]
        if operation=='delivery.artifacts': return {'items':items}
        if operation=='delivery.runs': return {'run_id':run_id,'output_refs':[result['result_ref']],'evidence':view['evidence']}
        if operation=='delivery.preview' and payload.get('material_ref') is not None:
            requested_ref = payload['material_ref']
            if self.materials is not None:
                if requested_ref not in [item.get('material_ref') for item in items]:
                    raise WorkshopError(403,'ARTIFACT_NOT_IN_DELIVERY','No authorized material preview is bound')
                try:
                    original = self.materials.call('original',dict(material_payload,material_ref=requested_ref),identity)
                except Exception as exc:
                    _translate_material_error(exc)
                verified = _verify_original_payload(original, requested_ref)
                return {**verified, 'session_id': session_id, 'task_id': view['task_id']}
            if ws_raw_items:
                matched_ws = [entry for entry in ws_raw_items if entry.get('material_ref') == requested_ref]
                if len(matched_ws) == 1:
                    raw_bytes = matched_ws[0]['_raw_bytes']
                    encoded = base64.b64encode(raw_bytes).decode('ascii')
                    verified = _verify_original_payload(
                        {'material_ref': requested_ref, 'content_base64': encoded, 'bytes': len(raw_bytes)},
                        requested_ref,
                    )
                    return {**verified, 'session_id': session_id, 'task_id': view['task_id']}
            raise WorkshopError(403,'ARTIFACT_NOT_IN_DELIVERY','No authorized material preview is bound')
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
