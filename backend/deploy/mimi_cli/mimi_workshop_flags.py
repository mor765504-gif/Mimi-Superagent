"""Append-only workshop decisions bound to observed native incidents."""
import json
import sqlite3
import time
from contextlib import closing

from mimi_orchestration.contracts import stable_id
from server.shared.workshop_control import WorkshopError


class NativeFlags:
    def __init__(self, workshop):
        self.workshop=workshop
        with closing(sqlite3.connect(workshop.journal_path)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS native_flags (id TEXT PRIMARY KEY, incident TEXT, version INTEGER, request_key TEXT UNIQUE, body TEXT, binding TEXT)')
            db.execute('CREATE TABLE IF NOT EXISTS native_flag_effects (id TEXT PRIMARY KEY, body TEXT NOT NULL)')

    def _incident_key(self, incident):
        return stable_id('native-flag-scope',list(self.workshop.scope),self.workshop.repo_id,incident)

    def _incidents(self, identity):
        _,tasks,attempts,events,results=self.workshop._read(identity)
        items={}
        with closing(sqlite3.connect(self.workshop.journal_path)) as db:
            previous={r[0] for r in db.execute('SELECT DISTINCT incident FROM native_flags')}
        for e in events:
            raw_kind = e.get('kind')
            if raw_kind not in (
                'execution_error',
                'input_missed',
                'suspected_defensive_construction',
                'defensive_construction',
                'suspected_fake_acceptance',
                'fake_acceptance',
                'supervisor_flag',
            ):
                continue
            a=attempts[e['attempt_id']]
            if not a.get('native_ref') or e.get('native_ref') != a['native_ref']:
                continue
            ref=e.get('evidence_ref') or e.get('event_id')
            ident='native-event:'+str(e['event_id'])
            kind=e.get('flag_kind') if raw_kind=='supervisor_flag' and e.get('flag_kind') in (
                'suspected_defensive_construction','defensive_construction',
                'suspected_fake_acceptance','fake_acceptance',
            ) else raw_kind
            claim=e.get('claim') if isinstance(e.get('claim'),str) and e['claim'].strip() else ('Observed native event: '+kind)
            evidence=[ev for ev in e.get('evidence',[]) if isinstance(ev,dict)] if isinstance(e.get('evidence'),list) else []
            items[ident]=dict(incident_id=ident,task_id=a['task_id'],attempt_id=a['attempt_id'],
                kind=kind,claim=claim,evidence_refs=[ref],
                source_event_ids=[e['event_id']],evidence=evidence,occurred_at=e.get('occurred_at'),observed_at=None)
        for r in results:
            ident='native-result:'+r['result_id']
            if (r.get('valid') is False or (r.get('valid') is True and r.get('verified') is False)) or self._incident_key(ident) in previous:
                items[ident]=dict(incident_id=ident,task_id=r['task_id'],attempt_id=r['attempt_id'],
                    kind='result_invalid' if r.get('valid') is False else 'result_unverified',claim='Native result is invalid' if r.get('valid') is False else 'Native result remains unverified',
                    evidence_refs=[r.get('result_ref')],source_event_ids=[],evidence=[],occurred_at=None,observed_at=None)
        return items

    def _projection(self, db, incident):
        history=[json.loads(r[0]) for r in db.execute('SELECT body FROM native_flags WHERE incident=? ORDER BY version',(self._incident_key(incident),))]
        effects={}
        for d in history:
            if d['action']=='redo':
                row=db.execute('SELECT body FROM native_flag_effects WHERE id=?',(d['decision_ref'],)).fetchone()
                if row: effects[d['decision_ref']]=json.loads(row[0])
        return dict(incident_id=incident,version=len(history),current=history[-1] if history else None,history=history,effects=effects)

    def _decision_log(self, db, items):
        by_key = {self._incident_key(ident): item for ident, item in items.items()}
        entries = []
        for row_inc, raw_body in db.execute('SELECT incident, body FROM native_flags ORDER BY rowid DESC'):
            item = by_key.get(row_inc)
            if not item:
                continue
            d = json.loads(raw_body)
            effect_row = None
            if d.get('action') == 'redo':
                effect_row = db.execute('SELECT body FROM native_flag_effects WHERE id=?', (d['decision_ref'],)).fetchone()
            effect = json.loads(effect_row[0]) if effect_row else None
            entries.append({
                'decision_ref': d.get('decision_ref'),
                'incident_id': d.get('incident_id'),
                'kind': item.get('kind'),
                'task_id': d.get('task_id'),
                'attempt_id': d.get('attempt_id'),
                'action': d.get('action'),
                'version': d.get('version'),
                'supersedes': d.get('supersedes'),
                'reason': d.get('reason'),
                'author_ref': d.get('author_ref'),
                'created_at': d.get('created_at'),
                'effect_status': effect.get('status') if isinstance(effect, dict) else None,
            })
        return entries

    def decision_log(self, identity):
        items = self._incidents(identity)
        with closing(sqlite3.connect(self.workshop.journal_path, timeout=10)) as db:
            return self._decision_log(db, items)

    def call(self, operation, payload, identity):
        items=self._incidents(identity); body={k:v for k,v in payload.items() if k!='repo_id'}
        with closing(sqlite3.connect(self.workshop.journal_path,timeout=10)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            if operation=='read_ui_incidents':
                if body: raise WorkshopError(400,'INVALID_REQUEST','Unexpected fields')
                return {
                    'incidents':[dict(item,**self._projection(db,ident)) for ident,item in items.items()],
                    'decision_log':self._decision_log(db, items),
                }
            if operation=='read_ui_decisions':
                if set(body)!={'incident_id'} or body['incident_id'] not in items: raise WorkshopError(404,'NOT_FOUND','Incident unavailable')
                return self._projection(db,body['incident_id'])
            if operation=='resume_ui_redo':
                if set(body)!={'decision_ref'}: raise WorkshopError(400,'INVALID_REQUEST','Decision required')
                row=db.execute('SELECT incident,body FROM native_flags WHERE id=?',(body['decision_ref'],)).fetchone()
                if not row or row[0] not in {self._incident_key(item) for item in items} or json.loads(row[1])['action']!='redo': raise WorkshopError(404,'NOT_FOUND','Decision unavailable')
                return self._continue(db,json.loads(row[1]),identity)
            correction=operation=='correct_ui_decision'
            required={'request_key','incident_id','expected_version'} | ({'supersedes','reason'} if correction else {'action'})
            if set(body)!=required or type(body.get('expected_version')) is not int or not isinstance(body.get('request_key'),str) or not 1<=len(body['request_key'])<=200:
                raise WorkshopError(400,'INVALID_REQUEST','Invalid decision')
            if body['incident_id'] not in items: raise WorkshopError(404,'NOT_FOUND','Incident unavailable')
            if correction and (not isinstance(body['reason'],str) or not body['reason'].strip() or len(body['reason'])>2000): raise WorkshopError(400,'INVALID_REQUEST','Reason required')
            if not correction and body['action'] not in ('ok','redo'): raise WorkshopError(400,'INVALID_REQUEST','Invalid action')
            binding=json.dumps([operation,body,identity['principal']],sort_keys=True,separators=(',',':'))
            key=stable_id('native-flag',list(self.workshop.scope),self.workshop.repo_id,body['request_key'])
            old=db.execute('SELECT binding,body FROM native_flags WHERE request_key=?',(key,)).fetchone()
            if old:
                if old[0]!=binding: raise WorkshopError(409,'IDEMPOTENCY_CONFLICT','Request key reused')
                decision=json.loads(old[1])
                return dict(decision=decision,**self._projection(db,body['incident_id']))
            projection=self._projection(db,body['incident_id']); previous=projection['current']
            if body['expected_version']!=projection['version'] or (correction and (not previous or previous['decision_ref']!=body['supersedes'] or previous['action']=='correct')) or (not correction and previous and previous['action']!='correct'):
                raise WorkshopError(409,'VERSION_CONFLICT','Decision changed')
            if not correction and body['action']=='redo' and any(e['status'] in ('pending','unknown') for e in projection['effects'].values()):
                raise WorkshopError(409,'REDO_UNRESOLVED','Prior redo needs readback')
            item=items[body['incident_id']]; ref='decision-'+key
            decision=dict(decision_ref=ref,incident_id=body['incident_id'],action='correct' if correction else body['action'],
                version=projection['version']+1,supersedes=body.get('supersedes'),reason=body.get('reason'),
                author_ref=identity['principal'],created_at=time.time(),request_key=body['request_key'],
                task_id=item['task_id'],attempt_id=item['attempt_id'],evidence_refs=item['evidence_refs'])
            # Re-resolve current C1 authority immediately before persisting the decision.
            _,fresh,_,_,_=self.workshop._read(identity)
            if item['task_id'] not in fresh: raise WorkshopError(403,'DENIED','Task authority changed')
            db.execute('INSERT INTO native_flags VALUES (?,?,?,?,?,?)',(ref,self._incident_key(body['incident_id']),decision['version'],key,json.dumps(decision),binding))
            if decision['action']=='redo':
                db.execute('INSERT INTO native_flag_effects VALUES (?,?)',(ref,json.dumps(dict(status='pending',decision_ref=ref))))
            db.commit()
            if decision['action']=='redo': self._continue(db,decision,identity)
            return dict(decision=decision,**self._projection(db,body['incident_id']))

    def _continue(self, db, decision, identity):
        db.commit()  # never retain the journal writer while invoking native control
        row=db.execute('SELECT body FROM native_flag_effects WHERE id=?',(decision['decision_ref'],)).fetchone()
        effect=json.loads(row[0]);
        if effect['status'] in ('accepted','failed'): return effect
        if 'request' not in effect:
            snap=self.workshop.call('snapshot',{'repo_id':self.workshop.repo_id},identity)
            task=next((t for t in snap['tasks'] if t['spec']['task_id']==decision['task_id']),None)
            if not task or task['current_attempt_id']!=decision['attempt_id']:
                effect.update(status='failed',reason='stale_attempt')
            else:
                effect['request']=dict(repo_id=self.workshop.repo_id,task_id=decision['task_id'],attempt_id=decision['attempt_id'],
                                       request_key='flag:'+decision['decision_ref'],expected_version=snap['revision'])
            db.execute('UPDATE native_flag_effects SET body=? WHERE id=?',(json.dumps(effect),decision['decision_ref'])); db.commit()
        if effect['status']!='failed':
            try:
                result=self.workshop.call('workshop_redo.redo',effect['request'],identity)
                effect.update(status='accepted' if result.get('status')=='started' else 'pending',related_op_ref=result.get('operation_id'),receipt=result)
            except Exception:
                effect.update(status='unknown',reason='redo_outcome_requires_same_key_readback')
            db.execute('UPDATE native_flag_effects SET body=? WHERE id=?',(json.dumps(effect),decision['decision_ref'])); db.commit()
        return effect
