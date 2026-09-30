"""Trusted Core service. Owner/profile/chat are bound by the host, never model args.

No network/model/file I/O in SQL transactions. Adoption uses Store.put_blob outside
our transaction then fences again: cancellation can leave unreferenced bytes, never
an authorized artifact. CoreServiceHost provides bounded base64 transport on the Core socket.
"""
import uuid
from datetime import datetime, timezone
from .repository import transaction, dumps, loads


class ResourceError(ValueError):
    pass


def require(condition, code):
    if not condition:
        raise ResourceError(code)


def uid():
    return uuid.uuid4().hex


class ResourceService:
    OPERATIONS = frozenset(('start_ebook_request', 'read_ebook_request', 'record_candidates',
        'prepare_acquisition', 'adopt_artifact', 'read_artifact', 'cancel_request',
        'claim_delivery', 'check_delivery', 'record_delivery', 'read_delivery', 'delivery_readback_target'))

    def __init__(self, store, owner, profile, chat, clock=None):
        require(all(isinstance(x, str) and x for x in (owner, profile, chat)), 'identity_required')
        self.store, self.owner, self.profile, self.chat = store, owner, profile, chat
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def call(self, operation, args):
        require(operation in self.OPERATIONS, 'unknown_resource_operation')
        require(isinstance(args, dict) and not ({'owner','profile','chat','path','blob_sha'} & args.keys()), 'untrusted_context')
        a = dict(args)
        if operation == 'adopt_artifact':
            # Rejection before allocating bytes, followed by a second fence after I/O.
            with transaction(self.store):
                self._acquisition(a)
            content = a.pop('content')
            require(isinstance(content, bytes) and 0 < len(content) <= 100 * 1024 * 1024, 'resource_limit')
            require(a.get('media_type') in ('application/pdf', 'application/epub+zip'), 'unsupported_type')
            self._verification(a.get('verification'))
            a['_blob'] = self.store.put_blob(content, a['media_type'])
        with transaction(self.store):
            return getattr(self, '_'+operation)(a)

    @property
    def conn(self):
        return self.store.conn

    def now(self):
        return self.clock().isoformat()

    def request(self, rid, active=False, version=None):
        r = self.conn.execute('SELECT * FROM resource_requests WHERE id=? AND owner=? AND profile=?',
                              (rid, self.owner, self.profile)).fetchone()
        require(r is not None, 'request_unavailable')
        if active:
            require(r['status'] != 'cancelled', 'request_cancelled')
        if version is not None:
            require(r['version'] == version, 'version_conflict')
        return r

    def key(self, a):
        k = a.get('request_key')
        require(isinstance(k, str) and 0 < len(k) <= 256, 'request_key_required')
        return k

    def _start_ebook_request(self, a):
        key = self.key(a)
        q = a.get('query')
        require(isinstance(q, dict) and (q.get('title') or q.get('isbn')), 'query_required')
        encoded = dumps(q)
        require(len(encoded) <= 32000, 'query_limit')
        row = self.conn.execute('SELECT * FROM resource_requests WHERE owner=? AND profile=? AND request_key=?',
                                (self.owner, self.profile, key)).fetchone()
        if row:
            require(row['query_json'] == encoded, 'idempotency_conflict')
            return self._read_ebook_request({'request_id':row['id']})
        rid, now = uid(), self.now()
        self.conn.execute('INSERT INTO resource_requests VALUES (?,?,?,?,?,?,?,?,?)',
            (rid,self.owner,self.profile,key,encoded,'unknown',1,now,now))
        return self._read_ebook_request({'request_id':rid})

    def _read_ebook_request(self, a):
        r = self.request(a['request_id'])
        s = self.conn.execute('SELECT * FROM resource_snapshots WHERE request_id=? ORDER BY version DESC LIMIT 1', (r['id'],)).fetchone()
        result = {'request_id':r['id'], 'query':loads(r['query_json']), 'status':r['status'], 'version':r['version'],
                  'candidates':loads(s['candidates_json']) if s else None,
                  'sources':loads(s['sources_json']) if s else None}
        if a.get('view') == 'history':
            result['history'] = [dict(version=x['version'], candidates=loads(x['candidates_json']), sources=loads(x['sources_json']))
                for x in self.conn.execute('SELECT * FROM resource_snapshots WHERE request_id=? ORDER BY version', (r['id'],))]
        return result

    def _record_candidates(self, a):
        r = self.request(a['request_id'], active=True, version=a['expected_version'])
        candidates, sources = a['candidates'], a['sources']
        require(isinstance(candidates,list) and len(candidates)<=500 and isinstance(sources,list), 'invalid_snapshot')
        ids = set()
        for c in candidates:
            require(isinstance(c,dict) and isinstance(c.get('candidate_id'),str) and c['candidate_id'] not in ids, 'invalid_candidate')
            require(c.get('access_kind') in ('direct_download','borrow','preview','purchase','login_required','metadata_only','unknown'), 'invalid_access')
            ids.add(c['candidate_id'])
        status = a.get('status', 'unknown')
        require(status in ('ok','partial','unknown','failed'), 'invalid_status')
        require(len(dumps([candidates,sources]))<=2000000, 'snapshot_limit')
        version = r['version']+1
        self.conn.execute('INSERT INTO resource_snapshots VALUES (?,?,?,?,?)', (r['id'],version,dumps(candidates),dumps(sources),self.now()))
        self.conn.execute('UPDATE resource_requests SET version=?,status=?,updated_at=? WHERE id=?', (version,status,self.now(),r['id']))
        return self._read_ebook_request({'request_id':r['id']})

    def _prepare_acquisition(self, a):
        r = self.request(a['request_id'], active=True)
        key = self.key(a)
        old = self.conn.execute('SELECT * FROM resource_acquisitions WHERE request_id=? AND request_key=?',(r['id'],key)).fetchone()
        if old:
            require(old['candidate_id']==a['candidate_id'] and old['candidate_version']==a['expected_candidate_version'], 'idempotency_conflict')
            return self._acquisition_view(old)
        self.request(r['id'], version=a['expected_candidate_version'])
        s = self.conn.execute('SELECT candidates_json FROM resource_snapshots WHERE request_id=? AND version=?',(r['id'],r['version'])).fetchone()
        require(s is not None, 'candidate_unavailable')
        c = next((c for c in loads(s[0]) if c['candidate_id']==a['candidate_id']), None)
        require(c is not None, 'candidate_unavailable')
        if c['access_kind'] != 'direct_download':
            return {'status':'needs_user','access_kind':c['access_kind'], 'reason':'source_does_not_offer_direct_download'}
        require(bool(c.get('download_url')) and bool(c.get('source_refs')), 'download_evidence_required')
        aid = uid()
        self.conn.execute('INSERT INTO resource_acquisitions VALUES (?,?,?,?,?,?,?,NULL)',
                          (aid,r['id'],key,c['candidate_id'],r['version'],dumps(c),'prepared'))
        return self._acquisition_view(self.conn.execute('SELECT * FROM resource_acquisitions WHERE id=?',(aid,)).fetchone())

    def _acquisition_view(self, row):
        return {'acquisition_id':row['id'], 'request_id':row['request_id'], 'status':row['status'],
                'candidate':loads(row['candidate_json']), 'artifact_id':row['artifact_id']}

    def _acquisition(self, a):
        row = self.conn.execute('SELECT * FROM resource_acquisitions WHERE id=?',(a['acquisition_id'],)).fetchone()
        require(row is not None,'acquisition_unavailable')
        self.request(row['request_id'], active=True, version=row['candidate_version'])
        return row

    def _verification(self, v):
        require(isinstance(v,dict) and v.get('format_integrity')=='valid', 'invalid_format')
        require(v.get('identity_status') in ('matched','uncertain','mismatch'), 'invalid_identity')
        require(v.get('completeness_status') in ('full','partial','unknown'), 'invalid_completeness')
        require(bool(v.get('evidence')), 'verification_evidence_required')

    def _adopt_artifact(self, a):
        acq = self._acquisition(a)
        if acq['artifact_id']:
            old = self._read_artifact({'artifact_id':acq['artifact_id']})
            require(old['sha256']==a['_blob']['sha256'], 'idempotency_conflict')
            return old
        c = loads(acq['candidate_json'])
        v = dict(a['verification'])
        self._verification(v)
        if c.get('completeness_status')=='partial':
            v['completeness_status']='partial'
        artifact = uid()
        self.conn.execute('INSERT INTO resource_artifacts VALUES (?,?,?,?,?,?,?,?,?,?)',
            (artifact,acq['request_id'],acq['id'],a['_blob']['sha256'],a['media_type'],a['_blob']['bytes'],
             c.get('edition_id') if v['identity_status']=='matched' else None,dumps(c),dumps(v),self.now()))
        self.conn.execute("UPDATE resource_acquisitions SET status='adopted',artifact_id=? WHERE id=?", (artifact,acq['id']))
        return self._read_artifact({'artifact_id':artifact})

    def _artifact(self, aid, active=False):
        row = self.conn.execute('SELECT * FROM resource_artifacts WHERE id=?',(aid,)).fetchone()
        require(row is not None, 'artifact_unavailable')
        self.request(row['request_id'],active=active)
        return row

    def _read_artifact(self, a):
        r = self._artifact(a['artifact_id'])
        return {'artifact_id':r['id'],'request_id':r['request_id'],'sha256':r['blob_sha'],
                'media_type':r['media_type'],'bytes':r['bytes'],'edition_id':r['edition_id'],
                'verification':loads(r['verification_json'])}

    def artifact_content(self, artifact_id):
        """Trusted adapter boundary; public tools must never return the blob path."""
        from pathlib import Path
        import hashlib
        with transaction(self.store):
            r = self._artifact(artifact_id, active=True)
            sha, size = r['blob_sha'], r['bytes']
        data = (Path(self.store.blob_dir)/sha).read_bytes()
        require(len(data)==size and hashlib.sha256(data).hexdigest()==sha, 'blob_integrity_failed')
        return data

    def _cancel_request(self, a):
        r = self.request(a['request_id'])
        if r['status']!='cancelled':
            self.conn.execute("UPDATE resource_requests SET status='cancelled',version=version+1,updated_at=? WHERE id=?",(self.now(),r['id']))
        return self._read_ebook_request({'request_id':r['id']})

    def _delivery(self, did):
        r = self.conn.execute('SELECT * FROM resource_deliveries WHERE id=?',(did,)).fetchone()
        require(r is not None,'delivery_unavailable')
        self._artifact(r['artifact_id'])
        require(r['target_chat']==self.chat, 'chat_mismatch')
        return r

    def _delivery_view(self, d):
        return {'delivery_id':d['id'],'artifact_id':d['artifact_id'],'status':d['status'],
                'message_id':d['message_id'], 'device_opened':'unknown'}

    def _claim_delivery(self, a):
        artifact=self._artifact(a['artifact_id'],active=True)
        require(loads(artifact['verification_json'])['identity_status']!='mismatch', 'identity_mismatch')
        require(a.get('target','current_chat')=='current_chat', 'current_chat_only')
        key = self.key(a)
        old = self.conn.execute('SELECT * FROM resource_deliveries WHERE artifact_id=? AND (request_key=? OR (target_chat=? AND status IN (\'unknown\',\'sent\'))) ORDER BY created_at LIMIT 1',
                               (a['artifact_id'],key,self.chat)).fetchone()
        if old:
            require(old['target_chat']==self.chat, 'idempotency_conflict')
            return dict(self._delivery_view(old),claimed=False)
        # A new acquisition/request can create another artifact for the same
        # bytes. Its unresolved or successful send still fences this scope.
        # Keep the artifact/key check above first, including cross-chat conflicts.
        old = self.conn.execute('''SELECT d.* FROM resource_deliveries d
            JOIN resource_artifacts a ON a.id=d.artifact_id
            JOIN resource_requests r ON r.id=a.request_id
            WHERE a.blob_sha=? AND r.owner=? AND r.profile=? AND d.target_chat=?
              AND d.status IN ('unknown','sent')
            ORDER BY d.created_at LIMIT 1''',
            (artifact['blob_sha'],self.owner,self.profile,self.chat)).fetchone()
        if old:
            return dict(self._delivery_view(old),claimed=False)
        did, now = uid(), self.now()
        self.conn.execute("INSERT INTO resource_deliveries VALUES (?,?,?,?,'unknown',NULL,NULL,?,?)", (did,a['artifact_id'],key,self.chat,now,now))
        return dict(self._delivery_view(self._delivery(did)),claimed=True)

    def _check_delivery(self, a):
        d = self._delivery(a['delivery_id'])
        self._artifact(d['artifact_id'],active=True)
        require(d['status']=='unknown','delivery_already_resolved')
        return {'target_chat':self.chat, 'artifact_id':d['artifact_id']}

    def _delivery_readback_target(self, a):
        # Readback is not a send permit. Cancellation must not erase evidence of
        # an earlier external effect or block its reconciliation.
        d=self._delivery(a['delivery_id'])
        return {'target_chat':self.chat, 'artifact_id':d['artifact_id']}

    def _read_delivery(self, a):
        return self._delivery_view(self._delivery(a['delivery_id']))

    def _record_delivery(self, a):
        d = self._delivery(a['delivery_id'])
        status = a['status']
        require(status in ('sent','unknown','failed'),'invalid_delivery_status')
        if d['status']!='unknown':
            require(status==d['status'] and a.get('message_id')==d['message_id'],'delivery_already_resolved')
            return self._delivery_view(d)
        evidence = a.get('evidence')
        if status != 'unknown':
            require(isinstance(evidence,dict) and evidence.get('delivery_id')==d['id'] and evidence.get('chat_id')==self.chat
                    and bool(evidence.get('evidence_ref')), 'delivery_evidence_required')
            if status=='sent':
                require(bool(a.get('message_id')) and evidence.get('message_id')==a['message_id'],'message_id_required')
            else:
                require(evidence.get('outcome')=='not_delivered' and not a.get('message_id'),'negative_readback_required')
        self.conn.execute('UPDATE resource_deliveries SET status=?,message_id=?,evidence_json=?,updated_at=? WHERE id=?',
                          (status,a.get('message_id'),dumps(evidence),self.now(),d['id']))
        return self._delivery_view(self._delivery(d['id']))
