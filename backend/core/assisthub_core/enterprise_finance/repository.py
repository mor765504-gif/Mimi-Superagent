"""In-memory transactional fake; no database or production authority.

All mutation is serialized by the fake. A future Core adapter must perform the
same operations within the existing Core writer's transaction.
"""
from copy import deepcopy
from threading import RLock
from .revisions import require_current


class CurrentEvidenceUnavailable(ValueError):
    """Current revision has no completed sourced processing evidence."""


class FakeRepository:
    def __init__(self):
        self._lock = RLock()
        self._documents = {}
        self._jobs = {}

    def create_revision(self, document_id, expected, revision, cells):
        with self._lock:
            doc = self._documents.get(document_id)
            require_current(None if doc is None else doc['current'], expected)
            if not isinstance(revision, str) or not revision.strip() or revision != revision.strip():
                raise ValueError('invalid revision')
            if doc is not None and revision in doc['revisions']:
                raise ValueError('revision already exists')
            if doc is None:
                doc = {'current': None, 'revisions': {}}
                self._documents[document_id] = doc
            doc['revisions'][revision] = deepcopy(cells)
            doc['current'] = revision

    def read_revision(self, document_id, revision):
        with self._lock:
            return deepcopy(self._documents[document_id]['revisions'][revision])

    def begin(self, key, document_id, revision):
        with self._lock:
            doc = self._documents[document_id]
            require_current(doc['current'], revision)
            job = self._jobs.get(key)
            if job:
                if (job['document_id'], job['revision']) != (document_id, revision):
                    raise ValueError('idempotency key reused')
                if job['state'] == 'complete':
                    return deepcopy(job)
                job['attempt'] += 1
            else:
                job = dict(document_id=document_id, revision=revision, attempt=1, state='running', result=None)
                self._jobs[key] = job
            return deepcopy(job)

    def complete(self, key, attempt, result):
        with self._lock:
            job = self._jobs[key]
            require_current(self._documents[job['document_id']]['current'], job['revision'])
            if job['state'] != 'running' or job['attempt'] != attempt:
                raise ValueError('stale attempt')
            if isinstance(result, dict):
                from .jobs import validate_sourced_result
                validate_sourced_result(result, key, attempt, job['document_id'], job['revision'], self._documents[job['document_id']]['revisions'][job['revision']])
            job['result'] = deepcopy(result)
            job['state'] = 'complete'
            return deepcopy(job)


