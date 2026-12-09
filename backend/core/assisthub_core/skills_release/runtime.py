"""Host composition on Core's Store; no second database connection or writer."""
import json
import os
from pathlib import Path
import stat
import subprocess

from .service import SkillReleaseService
from adapters.secretary_school.publisher import LocalPublisher


class LearningRecords:
    def __init__(self, store, owner):
        self.store,self.owner=store,owner

    def for_enrollment(self, enrollment_id, limit=None):
        if limit is not None and (type(limit) is not int or not 1<=limit<=3):
            raise ValueError('invalid_host_record_limit')
        sql=("SELECT r.*,e.revision,e.state,e.id,s.revision AS current_revision FROM school_records r "
             "JOIN school_enrollments e ON e.id=r.enrollment_id JOIN school_artifacts s "
             "ON s.owner=e.owner AND s.artifact_ref=e.artifact_ref WHERE e.owner=? AND e.profile='secretary-school' AND e.id=? ORDER BY r.unit_ref")
        params=(self.owner,enrollment_id)
        if limit is not None:sql+=' LIMIT ?';params+=(limit,)
        with self.store._lock:
            rows=self.store.conn.execute(sql,params).fetchall()
        return {row['enrollment_id']+':'+row['unit_ref']:dict(source_id=row['enrollment_id'],revision=row['revision'],
                    active=row['state']=='active' and row['revision']==row['current_revision'],verified=True,
                    note=json.loads(row['note_json'])) for row in rows}

    def read(self, record_ids):
        results={}
        for enrollment in set(ref.split(':',1)[0] for ref in record_ids if isinstance(ref,str)):
            results.update(self.for_enrollment(enrollment))
        return {ref:results[ref] for ref in record_ids if ref in results}


class BoundConfirmations:
    def __init__(self, verifier): self.verifier=verifier
    def verify(self, confirmation, binding_hash):
        try:
            claims=confirmation['claims']
            if claims.get('tool')=='confirm_school_release':
                from adapters.secretary_school.school_commands import parse_command
                parsed=parse_command(claims['event']['text'])
                if not parsed or parsed[0]!='confirm_school_release' or parsed[1]['binding_hash']!=binding_hash:return False
                event=self.verifier.verify(confirmation,parsed[0],parsed[1],consume=False)
                return event['text']==claims['event']['text']
            event=self.verifier.verify(confirmation,'confirm_skill_release',{'binding_hash':binding_hash})
            return event['text']=='确认发布 '+binding_hash
        except (ValueError,TypeError,KeyError): return False


class TrustedScenarioCommand:
    """Operator-installed host probe, not a candidate-selected script or model.

    The command is one immutable executable, running without provider/network
    credentials. The installed probe must exercise its real trigger/skip/stop
    consumer and return observation plus evidence. No probe => no publication.
    """
    def __init__(self, command, *, replay=None):
        if not isinstance(command,list) or len(command)!=1 or not Path(command[0]).is_absolute():
            raise ValueError('trusted_scenario_executable_required')
        path=Path(command[0])
        for node in (path,*path.parents):
            info=node.lstat()
            if stat.S_ISLNK(info.st_mode) or info.st_mode & 0o022 or info.st_uid not in (0,os.geteuid()):
                raise ValueError('untrusted_scenario_executable')
        if not path.is_file() or not os.access(path,os.X_OK): raise ValueError('scenario_executable_unavailable')
        self.command=command
        self.replay=replay

    def run(self, draft, scenario):
        observation={'status':'unknown','observed':None,'evidence':[]}
        try:
            result=subprocess.run(self.command,input=json.dumps({'candidate':draft,'scenario':scenario}),
                text=True,capture_output=True,timeout=70,env={'PATH':'/usr/bin:/bin','PYTHONDONTWRITEBYTECODE':'1'},cwd='/')
            observation=json.loads(result.stdout) if result.returncode==0 and len(result.stdout)<=64000 else {}
            if not isinstance(observation,dict) or not observation.get('evidence'):
                raise ValueError('probe_observation_missing')
        except Exception:
            observation={'status':'unknown','observed':None,'evidence':[]}
        finally:
            # SkillReleaseService runs scenarios outside its Store transaction.
            # Replay uncertain/failed attempts too, without rerunning the probe.
            if self.replay is not None:
                try:
                    self.replay()
                except Exception:
                    observation={'status':'unknown','observed':None,'evidence':[]}
        return observation


