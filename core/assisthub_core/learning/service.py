"""Learning handler hosted by the canonical Core server.

Only call() operations belong on the worker transport. register_artifact() and
trusted_enrollment() are HOST-ONLY ports: bind authenticated gateway identity and
current attachment outside the model tool surface. Never route these by name.
CoreServiceHost keeps these methods on the separate owner-only host channel;
worker learning operations cannot invoke them. Adapters never open a DB.
"""
import json
from pathlib import Path
import uuid
from datetime import datetime, timedelta, timezone

from .contracts import LearningError, require, dumps, digest, normalized, terms, validate_note
from .repository import transaction


class LearningService:
    OPERATIONS = frozenset(('enroll', 'read_enrollment', 'claim_unit', 'read_unit',
                            'commit_unit', 'query_records', 'manage'))

    def __init__(self, store, owner, profile='secretary-school', clock=None):
        require(bool(owner) and profile == 'secretary-school', 'invalid_school_identity')
        self.store, self.owner, self.profile = store, owner, profile
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def register_artifact(self, artifact_ref, revision, title, author, units, aliases=()):
        """Trusted P4/local-upload port; upload alone creates no enrollment.

        revision is the source byte hash; the trusted reader supplies an ordered,
        deterministic manifest. Reusing a revision with altered units is refused.
        """
        require(all(isinstance(x, str) and x for x in (artifact_ref, revision, title)), 'invalid_artifact')
        require(isinstance(author, str) and all(isinstance(a, str) for a in aliases), 'invalid_metadata')
        require(bool(units) and len(units) <= 10000, 'invalid_units')
        require(len({u['unit_ref'] for u in units}) == len(units), 'duplicate_units')
        prepared = []
        for ordinal, u in enumerate(units):
            require(isinstance(u['unit_ref'], str) and u['unit_ref'] and isinstance(u['locator'], dict), 'invalid_unit')
            require(isinstance(u['text'], str) and 0 < len(u['text']) <= 24000, 'invalid_unit_text')
            # Disk I/O is before the learning transaction.
            blob = self.store.put_blob(u['text'].encode(),
                'text/markdown' if u['locator'].get('content_format')=='markdown' else 'text/plain')
            prepared.append((self.owner, artifact_ref, revision, u['unit_ref'], ordinal, dumps(u['locator']), blob['sha256']))
        with transaction(self.store) as conn:
            previous = conn.execute('SELECT * FROM school_units WHERE owner=? AND artifact_ref=? AND revision=? ORDER BY ordinal', (self.owner, artifact_ref, revision)).fetchall()
            require(not previous or [tuple(r) for r in previous] == prepared, 'revision_manifest_changed')
            conn.execute('INSERT INTO school_artifacts VALUES (?,?,?,?,?,?) ON CONFLICT(owner,artifact_ref) DO UPDATE SET revision=excluded.revision,title=excluded.title,author=excluded.author,aliases_json=excluded.aliases_json',
                         (self.owner, artifact_ref, revision, title, author, dumps(list(aliases))))
            if not previous:
                conn.executemany('INSERT INTO school_units VALUES (?,?,?,?,?,?,?)', prepared)

    def trusted_enrollment(self, *, sender, profile, event_id, text, artifact_ref, selection=None):
        """Authenticated gateway calls this on an explicit command + attachment.

        Natural-language inference is intentionally not authority. A future card
        verifier may call this port after binding the same command/attachment.
        """
        require(sender == self.owner and profile == self.profile and bool(event_id), 'untrusted_gateway')
        if not isinstance(text, str):
            return None
        if text.startswith('/school enroll '):
            goal = text[len('/school enroll '):].strip()
        elif text.startswith('把这本书给你学：'):
            goal = text[len('把这本书给你学：'):].strip()
        elif text in ('把这本书给你学', '按这本手册慢慢学秘书工作', '这本以后作为你的秘书训练材料'):
            goal = text
        else:
            return None
        require(0 < len(goal) <= 2000, 'learning_goal_required')
        with transaction(self.store) as conn:
            source = conn.execute('SELECT * FROM school_artifacts WHERE owner=? AND artifact_ref=?', (self.owner, artifact_ref)).fetchone()
            require(source is not None, 'artifact_unavailable')
            refs = [r[0] for r in conn.execute('SELECT unit_ref FROM school_units WHERE owner=? AND artifact_ref=? AND revision=? ORDER BY ordinal', (self.owner, artifact_ref, source['revision']))]
            if selection is not None:
                require(isinstance(selection, list) and selection and len(set(selection)) == len(selection) and set(selection) <= set(refs), 'range_outside_source')
                refs = [r for r in refs if r in selection]
            old = conn.execute('SELECT * FROM school_authorizations WHERE owner=? AND profile=? AND event_id=?', (self.owner, self.profile, event_id)).fetchone()
            binding = (artifact_ref, source['revision'], goal, dumps(refs))
            if old:
                require(tuple(old[k] for k in ('artifact_ref','revision','goal','selection_json')) == binding, 'event_binding_conflict')
                return old['request_key']
            key = uuid.uuid4().hex
            conn.execute('INSERT INTO school_authorizations VALUES (?,?,?,?,?,?,?,?,?)', (key, self.owner, self.profile, event_id, *binding, self.clock().isoformat()))
            return key

    def _enrollment(self, conn, eid, active=False):
        row = conn.execute('SELECT e.*,a.revision AS current_revision,a.title,a.author,a.aliases_json FROM school_enrollments e JOIN school_artifacts a ON a.owner=e.owner AND a.artifact_ref=e.artifact_ref WHERE e.id=? AND e.owner=? AND e.profile=?', (eid, self.owner, self.profile)).fetchone()
        require(row is not None, 'enrollment_unavailable')
        if active:
            require(row['state'] == 'active', 'grant_inactive')
            require(row['revision'] == row['current_revision'], 'source_revision_changed')
        return row

    def _unit(self, conn, e, ref):
        require(ref in json.loads(e['selection_json']), 'unit_outside_grant')
        row = conn.execute('SELECT * FROM school_units WHERE owner=? AND artifact_ref=? AND revision=? AND unit_ref=?', (self.owner, e['artifact_ref'], e['revision'], ref)).fetchone()
        require(row is not None, 'unit_unavailable')
        self._pdf_cache(row)
        return row

    @staticmethod
    def _pdf_cache(unit):
        locator=json.loads(unit['locator_json'])
        if locator.get('format')=='pdf':
            # Legacy plain PDF caches retain progress/query visibility but cannot
            # enter a new model request. Re-upload under explicit authorization.
            require(locator.get('content_format')=='markdown' and bool(locator.get('converter'))
                    and locator.get('text_hash')==unit['blob_hash'], 'pdf_markdown_reenrollment_required')

    def _text(self, blob_hash):
        data = (Path(self.store.blob_dir) / blob_hash).read_text(encoding='utf-8')
        require(digest(data) == blob_hash, 'source_blob_changed')
        return data

    def call(self, operation, args):
        # Serialize visibility withdrawal/restoration with release apply/recovery.
        # The factory supplies Core's existing release executor lock; no DB I/O
        # occurs under an adapter-owned second writer or new connection.
        lock = getattr(self.store, '_school_learning_visibility_lock', None)
        if lock is not None and operation == 'manage':
            with lock:
                return self._call(operation, args)
        return self._call(operation, args)

    def _call(self, operation, args):
        require(operation in self.OPERATIONS and isinstance(args, dict), 'unknown_learning_operation')
        require(not ({'owner','profile','sender','artifact_ref','path','approved'} & set(args)), 'untrusted_scope')
        if operation == 'query_records':
            return self._query_records(args)
        if operation == 'manage' and args.get('operation') in ('pause','revoke'):
            # Withdrawal hides native discovery BEFORE durable revocation. A crash
            # can leave a hidden skill, never a revoked source still loadable.
            with self.store._lock:
                self._enrollment(self.store.conn, args['enrollment_id'])
            quarantine = getattr(self.store, '_school_release_before_revoke', None)
            if quarantine is not None:
                quarantine(args['enrollment_id'])
        # Read file outside transaction; recheck grant and lease after I/O.
        text = None
        if operation in ('read_unit', 'commit_unit'):
            with transaction(self.store) as conn:
                e = self._enrollment(conn, args['enrollment_id'], active=True)
                u = self._unit(conn, e, args['unit_ref'])
                self._fence(conn, e, args, allow_committed=operation == 'commit_unit')
                blob_hash = u['blob_hash']
            text = self._text(blob_hash)
        with transaction(self.store) as conn:
            now = self.clock()
            result = getattr(self, '_op_' + operation)(conn, args, now, text)
        if operation == 'manage' and args.get('operation') == 'revoke':
            notify = getattr(self.store, '_school_release_revoke', None)
            if notify is not None:
                notify(args['enrollment_id'], now)
        if operation == 'manage' and args.get('operation') == 'resume':
            notify = getattr(self.store, '_school_release_visibility', None)
            if notify is not None:
                notify()
        return result

    def _op_enroll(self, conn, a, now, text):
        require(set(a) == {'request_key'}, 'invalid_enroll_arguments')
        grant = conn.execute('SELECT g.* FROM school_authorizations g JOIN school_artifacts s ON s.owner=g.owner AND s.artifact_ref=g.artifact_ref AND s.revision=g.revision WHERE g.request_key=? AND g.owner=? AND g.profile=?', (a['request_key'], self.owner, self.profile)).fetchone()
        require(grant is not None, 'trusted_grant_required')
        old = conn.execute('SELECT id FROM school_enrollments WHERE request_key=?', (a['request_key'],)).fetchone()
        if old:
            return self._op_read_enrollment(conn, {'enrollment_id':old[0]}, now, None)
        eid = uuid.uuid4().hex
        conn.execute('INSERT INTO school_enrollments VALUES (?,?,?,?,?,?,?,?,?,?,?)', (eid, self.owner, self.profile, a['request_key'], grant['artifact_ref'], grant['revision'], grant['goal'], grant['selection_json'], 'active', 1, now.isoformat()))
        for ref in json.loads(grant['selection_json']):
            operation_id = uuid.uuid4().hex
            job = conn.execute("INSERT INTO jobs(kind,dedupe_key,input_version,payload_json,state,attempts,max_attempts,run_after,updated_at) VALUES ('school',?,'1',?,'queued',0,5,?,?)", ('school:'+operation_id, dumps({'enrollment_id':eid,'unit_ref':ref}), now.isoformat(), now.isoformat())).lastrowid
            conn.execute('INSERT INTO school_unit_jobs VALUES (?,?,?,?)', (eid, ref, job, operation_id))
        return self._op_read_enrollment(conn, {'enrollment_id':eid}, now, None)

    def _op_read_enrollment(self, conn, a, now, text):
        e = self._enrollment(conn, a['enrollment_id'])
        selected = json.loads(e['selection_json'])
        done = {r[0] for r in conn.execute('SELECT unit_ref FROM school_records WHERE enrollment_id=?', (e['id'],))}
        remaining = [r for r in selected if r not in done]
        state = 'stale' if e['revision'] != e['current_revision'] else e['state']
        attempts = conn.execute('SELECT status,usage_refs_json,errors_json,unknowns_json FROM school_attempts WHERE enrollment_id=? ORDER BY recorded_at,rowid', (e['id'],)).fetchall()
        whole = conn.execute('SELECT count(*) FROM school_units WHERE owner=? AND artifact_ref=? AND revision=?', (self.owner,e['artifact_ref'],e['revision'])).fetchone()[0]
        return dict(enrollment_id=e['id'], title=e['title'], state=state, version=e['version'],
                    read_units=[r for r in selected if r in done], unread_units=remaining,
                    cursor=remaining[0] if remaining else None, range_complete=not remaining and state=='active',
                    book_complete=not remaining and len(selected)==whole and state=='active',
                    cost_status='unknown', cost_usd=None,
                    usage_refs=list(dict.fromkeys(ref for row in attempts for ref in json.loads(row['usage_refs_json']))),
                    last_status=attempts[-1]['status'] if attempts else 'not_started',
                    last_errors=['learning_execution_incomplete'] if attempts and json.loads(attempts[-1]['errors_json']) else [],
                    last_unknowns=json.loads(attempts[-1]['unknowns_json']) if attempts else [])

    def _op_claim_unit(self, conn, a, now, text):
        e = self._enrollment(conn, a['enrollment_id'], active=True)
        selected = json.loads(e['selection_json'])
        done = {r[0] for r in conn.execute('SELECT unit_ref FROM school_records WHERE enrollment_id=?', (e['id'],))}
        ref = a.get('unit_ref')
        if ref is not None:
            self._unit(conn, e, ref)
            if ref in done:
                return {'status':'already_committed'}
        else:
            ref = next((r for r in selected if r not in done), None)
        if ref is None:
            return {'status':'complete'}
        u = self._unit(conn, e, ref)
        job = conn.execute('SELECT j.*,m.operation_id FROM jobs j JOIN school_unit_jobs m ON m.job_id=j.id WHERE m.enrollment_id=? AND m.unit_ref=?', (e['id'], ref)).fetchone()
        if job['state'] == 'leased' and job['lease_until'] > now.isoformat():
            return {'status':'busy'}
        if job['attempts'] >= job['max_attempts']:
            return {'status':'failed', 'reason':'attempts_exhausted'}
        attempt = uuid.uuid4().hex
        until = (now+timedelta(seconds=300)).isoformat()
        conn.execute("UPDATE jobs SET state='leased',attempt_id=?,attempts=attempts+1,lease_until=?,updated_at=? WHERE id=?", (attempt,until,now.isoformat(),job['id']))
        return dict(status='claimed', enrollment_id=e['id'], source_ref=e['artifact_ref'], revision=e['revision'],
                    unit_ref=ref, locator=json.loads(u['locator_json']), attempt_id=attempt,
                    operation_id=job['operation_id'], lease_until=until)

    def _fence(self, conn, e, a, allow_committed=False):
        job = conn.execute('SELECT j.*,m.operation_id FROM jobs j JOIN school_unit_jobs m ON m.job_id=j.id WHERE m.enrollment_id=? AND m.unit_ref=?', (e['id'],a['unit_ref'])).fetchone()
        require(job is not None and job['operation_id'] == a.get('operation_id'), 'operation_mismatch')
        if allow_committed:
            record = conn.execute('SELECT * FROM school_attempts WHERE enrollment_id=? AND unit_ref=? AND attempt_id=?', (e['id'],a['unit_ref'],a.get('attempt_id'))).fetchone()
            if record is not None:
                require(record['attempt_id'] == a.get('attempt_id'), 'stale_attempt')
                return job
        require(job['state']=='leased' and job['attempt_id']==a.get('attempt_id') and job['lease_until']>self.clock().isoformat(), 'stale_attempt')
        return job

    def _op_read_unit(self, conn, a, now, text):
        e = self._enrollment(conn, a['enrollment_id'], active=True)
        self._fence(conn, e, a)
        return {'text':text}

    def _op_commit_unit(self, conn, a, now, text):
        e = self._enrollment(conn, a['enrollment_id'], active=True)
        u = self._unit(conn, e, a['unit_ref'])
        job = self._fence(conn, e, a, allow_committed=True)
        payload_hash = digest(dumps(a))
        old = conn.execute('SELECT * FROM school_attempts WHERE attempt_id=?', (a['attempt_id'],)).fetchone()
        if old:
            require(old['payload_hash'] == payload_hash, 'commit_payload_conflict')
            return {'committed':old['status']=='ok', 'duplicate':True, 'status':old['status']}
        status = a.get('status')
        require(status in ('ok','partial','unknown','failed'), 'invalid_execution_status')
        require(isinstance(a.get('evidence'), list) and isinstance(a.get('usage_refs'), list) and all(isinstance(s,str) for s in a['usage_refs']), 'invalid_execution_evidence')
        for field in ('errors','unknowns'):
            require(isinstance(a.get(field,[]),list) and len(a.get(field,[]))<=50 and all(isinstance(x,str) and len(x)<=2000 for x in a.get(field,[])), 'invalid_execution_metadata')
        note = None
        if status == 'ok':
            note = validate_note(a.get('note'), text, e['artifact_ref'], json.loads(u['locator_json']))
            note['unknowns'] = list(dict.fromkeys(note['unknowns'] + a.get('unknowns', [])))
        conn.execute('INSERT INTO school_attempts VALUES (?,?,?,?,?,?,?,?,?,?)', (a['attempt_id'],e['id'],a['unit_ref'],status,dumps(a['evidence']),dumps(a['usage_refs']),dumps(a.get('errors',[])),dumps(a.get('unknowns',[])),payload_hash,now.isoformat()))
        if note is not None:
            search = normalized(' '.join((e['title'],e['author'],e['aliases_json'],text,dumps(note))))
            conn.execute('INSERT INTO school_records VALUES (?,?,?,?,?,?,?)', (e['id'],a['unit_ref'],a['operation_id'],a['attempt_id'],dumps(note),search,now.isoformat()))
        conn.execute('UPDATE jobs SET state=?,lease_until=NULL,last_error=?,updated_at=? WHERE id=?', ('done' if note else 'queued',None if note else status,now.isoformat(),job['id']))
        return {'committed':note is not None, 'duplicate':False, 'status':status}

    def _op_manage(self, conn, a, now, text):
        e = self._enrollment(conn, a['enrollment_id'])
        operation = a.get('operation')
        require(operation in ('pause','resume','revoke'), 'invalid_manage_operation')
        require(e['state'] != 'revoked' or operation == 'revoke', 'revocation_is_final')
        state = {'pause':'paused','resume':'active','revoke':'revoked'}[operation]
        conn.execute('UPDATE school_enrollments SET state=?,version=version+1 WHERE id=?', (state,e['id']))
        conn.execute("UPDATE jobs SET state='queued',attempt_id=NULL,lease_until=NULL WHERE state='leased' AND id IN (SELECT job_id FROM school_unit_jobs WHERE enrollment_id=?)", (e['id'],))
        return self._op_read_enrollment(conn, a, now, text)

    def _query_records(self, a):
        query = a.get('query')
        require(isinstance(query,str) and 0 < len(query.strip()) <= 500, 'query_required')
        ids = a.get('enrollment_ids')
        require(ids is None or isinstance(ids,list) and len(ids)<=100 and all(isinstance(i,str) for i in ids), 'invalid_query_scope')
        limit = a.get('limit',10)
        require(type(limit) is int and 1<=limit<=50, 'invalid_query_limit')
        # Authorization is part of SQL, before reading candidate note/index text.
        sql = "SELECT r.*,e.artifact_ref,s.title,s.author FROM school_records r JOIN school_enrollments e ON e.id=r.enrollment_id JOIN school_artifacts s ON s.owner=e.owner AND s.artifact_ref=e.artifact_ref WHERE e.owner=? AND e.profile=? AND e.state='active' AND e.revision=s.revision"
        params = [self.owner,self.profile]
        if ids is not None:
            if not ids: return {'records':[], 'retrieval':'lexical'}
            sql += ' AND e.id IN ('+','.join('?' for _ in ids)+')'
            params.extend(ids)
        with self.store._lock:
            candidates = self.store.conn.execute(sql+' ORDER BY r.read_at,r.unit_ref',params).fetchall()
        # Search CPU work happens outside SQLite transactions/writer lock.
        query_text, query_terms = normalized(query), terms(query)
        matches = [row for row in candidates if query_text in row['search_text'] or
                   (query_terms and query_terms <= terms(row['search_text']))]
        records = []
        with self.store._lock:
            # A concurrent revoke/pause/revision update during matching must not
            # expose the earlier authorized snapshot. Recheck before returning.
            for row in matches:
                e = self._enrollment(self.store.conn, row['enrollment_id'])
                if e['state'] != 'active' or e['revision'] != e['current_revision']:
                    continue
                note = json.loads(row['note_json'])
                note.pop('source_ref', None)
                records.append(dict(title=row['title'],author=row['author'],locator=note['locator'],note=note))
                if len(records) >= limit:
                    break
        return {'records':records, 'retrieval':'lexical'}