class SQLiteRepository:
    """Use the existing Core Store connection and writer lock; never open a DB.

    By default each operation owns the writer lock and transaction. Callers
    already holding the lock must use caller_owned=True and start a transaction;
    they retain responsibility for its commit or rollback. Never share an
    instance in caller-owned mode with code outside that protected scope.
    """
    def __init__(self, store, *, caller_owned=False):
        self.store = store
        self.caller_owned = caller_owned

    def _guard(self):
        from contextlib import nullcontext
        return nullcontext() if self.caller_owned else self.store._lock

    def _transaction(self):
        from contextlib import contextmanager
        @contextmanager
        def scope():
            with self._guard():
                conn = self.store.conn
                nested = conn.in_transaction
                if self.caller_owned and not nested:
                    raise RuntimeError('caller-owned mode requires an active transaction and writer lock')
                conn.execute('SAVEPOINT finance_operation' if nested else 'BEGIN IMMEDIATE')
                try:
                    yield conn
                    conn.execute('RELEASE SAVEPOINT finance_operation' if nested else 'COMMIT')
                except BaseException:
                    if nested:
                        conn.execute('ROLLBACK TO SAVEPOINT finance_operation')
                        conn.execute('RELEASE SAVEPOINT finance_operation')
                    else:
                        conn.execute('ROLLBACK')
                    raise
        return scope()

    @staticmethod
    def _json(value):
        import json
        return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)

    @staticmethod
    def _job(row):
        import json
        if row is None:
            raise KeyError('job')
        return dict(document_id=row[0], revision=row[1], attempt=row[2], state=row[3], result=None if row[4] is None else json.loads(row[4]))

    def create_revision(self, document_id, expected, revision, cells):
        if not isinstance(revision, str) or not revision.strip() or revision != revision.strip():
            raise ValueError('invalid revision')
        with self._transaction() as conn:
            row = conn.execute('SELECT current_revision FROM finance_documents WHERE document_id=?', (document_id,)).fetchone()
            require_current(row[0] if row else None, expected)
            if conn.execute('SELECT 1 FROM finance_revisions WHERE document_id=? AND revision=?', (document_id, revision)).fetchone():
                raise ValueError('revision already exists')
            conn.execute('INSERT INTO finance_revisions VALUES (?,?,?)', (document_id, revision, self._json(cells)))
            if row:
                conn.execute('UPDATE finance_documents SET current_revision=? WHERE document_id=?', (revision, document_id))
            else:
                conn.execute('INSERT INTO finance_documents VALUES (?,?)', (document_id, revision))

    def read_revision(self, document_id, revision):
        with self._guard():
            if self.caller_owned and not self.store.conn.in_transaction:
                raise RuntimeError('caller-owned mode requires an active transaction and writer lock')
            return self._read_revision_locked(document_id, revision)

    def _read_revision_locked(self, document_id, revision):
        """Read on the existing connection while the caller holds the guard."""
        import json
        row = self.store.conn.execute('SELECT cells_json FROM finance_revisions WHERE document_id=? AND revision=?', (document_id, revision)).fetchone()
        if row is None:
            raise KeyError(revision)
        return json.loads(row[0])

    def read_completed_evidence(self, document_id, revision, job_key=None):
        """Select exactly one completed sourced result for the current revision."""
        import json
        from .jobs import validate_sourced_result
        with self._guard():
            if self.caller_owned and not self.store.conn.in_transaction:
                raise RuntimeError('caller-owned mode requires an active transaction and writer lock')
            conn = self.store.conn
            doc = conn.execute('SELECT current_revision FROM finance_documents WHERE document_id=?', (document_id,)).fetchone()
            if doc is None:
                raise KeyError(document_id)
            require_current(doc[0], revision)
            cells = self._read_revision_locked(document_id, revision)
            rows = conn.execute("SELECT job_key,document_id,revision,attempt,state,result_json FROM finance_jobs WHERE document_id=? AND revision=? AND state='complete'", (document_id, revision)).fetchall()
            if job_key is not None:
                rows = [row for row in rows if row[0] == job_key]
            else:
                rows = [row for row in rows if isinstance(json.loads(row[5]), dict) and json.loads(row[5]).get('type') == 'sourced-evidence/1']
            if not rows:
                raise CurrentEvidenceUnavailable('completed evidence unavailable')
            if len(rows) != 1:
                raise ValueError('completed evidence ambiguous')
            row = rows[0]
            return validate_sourced_result(json.loads(row[5]), row[0], row[3], document_id, revision, cells)

    def lookup_edit(self, request_key):
        """Return a committed receipt after reopen, or None if absent."""
        import json
        with self._guard():
            if self.caller_owned and not self.store.conn.in_transaction:
                raise RuntimeError('caller-owned mode requires an active transaction and writer lock')
            row = self.store.conn.execute('SELECT receipt_json FROM finance_edit_receipts WHERE request_key=?', (request_key,)).fetchone()
            return None if row is None else json.loads(row[0])

    def edit_cell(self, request):
        import json
        from uuid import uuid4
        coords = ('page', 'table', 'row', 'column')
        locator = {k: request['cell'][k] for k in coords}
        identity = dict(document_id=request['document_id'], revision=request['revision'], cell=locator, text=request['text'])
        request_json = self._json(identity)
        with self._transaction() as conn:
            row = conn.execute('SELECT request_json,receipt_json FROM finance_edit_receipts WHERE request_key=?', (request['request_key'],)).fetchone()
            if row:
                if row[0] != request_json:
                    raise ValueError('idempotency key reused')
                return json.loads(row[1])
            doc = conn.execute('SELECT current_revision FROM finance_documents WHERE document_id=?', (request['document_id'],)).fetchone()
            if doc is None:
                raise KeyError(request['document_id'])
            require_current(doc[0], request['revision'])
            row = conn.execute('SELECT cells_json FROM finance_revisions WHERE document_id=? AND revision=?', (request['document_id'], request['revision'])).fetchone()
            if row is None:
                raise KeyError(request['revision'])
            cells = json.loads(row[0])
            matches = [c for c in cells if all(c[k] == locator[k] for k in coords)]
            if len(matches) != 1:
                raise ValueError('cell locator not found or ambiguous')
            revision = str(uuid4())
            for cell in cells:
                cell['revision'] = revision
            matches[0]['text'] = request['text']
            matches[0]['verification_status'] = 'unverified'
            receipt = dict(request_key=request['request_key'], document_id=request['document_id'], base_revision=request['revision'], cell=locator, applied=True, revision=revision)
            conn.execute('INSERT INTO finance_revisions VALUES (?,?,?)', (request['document_id'], revision, self._json(cells)))
            conn.execute('UPDATE finance_documents SET current_revision=? WHERE document_id=?', (revision, request['document_id']))
            conn.execute('INSERT INTO finance_edit_receipts VALUES (?,?,?)', (request['request_key'], request_json, self._json(receipt)))
            return receipt

    def begin(self, key, document_id, revision):
        with self._transaction() as conn:
            doc = conn.execute('SELECT current_revision FROM finance_documents WHERE document_id=?', (document_id,)).fetchone()
            if doc is None:
                raise KeyError(document_id)
            require_current(doc[0], revision)
            row = conn.execute('SELECT document_id,revision,attempt,state,result_json FROM finance_jobs WHERE job_key=?', (key,)).fetchone()
            if row:
                job = self._job(row)
                if (job['document_id'], job['revision']) != (document_id, revision):
                    raise ValueError('idempotency key reused')
                if job['state'] == 'complete':
                    return job
                conn.execute("UPDATE finance_attempts SET state='interrupted' WHERE job_key=? AND attempt=?", (key, job['attempt']))
                attempt = job['attempt'] + 1
                conn.execute("UPDATE finance_jobs SET attempt=?,state='running' WHERE job_key=?", (attempt, key))
            else:
                attempt = 1
                conn.execute("INSERT INTO finance_jobs VALUES (?,?,?,?, 'running', NULL)", (key, document_id, revision, attempt))
            conn.execute("INSERT INTO finance_attempts VALUES (?,?,'running')", (key, attempt))
            return dict(document_id=document_id, revision=revision, attempt=attempt, state='running', result=None)

    def complete(self, key, attempt, result):
        with self._transaction() as conn:
            job = self._job(conn.execute('SELECT document_id,revision,attempt,state,result_json FROM finance_jobs WHERE job_key=?', (key,)).fetchone())
            current = conn.execute('SELECT current_revision FROM finance_documents WHERE document_id=?', (job['document_id'],)).fetchone()
            require_current(current[0], job['revision'])
            if job['state'] != 'running' or job['attempt'] != attempt:
                raise ValueError('stale attempt')
            if isinstance(result, dict):
                import json
                from .jobs import validate_sourced_result
                row = conn.execute('SELECT cells_json FROM finance_revisions WHERE document_id=? AND revision=?', (job['document_id'], job['revision'])).fetchone()
                validate_sourced_result(result, key, attempt, job['document_id'], job['revision'], json.loads(row[0]))
            conn.execute("UPDATE finance_jobs SET state='complete',result_json=? WHERE job_key=?", (self._json(result), key))
            conn.execute("UPDATE finance_attempts SET state='complete' WHERE job_key=? AND attempt=?", (key, attempt))
            job.update(state='complete', result=deepcopy(result))
            return job

    def lookup_initial_import(self, identity, intent_json, document_id):
        """Read a receipt only inside a caller-authorized Core transaction.

        This primitive is not an authorization boundary. Verify the historical
        sourced result independently; newer manual revisions are permitted.
        """
        import json
        from .answers import evidence_digest
        from .jobs import validate_sourced_result
        if not self.caller_owned or not self.store.conn.in_transaction:
            raise RuntimeError('initial_import_requires_caller_transaction')
        conn = self.store.conn
        row = conn.execute('SELECT intent_json,document_id,revision,job_key,attempt,evidence_digest '
            'FROM finance_initial_import_receipts WHERE customer=? AND principal=? AND profile=? AND request_key=?', identity).fetchone()
        if row is None:
            return None
        stored_intent, doc, revision, job_key, attempt, digest = row
        if stored_intent != intent_json or doc != document_id:
            raise ValueError('initial_import_key_conflict')
        document = conn.execute('SELECT 1 FROM finance_documents WHERE document_id=?', (doc,)).fetchone()
        cells = conn.execute('SELECT cells_json FROM finance_revisions WHERE document_id=? AND revision=?', (doc, revision)).fetchone()
        job = conn.execute('SELECT document_id,revision,attempt,state,result_json FROM finance_jobs WHERE job_key=?', (job_key,)).fetchone()
        attempts = conn.execute('SELECT attempt,state FROM finance_attempts WHERE job_key=?', (job_key,)).fetchall()
        if (not document or not cells or not job or tuple(job[:4]) != (doc,revision,attempt,'complete')
                or [tuple(x) for x in attempts] != [(attempt,'complete')]
                or attempt != 1 or job[4] is None):
            raise ValueError('initial_import_partial_state')
        try:
            evidence = validate_sourced_result(json.loads(job[4]), job_key, attempt, doc, revision, json.loads(cells[0]))
            if evidence_digest(evidence) != digest:
                raise ValueError('initial_import_digest_mismatch')
        except (ValueError, TypeError, KeyError) as exc:
            raise ValueError('initial_import_invalid_evidence') from exc
        return dict(document_id=doc, revision=revision, state='COMPLETE', attempt=attempt, digest=digest)

    def record_initial_import(self, identity, intent_json, document_id, revision, job_key, attempt, digest):
        """Insert and verify the receipt in the same protected transaction."""
        if not self.caller_owned or not self.store.conn.in_transaction:
            raise RuntimeError('initial_import_requires_caller_transaction')
        self.store.conn.execute('INSERT INTO finance_initial_import_receipts VALUES (?,?,?,?,?,?,?,?,?,?)',
                                tuple(identity) + (intent_json, document_id, revision, job_key, attempt, digest))
        return self.lookup_initial_import(identity, intent_json, document_id)