def refresh_visibility(store, service, owner):
    """Revoke fail-closed first; isolate optional per-head visibility failures.

    Target discovery is read before any visibility mutation. An unavailable
    environment leaves the current view alone. Health uses the existing Store
    writer and hermes source so get_source_health can read it back.
    """
    from adapters.secretary_school.discovery import NativeDiscoveryEnvironmentError
    records=LearningRecords(store,owner)
    with store._lock:
        revoked=store.conn.execute("SELECT id FROM school_enrollments WHERE owner=? AND state='revoked'",(owner,)).fetchall()
        heads=store.conn.execute('SELECT h.profile,h.skill_id,c.candidate_json FROM secretary_skill_heads h '
            'JOIN secretary_skill_candidates c ON c.skill_id=h.skill_id AND c.version=h.version').fetchall()
    from datetime import datetime, timezone
    def report(row, health, reason):
        store.report_health([{
            'component_id': 'school-visibility:' + row['profile'] + ':' + row['skill_id'],
            'source': 'hermes', 'health': health, 'reason_code': reason,
            'summary': json.dumps({'profile': row['profile'], 'skill_id': row['skill_id'],
                                   'reason': reason}, sort_keys=True),
            'observed_at': datetime.now(timezone.utc).isoformat(),
        }])

    def failure_reason(exc, operation):
        if isinstance(exc, NativeDiscoveryEnvironmentError):
            return exc.code
        # Do not persist arbitrary exception messages (which can contain content).
        codes = {'native_skill_readback_mismatch', 'native_skill_still_visible',
                 'approved_head_absent', 'approved_head_mismatch', 'visibility_readback_unknown'}
        if str(exc) in codes:
            return str(exc)
        if str(exc) == 'quarantine readback unconfirmed':
            return 'quarantine_readback_unconfirmed'
        return operation + '_unavailable'

    mismatches = {'native_skill_readback_mismatch', 'native_skill_still_visible',
                  'approved_head_absent', 'approved_head_mismatch', 'visibility_readback_unknown'}
    # No degradation handler encloses revocation: its security semantics remain
    # mandatory, including discovery/readback failures in the revoke hook.
    for row in revoked:
        store._school_release_revoke(row['id'],datetime.now(timezone.utc))
    for row in heads:
        draft=json.loads(row['candidate_json']); refs=tuple(draft.get('sources',{}))
        observed=records.read(refs)
        status=service.discovery_status(row['profile'],row['skill_id'])
        quarantine = status['status']!='ok' or any(not observed.get(ref,{}).get('active') for ref in refs)
        try:
            seen = service.publisher.discovery.reload_view(row['profile'], row['skill_id'])
            if not quarantine and seen is not None:
                quarantine = seen != {key:status[key] for key in ('version','content_hash')}
        except NativeDiscoveryEnvironmentError as exc:
            report(row, 'degraded', exc.code)
            continue
        except ValueError as exc:
            if str(exc) in mismatches:
                quarantine = True
            else:
                report(row, 'degraded', failure_reason(exc, 'discovery'))
                continue
        except Exception as exc:
            report(row, 'degraded', failure_reason(exc, 'discovery'))
            continue
        operation = 'quarantine' if quarantine else 'restore_visibility'
        try:
            if quarantine:
                service.publisher.quarantine(row['profile'],row['skill_id'])
            else:
                try:
                    service.publisher.restore_visibility(row['profile'],row['skill_id'],
                        {key:status[key] for key in ('version','content_hash')})
                except (ValueError, RuntimeError) as exc:
                    if isinstance(exc, NativeDiscoveryEnvironmentError) or str(exc) not in mismatches:
                        raise
                    quarantine = True
                    operation = 'quarantine'
                    service.publisher.quarantine(row['profile'],row['skill_id'])
        except Exception as exc:
            report(row, 'degraded', failure_reason(exc, operation))
            continue
        report(row, 'healthy', 'visibility_quarantined' if quarantine else 'visibility_confirmed')


def release_factory(*, owner, root, profiles, school_uid, discovery, tools, scenarios, confirmations,
                    consumer_changed=None):
    def factory(store):
        service=SkillReleaseService(store,LearningRecords(store,owner),tools,scenarios,confirmations,
            LocalPublisher(root,profiles,discovery,school_uid=school_uid),profiles,
            consumer_changed=consumer_changed)
        # LearningService calls this AFTER its own transaction, including retries.
        # No privileged method is added to the public worker dispatcher.
        def before_revoke(enrollment_id):
            with store._lock:
                rows=store.conn.execute('SELECT h.profile,h.skill_id,c.candidate_json FROM secretary_skill_heads h '
                    'JOIN secretary_skill_candidates c ON c.skill_id=h.skill_id AND c.version=h.version').fetchall()
            for row in rows:
                draft=json.loads(row['candidate_json'])
                if any(source['source_id']==enrollment_id for source in draft.get('sources',{}).values()):
                    service.publisher.quarantine(row['profile'],row['skill_id'])
            service._notify_consumer()
        store._school_release_before_revoke=before_revoke
        def revoke(enrollment_id, now):
            result=service.revoke_source(enrollment_id,now)
            with store._lock:
                heads=store.conn.execute('SELECT profile,skill_id FROM secretary_skill_heads').fetchall()
            for head in heads:
                if service.discovery_status(head['profile'],head['skill_id'])['status']=='needs_review':
                    service.publisher.quarantine(head['profile'],head['skill_id'])
            return result
        store._school_release_revoke=revoke
        def visibility():
            try:
                return refresh_visibility(store,service,owner)
            finally:
                service._notify_consumer()
        store._school_release_visibility=visibility
        store._school_learning_visibility_lock=service._executor_lock
        return service
    return factory
