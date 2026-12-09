"""Host-configured checks over frozen files; no Git writes or model verdicts."""
import hashlib
import json
import os
import re
from pathlib import Path
import sqlite3
import stat
import subprocess
import signal
import tempfile
import time
from contextlib import closing

from server.shared.workshop_control import WorkshopError
from mimi_orchestration.contracts import stable_id


class NativeAcceptance:
    def __init__(self, workshop, *, inputs, checks, state_dir, base_ref):
        self.workshop, self.root, self.inputs, self.checks = workshop, workshop.workspace, inputs, checks
        self.state_dir = Path(state_dir)
        if not isinstance(base_ref,str) or not base_ref or base_ref.startswith('-') or any(c in base_ref for c in '\n\r\0'):
            raise ValueError('explicit_trusted_base_ref_required')
        self.base_ref=base_ref
        if not isinstance(inputs, list) or not inputs or not isinstance(checks, dict) or not checks:
            raise ValueError('acceptance_inputs_and_checks_required')
        for path in inputs:
            if not isinstance(path, str) or not path or Path(path).is_absolute() or '..' in Path(path).parts or '.git' in Path(path).parts:
                raise ValueError('acceptance_input_path_invalid')
        for name, argv in checks.items():
            if not isinstance(name, str) or not name or not isinstance(argv, list) or not argv or any(not isinstance(x,str) or not x for x in argv):
                raise ValueError('acceptance_check_invalid')
        self.policy = stable_id(inputs, checks, base_ref)
        with closing(sqlite3.connect(workshop.journal_path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS acceptance (id TEXT PRIMARY KEY, task TEXT NOT NULL, request TEXT NOT NULL, record TEXT NOT NULL)')

    def _files(self):
        result = {}
        for name in self.inputs:
            item = self.root / name
            if item.is_symlink() or not item.exists():
                raise WorkshopError(409, 'ACCEPTANCE_INPUT_INVALID', 'Configured input is missing or a symlink')
            if item.is_file():
                entries = [item]
            else:
                entries = []
                for directory, dirs, names in os.walk(item, topdown=True, followlinks=False):
                    dirs[:] = sorted(d for d in dirs if d != '.git')
                    for subdir in dirs:
                        if (Path(directory)/subdir).is_symlink():
                            raise WorkshopError(409, 'ACCEPTANCE_INPUT_INVALID', 'Symlink in configured input')
                    entries.extend(Path(directory)/name for name in sorted(names))
            for path in entries:
                if path.is_symlink():
                    raise WorkshopError(409, 'ACCEPTANCE_INPUT_INVALID', 'Symlink in configured input')
                if '.git' in path.relative_to(self.root).parts:
                    continue
                if path.is_dir(): continue
                if not path.is_file() or self.root not in path.resolve().parents:
                    raise WorkshopError(409, 'ACCEPTANCE_INPUT_INVALID', 'Invalid configured input')
                rel = path.relative_to(self.root).as_posix()
                data = path.read_bytes()
                result[rel] = (data, stat.S_IMODE(path.stat().st_mode))
        if not result:
            raise WorkshopError(409, 'ACCEPTANCE_INPUT_EMPTY', 'Configured input is empty')
        return result

    @staticmethod
    def _sha(files):
        manifest = [(name,mode,hashlib.sha256(data).hexdigest()) for name,(data,mode) in sorted(files.items())]
        return 'sha256:' + hashlib.sha256(json.dumps(manifest,separators=(',',':')).encode()).hexdigest()

    @staticmethod
    def _git_env():
        env={k:v for k,v in os.environ.items() if not k.startswith('GIT_')}
        env.update(GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL=os.devnull,GIT_OPTIONAL_LOCKS='0')
        return env

    def _head(self):
        out=subprocess.run(['git','-C',str(self.root),'rev-parse','--verify','HEAD^{commit}'],
                           stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=False,timeout=10,env=self._git_env())
        value=out.stdout.decode('ascii','replace').strip()
        if out.returncode or not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})',value):
            raise WorkshopError(409,'GIT_COMMIT_REQUIRED','Configured workspace must have a readable HEAD commit')
        return value

    def _base(self, head):
        out=subprocess.run(['git','-C',str(self.root),'rev-parse','--verify',self.base_ref+'^{commit}'],
                           stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=False,timeout=10,env=self._git_env())
        value=out.stdout.decode('ascii','replace').strip()
        if out.returncode or not re.fullmatch(r'(?:[0-9a-f]{40}|[0-9a-f]{64})',value):
            raise WorkshopError(409,'GIT_BASE_UNAVAILABLE','Configured base is not a commit')
        ancestor=subprocess.run(['git','-C',str(self.root),'merge-base','--is-ancestor',value,head],
                                stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=False,timeout=10,env=self._git_env())
        if ancestor.returncode:
            raise WorkshopError(409,'GIT_COMBINATION_REQUIRED','Candidate must already contain the configured base')
        return value

    def _committed(self, head, files):
        for name,(data,mode) in files.items():
            tree=subprocess.run(['git','-C',str(self.root),'ls-tree','-z',head,'--',name],
                                stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=False,timeout=10,env=self._git_env())
            entries=tree.stdout.split(b'\0')
            if tree.returncode or len(entries)!=2 or not entries[0]:
                raise WorkshopError(409,'GIT_INPUT_UNTRACKED','Every checked input must exist in HEAD')
            meta,sep,path=entries[0].partition(b'\t')
            bits=meta.split()
            if not sep or len(bits)!=3 or bits[1]!=b'blob' or path!=os.fsencode(name) or bits[0] not in (b'100644',b'100755'):
                raise WorkshopError(409,'GIT_INPUT_INVALID','Checked input must be a regular Git blob')
            blob=subprocess.run(['git','-C',str(self.root),'cat-file','blob',bits[2].decode('ascii')],
                                stdout=subprocess.PIPE,stderr=subprocess.PIPE,check=False,timeout=10,env=self._git_env())
            if blob.returncode or blob.stdout!=data or bool(mode & 0o111)!=(bits[0]==b'100755'):
                raise WorkshopError(409,'GIT_INPUT_DIRTY','Checked input differs from HEAD')
        if self._head()!=head:
            raise WorkshopError(409,'GIT_HEAD_CHANGED','Workspace HEAD changed')

    def _context(self, payload, identity):
        revision,tasks,attempts,events,results = self.workshop._read(identity)
        task=tasks.get(payload.get('task_id'))
        if task is None: raise WorkshopError(404,'TASK_NOT_FOUND','Task is unavailable')
        aid=task.get('current_attempt')
        if not aid or (payload.get('attempt_id') is not None and payload['attempt_id'] != aid):
            raise WorkshopError(409,'STALE_ATTEMPT','Current attempt changed')
        result=self.workshop._result(task,attempts[aid],results,events) if attempts[aid].get('quiet') is True else None
        return revision,task,aid,result

    def _recheck(self, record, payload, identity, opid):
        _,task,aid,result=self._context(payload,identity)
        if (not result or result['verification'] not in ('verified','unverified') or task.get('stop_requested') or task.get('resume_requested') or aid != record['attempt_id']
                or task['revision'] != record['task_revision'] or result['result_id'] != record['result_id']
                or stable_id({k:v for k,v in result.items() if k != 'verification'}) != record['result_source']
                or self._sha(self._files()) != record.get('file_manifest_sha') or self._head()!=record.get('combined_sha')
                or self._base(record['combined_sha'])!=record.get('base_sha') or self.policy != record['policy']
                or len(record['checks']) != len(self.checks) or any(c['status'] != 'PASS' for c in record['checks'])):
            raise WorkshopError(409,'ACCEPTANCE_INPUT_CHANGED','Current result or evidence changed')
        if result['verification'] == 'unverified':
            if (task.get('result_rule',{}).get('name') != 'workshop_host_checks'
                    or task.get('result_rule',{}).get('kind') != 'native_check'):
                raise WorkshopError(409,'RESULT_NOT_VERIFIED','Original native verifier has not passed')
            def invoke():
                self.workshop._auth(identity)
                self.workshop.profiles.services[self.workshop.scope].validate_operation(
                    self.workshop.profiles.ports[self.workshop.scope],task['ui26_turn_ref']['operation_id'])
                verifiers=self.workshop.native.verifiers
                if 'workshop_host_checks' in verifiers:
                    raise WorkshopError(409,'VERIFIER_CONFLICT','Verifier already registered')
                def verify(actual,event):
                    return (actual.get('task_id') == task['task_id'] and actual.get('revision') == task['revision']
                            and actual.get('current_attempt') == aid and event.get('attempt_id') == aid
                            and event.get('receipt_id') == result['receipt_id'] and event.get('result_ref') == result['result_ref'])
                verifiers['workshop_host_checks']=verify
                try:
                    ctx=dict(principal_ref=task['principal_ref'],scope_ref=task['scope_ref'],
                             origin_event_id='acceptance:'+opid,writer_epoch=self.workshop.native.writer_epoch)
                    return self.workshop.native.recheck_current_result(ctx,'acceptance:'+opid,task['task_id'],task['revision'],result['result_id'])
                finally:
                    del verifiers['workshop_host_checks']
            checked=self.workshop._on_native_loop(invoke)
            if checked.get('outcome') not in ('ACCEPTED','REPLAYED') or checked.get('refs',{}).get('verified') is not True:
                raise WorkshopError(409,'RESULT_NOT_VERIFIED','Native recheck did not pass')
            _,task,aid,result=self._context(payload,identity)
            if not result or result['verification'] != 'verified' or self._sha(self._files()) != record['file_manifest_sha'] or self._head()!=record['combined_sha']:
                raise WorkshopError(409,'ACCEPTANCE_INPUT_CHANGED','Result or source changed after recheck')
        record.update(state='ACCEPTED',stage='complete',reason=None,result_proof=stable_id(result),observed_at=time.time())
        with closing(sqlite3.connect(self.workshop.journal_path)) as db, db:
            db.execute('UPDATE acceptance SET record=? WHERE id=?',(json.dumps(record,sort_keys=True),opid))
        return record

    def _view(self, payload, identity, record=None):
        revision,task,aid,result=self._context(payload,identity)
        digest=self._sha(self._files())
        head=self._head(); base=self._base(head)
        valid=bool(record and record['state']=='ACCEPTED' and result and result['verification']=='verified'
                   and not task.get('stop_requested') and not task.get('resume_requested')
                   and record['result_id']==result['result_id'] and record['task_revision']==task['revision']
                   and record['attempt_id']==aid and record.get('mode')=='git-head' and record.get('combined_sha')==head
                   and record.get('file_manifest_sha')==digest and record.get('base_sha')==base)
        valid = bool(valid and record.get('result_proof') == stable_id(result) and record.get('policy') == self.policy)
        state = ('ACCEPTED' if valid else 'STALE' if record and record['state']=='ACCEPTED'
                 else 'UNKNOWN' if record and record['state']=='RUNNING'
                 else record['state'] if record else 'NOT_REQUESTED')
        return dict(state=state,accepted=valid,status=state.lower(),task_id=task['task_id'],attempt_id=aid,
            expected_revision=revision,base_sha=base,candidate_sha=head,candidate_input_sha=head,
            combined_sha=head,file_manifest_sha=digest,acceptance_mode='git-head',target_sha=None,acceptance_refs=list(self.checks),
            request_key=record.get('request_key') if record else None,stage=record.get('stage') if record else None,
            reason=record.get('reason') if record else None,evidence_refs=record.get('evidence_refs',[]) if record else [],
            checks=[dict(c,command_ref=c['name']) for c in record.get('checks',[])] if record else [],
            evidence=[dict(command_ref=c['name'], outcome=c['status'], producer='native-owned-process',
                environment_ref='frozen-workspace', candidate_sha=record['combined_sha'], target_sha=None,
                observed_at=record.get('observed_at'), output_refs=[]) for c in record.get('checks',[])] if record else [],
            source='native-git-head',observed_at=time.time(),
            native_result_id=result['result_id'] if result else None)

    def call(self, operation, payload, identity):
        revision,task,aid,result=self._context(payload,identity)
        task_key=stable_id('native-accept-task',list(self.workshop.scope),self.workshop.repo_id,task['task_id'])
        if operation == 'workshop_accept.current':
            with closing(sqlite3.connect(self.workshop.journal_path)) as db:
                row=db.execute('SELECT record FROM acceptance WHERE task=? ORDER BY rowid DESC LIMIT 1',(task_key,)).fetchone()
                legacy=db.execute('SELECT id,request,record FROM acceptance WHERE task=? ORDER BY rowid',(task['task_id'],)).fetchall()
            result_view=self._view(payload,identity,json.loads(row[0]) if row else None)
            receipts=[]
            for ref,raw_request,raw_record in legacy:
                request=json.loads(raw_request); old=json.loads(raw_record); key=request.get('request_key')
                if (request.get('repo_id')!=self.workshop.repo_id or request.get('task_id')!=task['task_id']
                        or not isinstance(key,str) or ref!=stable_id('native-accept',list(self.workshop.scope),self.workshop.repo_id,key)):
                    continue
                receipts.append(dict(request_key=key,state='STALE',accepted=False,acceptance_mode='legacy-file-snapshot',
                    file_manifest_sha=old.get('file_manifest_sha') or old.get('combined_sha'),
                    checks=old.get('checks',[]),evidence_refs=old.get('evidence_refs',[]),reason='legacy_snapshot_is_not_git_acceptance'))
            result_view['legacy_receipts']=receipts
            return result_view
        key=payload.get('request_key')
        if not isinstance(key,str) or not 1 <= len(key) <= 200: raise WorkshopError(400,'REQUEST_KEY_REQUIRED','Request key required')
        opid=stable_id('native-accept',list(self.workshop.scope),self.workshop.repo_id,key)
        request=json.dumps(payload,sort_keys=True,separators=(',',':'))
        with closing(sqlite3.connect(self.workshop.journal_path,timeout=10)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT request,record FROM acceptance WHERE id=?',(opid,)).fetchone()
            if row:
                if row[0]!=request: raise WorkshopError(409,'REQUEST_CONFLICT','Request key already used')
                previous=json.loads(row[1]); db.commit()
                if previous['state']=='CHECKS_PASSED':
                    previous=self._recheck(previous,payload,identity,opid)
                return self._view(payload,identity,previous)
            if type(payload.get('expected_revision')) is not int or payload['expected_revision'] != revision:
                raise WorkshopError(409,'STALE_STATE','Refresh state')
            if task.get('stop_requested') or task.get('resume_requested') or not result or (result['verification'] != 'verified' and not (result['verification']=='unverified'
                    and task.get('result_rule',{}).get('name')=='workshop_host_checks'
                    and task.get('result_rule',{}).get('kind')=='native_check')):
                raise WorkshopError(409,'RESULT_NOT_VERIFIED','Original native verifier has not passed')
            files=self._files(); digest=self._sha(files); head=self._head(); base=self._base(head); self._committed(head,files)
            if payload.get('base_sha') != base or payload.get('candidate_sha') != head or payload.get('acceptance_refs') != list(self.checks):
                raise WorkshopError(409,'ACCEPTANCE_INPUT_CHANGED','Inputs or configured checks differ')
            record=dict(state='RUNNING',stage='checking',request_key=key,attempt_id=aid,result_id=result['result_id'],result_proof=stable_id(result),
                        result_source=stable_id({k:v for k,v in result.items() if k != 'verification'}),policy=self.policy,
                        task_revision=task['revision'],mode='git-head',base_sha=base,combined_sha=head,file_manifest_sha=digest,checks=[],evidence_refs=[],reason=None)
            db.execute('INSERT INTO acceptance VALUES (?,?,?,?)',(opid,task_key,request,json.dumps(record)))
            db.commit()  # a crash leaves a visible unknown/running record; never silently rerun
        try:
            with tempfile.TemporaryDirectory(prefix='native-accept-',dir=self.state_dir) as tmp:
                frozen=Path(tmp)
                for name,(data,mode) in files.items():
                    target=frozen/name; target.parent.mkdir(parents=True,exist_ok=True); target.write_bytes(data); target.chmod(mode)
                for name,argv in self.checks.items():
                    _, check_task, check_aid, check_result = self._context(payload,identity)
                    if (check_aid != aid or check_task['revision'] != task['revision'] or check_task.get('stop_requested') or check_task.get('resume_requested') or check_result != result
                            or self._sha(self._files()) != digest or self._head()!=head or self._base(head)!=base):
                        raise RuntimeError('acceptance_context_changed')
                    try:
                        process=subprocess.Popen(argv,cwd=frozen,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                            start_new_session=True,env={'PATH':os.defpath,'HOME':str(frozen),'LANG':'C.UTF-8'})
                        try:
                            stdout,stderr=process.communicate(timeout=30)
                        except subprocess.TimeoutExpired:
                            os.killpg(process.pid,signal.SIGKILL); process.communicate()
                            raise
                        try:
                            os.killpg(process.pid,0)
                        except ProcessLookupError:
                            quiet=True
                        else:
                            quiet=False
                            os.killpg(process.pid,signal.SIGTERM)
                        check=dict(name=name,status=('PASS' if process.returncode==0 else 'FAIL') if quiet else 'UNKNOWN',
                                   exit_code=process.returncode,process_group_quiet=quiet,
                                   stdout_sha256=hashlib.sha256(stdout).hexdigest(),stderr_sha256=hashlib.sha256(stderr).hexdigest())
                    except (OSError,subprocess.TimeoutExpired) as exc:
                        check=dict(name=name,status='UNKNOWN',error=type(exc).__name__)
                    record['checks'].append(check)
                frozen_files={name:((frozen/name).read_bytes(),stat.S_IMODE((frozen/name).stat().st_mode)) for name in files}
                same_frozen=self._sha(frozen_files)==digest
            current_revision,current_task,current_aid,current_result=self._context(payload,identity)
            fresh=self._sha(self._files()) == digest and self._head()==head and self._base(head)==base
            matched=(current_aid==aid and current_task['revision']==task['revision'] and current_result==result
                     and not current_task.get('stop_requested') and not current_task.get('resume_requested'))
            passed=all(c['status']=='PASS' for c in record['checks']) and len(record['checks'])==len(self.checks)
            record.update(state='CHECKS_PASSED' if fresh and same_frozen and matched and passed else 'FAILED',stage='complete',
                          reason=None if fresh and same_frozen and matched and passed else 'checks_failed_or_inputs_changed', observed_at=time.time())
            record['evidence_refs']=['native-check:'+opid+':'+c['name'] for c in record['checks']]
        except Exception:
            record.update(state='UNKNOWN',stage='unknown',reason='check_or_authority_unconfirmed')
        with closing(sqlite3.connect(self.workshop.journal_path)) as db, db:
            db.execute('UPDATE acceptance SET record=? WHERE id=?',(json.dumps(record,sort_keys=True),opid))
        if record['state']=='CHECKS_PASSED':
            record=self._recheck(record,payload,identity,opid)
        return self._view(payload,identity,record)
