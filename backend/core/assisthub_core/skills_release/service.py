"""P6 local service, constructed inside the existing single-writer Core process.

Host-only confirmation and scenario ports are not model tools. No public MCP approval
entrypoint is installed here. The coordinator wires trusted ingress and P5/P2 later.
Only DB work takes Store._lock; reader, harness and publisher calls run outside it.
"""
from contextlib import contextmanager
from datetime import timedelta
import json
import threading
import time
from typing import Protocol

from .. import actions, contracts
from adapters.secretary_school.skills import candidate, digest, identifier, validate


class ConfirmationPort(Protocol):
    def verify(self, confirmation, binding_hash: str) -> bool:
        """Verify authenticated explicit user confirmation of the displayed hash.

        A model string or model-provided approval object must never satisfy this.
        """
        ...


class SkillReleaseService:
    def __init__(self, store, records, tools, scenarios, confirmations, publisher, profiles, *, clock=None,
                 consumer_changed=None):
        self.store, self.records, self.tools = store, records, frozenset(tools)
        self.scenarios, self.confirmations, self.publisher = scenarios, confirmations, publisher
        self.profiles = frozenset(identifier(p) for p in profiles)
        self.consumer_changed = consumer_changed
        # Optional clock returns monotonic seconds, not a replacement host datetime.
        self._clock = clock if clock is not None else time.monotonic
        # Shared by all service instances in the one Core writer process. A live
        # apply must finish before recovery can release its persistent target locks.
        with store._lock:
            if not hasattr(store, '_skill_release_executor_lock'):
                store._skill_release_executor_lock = threading.Lock()
            self._executor_lock = store._skill_release_executor_lock

    def _notify_consumer(self):
        # Cache invalidation is advisory. Durable publication/revocation never
        # becomes a retryable side effect because an in-process cache failed.
        # The read adapter independently verifies current Core state every time.
        if self.consumer_changed is not None:
            try:
                self.consumer_changed()
            except Exception:
                import logging
                logging.getLogger(__name__).warning('skill_consumer_refresh_unavailable')

    @contextmanager
    def _tx(self):
        with self.store._lock:
            conn = self.store.conn
            if conn.in_transaction:
                raise RuntimeError('nested release transaction')
            conn.execute('BEGIN IMMEDIATE')
            try:
                yield conn
                conn.execute('COMMIT')
            except BaseException:
                conn.execute('ROLLBACK')
                raise

    def _get(self, conn, skill, version=None):
        row = conn.execute('SELECT candidate_json, state FROM secretary_skill_candidates WHERE skill_id=? '
                           + ('ORDER BY version DESC LIMIT 1' if version is None else 'AND version=?'),
                           (skill,) if version is None else (skill, version)).fetchone()
        if not row:
            raise ValueError('candidate not found')
        result = json.loads(row[0])
        result['state'] = row[1]
        return result

    @staticmethod
    def _artifact_hash(draft):
        return digest({k: draft[k] for k in ('document', 'version', 'content_hash', 'sources', 'validation')})

    def _sources_active(self, conn, draft):
        return all(not conn.execute('SELECT 1 FROM secretary_skill_revoked_sources WHERE source_id=?',
                                    (record['source_id'],)).fetchone() for record in draft['sources'].values())

    def save(self, document):
        # External reads and scenario execution cannot be inside SQLite transactions.
        with self._tx() as conn:
            row = conn.execute('SELECT MAX(version) FROM secretary_skill_candidates WHERE skill_id=?',
                               (document.get('skill_id'),)).fetchone()
            version = (row[0] or 0) + 1
        draft = validate(candidate(document, version), self.records, self.tools, self.scenarios)
        with self._tx() as conn:
            if draft['state'] == 'tested' and not self._sources_active(conn, draft):
                draft['state'] = 'needs_review'
            conn.execute('INSERT INTO secretary_skill_candidates VALUES (?,?,?,?,?)',
                         (document['skill_id'], version, draft['content_hash'],
                          json.dumps(draft, ensure_ascii=False), draft['state']))
        self._notify_consumer()
        return draft

    def stage(self, skill, version, profiles, now, *, operation='publish', request_generation=0):
        if type(request_generation) is not int or request_generation < 0:
            raise ValueError('invalid request generation')
        profiles = sorted(set(profiles))
        if not profiles or not set(profiles) <= self.profiles or operation not in ('publish', 'revoke'):
            raise ValueError('invalid release scope')
        with self._tx() as conn:
            draft = self._get(conn, skill, version)
            if operation == 'publish':
                if self._get(conn, skill)['version'] != version or draft['state'] not in ('tested', 'awaiting_approval', 'approved', 'published'):
                    raise ValueError('candidate not ready')
                if not self._sources_active(conn, draft):
                    raise ValueError('source revoked')
            heads = {p: self._head(conn, p, skill) for p in profiles}
            if operation == 'revoke' and any(h is None or h['version'] != version for h in heads.values()):
                raise ValueError('not current version')
            payload = {'skill_id': skill, 'version': version, 'content_hash': draft['content_hash'],
                       'artifact_hash': self._artifact_hash(draft),
                       'profiles': profiles, 'operation': operation, 'expected_heads': heads,
                       'request_generation': request_generation}
            if operation == 'revoke':
                payload['restore_targets'] = {p: self._restore_binding(
                    self._prior(conn, p, skill, heads[p], version)) for p in profiles}
            result = actions.stage_action(conn, {'action_type': 'secretary_skill_publish',
                                                'target': skill, 'payload': payload}, now)['action']
            conn.execute('INSERT OR IGNORE INTO secretary_skill_proposals VALUES (?,?)',
                         (result['id'], result['body_hash']))
            if operation == 'publish' and result['state'] == 'staged':
                conn.execute("UPDATE secretary_skill_candidates SET state='awaiting_approval' WHERE skill_id=? AND version=?",
                             (skill, version))
            return result

    def approve(self, action_id, confirmation, now):
        with self._tx() as conn:
            action = actions._row(conn, action_id)
            staged = conn.execute('SELECT binding_hash FROM secretary_skill_proposals WHERE action_id=?', (action_id,)).fetchone()
            if not action or not staged or staged[0] != action['body_hash']:
                raise PermissionError('not a validated skill proposal')
        if not action or action['action_type'] != 'secretary_skill_publish':
            raise ValueError('not a skill action')
        if self.confirmations.verify(confirmation, action['body_hash']) is not True:
            raise PermissionError('explicit authenticated user confirmation required')
        with self._tx() as conn:
            current = actions._row(conn, action_id)
            if current['body_hash'] != action['body_hash'] or contracts.content_hash(current['payload']) != action['body_hash']:
                raise ValueError('payload changed')
            result = actions._approve_staged_action(conn, current, {'kind': 'explicit'}, now)
            if result['applied']:
                conn.execute('INSERT INTO secretary_skill_approvals VALUES (?,?,?)',
                             (action_id, action['body_hash'], now.isoformat()))
                if action['payload']['operation'] == 'publish':
                    conn.execute("UPDATE secretary_skill_candidates SET state='approved' WHERE skill_id=? AND version=?",
                                 (action['payload']['skill_id'], action['payload']['version']))
            return result

    @staticmethod
    def _head(conn, profile, skill):
        row = conn.execute('SELECT action_id,version,content_hash FROM secretary_skill_heads WHERE profile=? AND skill_id=?',
                           (profile, skill)).fetchone()
        return None if row is None or row[1] is None else dict(zip(('action_id', 'version', 'content_hash'), row))

    @classmethod
    def _restore_binding(cls, draft):
        return None if draft is None else {
            'version': draft['version'], 'content_hash': draft['content_hash'],
            'artifact_hash': cls._artifact_hash(draft)}

    def _prior(self, conn, profile, skill, head, withdrawing_version):
        # Withdrawals are profile-scoped; source invalidation remains global.
        while head:
            row = conn.execute('SELECT plan_json FROM secretary_skill_releases WHERE action_id=?', (head['action_id'],)).fetchone()
            if not row:
                return None
            plan = json.loads(row[0])
            head = plan['expected_heads'][profile]
            if head:
                draft = self._get(conn, skill, head['version'])
                withdrawn = conn.execute('SELECT 1 FROM secretary_skill_withdrawals WHERE profile=? AND skill_id=? AND version=?',
                                         (profile, skill, head['version'])).fetchone()
                if head['version'] != withdrawing_version and not withdrawn and draft['state'] in ('tested', 'awaiting_approval', 'approved', 'published', 'revoked') and self._sources_active(conn, draft):
                    return draft
        return None

    def _plan(self, conn, action, now):
        p = action['payload']
        proof = conn.execute('SELECT binding_hash FROM secretary_skill_approvals WHERE action_id=?', (action['id'],)).fetchone()
        if action['state'] != 'approved' or not proof or proof[0] != action['body_hash']:
            raise PermissionError('not explicitly approved')
        if (action['approval'] or {}).get('binding_hash') != action['body_hash'] or contracts.content_hash(p) != action['body_hash']:
            raise PermissionError('approval does not match payload')
        if not action['expires_at'] or action['expires_at'] <= actions._utc(now):
            raise PermissionError('expired')
        if not set(p['profiles']) <= self.profiles:
            raise PermissionError('scope changed')
        draft = self._get(conn, p['skill_id'], p['version'])
        if draft['content_hash'] != p['content_hash'] or self._artifact_hash(draft) != p['artifact_hash']:
            raise PermissionError('candidate changed')
        if p['operation'] == 'publish' and (self._get(conn, p['skill_id'])['version'] != p['version'] or
                                              draft['state'] not in ('approved', 'published') or not self._sources_active(conn, draft)):
            raise PermissionError('candidate requires new review')
        targets = []
        for profile in p['profiles']:
            head = self._head(conn, profile, p['skill_id'])
            if head != p['expected_heads'][profile]:
                raise PermissionError('current changed; restage for approval')
            target = draft if p['operation'] == 'publish' else self._prior(conn, profile, p['skill_id'], head, p['version'])
            if p['operation'] == 'revoke' and (
                    profile not in p.get('restore_targets', {}) or
                    p['restore_targets'][profile] != self._restore_binding(target)):
                raise PermissionError('restore target changed; restage for approval')
            targets.append({'profile': profile, 'version': target['version'] if target else None,
                            'content_hash': target['content_hash'] if target else None, 'candidate': target})
        return dict(p, targets=targets)

    def execute(self, action_id, now):
        # Preserve the host's supplied time base, adding real elapsed time even
        # when it was captured before waiting for the executor/SQLite locks.
        started = self._clock()
        def current_time():
            return now + timedelta(seconds=self._clock() - started)
        with self._executor_lock:
            return self._execute(action_id, current_time)

    def _execute(self, action_id, current_time):
        # Recheck current P5 grants outside the transaction before claiming any side effect.
        with self._tx() as conn:
            saved = conn.execute('SELECT receipt_json FROM secretary_skill_releases WHERE action_id=?', (action_id,)).fetchone()
            if saved:
                return json.loads(saved[0])
            action = actions._row(conn, action_id)
            if not action or action['action_type'] != 'secretary_skill_publish':
                raise ValueError('not a skill action')
            checked_plan = self._plan(conn, action, current_time())
        for target in checked_plan['targets']:
            draft = target['candidate']
            if draft is not None:
                observed = self.records.read(tuple(draft['document']['provenance']))
                if observed != draft.get('sources'):
                    raise PermissionError('source grant/revision changed; review required')
        with self._tx() as conn:
            existing = conn.execute('SELECT receipt_json FROM secretary_skill_releases WHERE action_id=?', (action_id,)).fetchone()
            if existing:
                return json.loads(existing[0])  # never blindly repeat an uncertain side effect
            action = actions._row(conn, action_id)
            if not action or action['action_type'] != 'secretary_skill_publish':
                raise ValueError('not a skill action')
            plan = self._plan(conn, action, current_time())
            if plan != checked_plan:
                raise PermissionError('release plan changed during source verification')
            for target in plan['targets']:
                conn.execute('INSERT INTO secretary_skill_locks VALUES (?,?,?)',
                             (target['profile'], plan['skill_id'], action_id))
            now = current_time()
            if not action['expires_at'] or action['expires_at'] <= actions._utc(now):
                raise PermissionError('expired')
            pending = {'status': 'unknown', 'reason': 'execution_in_progress', 'release_id': action_id}
            conn.execute('INSERT INTO secretary_skill_releases VALUES (?,?,?,?,?)',
                         (action_id, json.dumps(plan), 'unknown', json.dumps(pending), now.isoformat()))
            conn.execute('INSERT INTO secretary_skill_receipts(action_id,receipt_json,recorded_at) VALUES (?,?,?)',
                         (action_id, json.dumps(pending), now.isoformat()))
            conn.execute("UPDATE action_requests SET state='executing',receipt_json=? WHERE id=?", (json.dumps(pending), action_id))
        self._notify_consumer()
        try:
            result = self.publisher.apply(plan)
        except Exception:
            result = {'status': 'unknown', 'reason': 'publisher_unavailable'}
        return self._finish(action_id, plan, result, current_time())

    def recover(self, action_id, now):
        if not self._executor_lock.acquire(blocking=False):
            return {'status': 'unknown', 'reason': 'executor_active', 'release_id': action_id}
        try:
            return self._recover(action_id, now)
        finally:
            self._executor_lock.release()

    def _recover(self, action_id, now):
        """Readback only after interrupted/uncertain execution. Never repeat apply."""
        with self._tx() as conn:
            row = conn.execute('SELECT plan_json,status,receipt_json FROM secretary_skill_releases WHERE action_id=?', (action_id,)).fetchone()
            if not row:
                raise ValueError('release not found')
            if row[1] != 'unknown':
                return json.loads(row[2])
            plan = json.loads(row[0])
        try:
            if any(t['candidate'] and self.records.read(tuple(t['candidate']['document']['provenance'])) != t['candidate']['sources']
                   for t in plan['targets']):
                result = {'status': 'unknown', 'reason': 'source_grant_or_revision_changed'}
            else:
                result = self.publisher.readback(plan)
        except Exception:
            result = {'status': 'unknown', 'reason': 'readback_unavailable'}
        return self._finish(action_id, plan, result, now)

    def _finish(self, action_id, plan, result, now):
        if not isinstance(result, dict) or result.get('status') not in ('ok', 'failed', 'unknown'):
            result = {'status': 'unknown', 'reason': 'invalid_publisher_result'}
        if result.get('status') == 'ok':
            expected = [{'profile': t['profile'], 'observed': None if t['version'] is None else
                         {'version': t['version'], 'content_hash': t['content_hash']}} for t in plan['targets']]
            if result.get('evidence') != expected:
                result = {'status': 'unknown', 'reason': 'missing_readback_evidence'}
        result = dict(result, release_id=action_id)
        with self._tx() as conn:
            previous = conn.execute('SELECT status,receipt_json FROM secretary_skill_releases WHERE action_id=?', (action_id,)).fetchone()
            if previous[0] != 'unknown':
                return json.loads(previous[1])
            if result['status'] == 'ok' and any(t['candidate'] and not self._sources_active(conn, t['candidate']) for t in plan['targets']):
                result = dict(result, status='unknown', reason='source_revoked_during_release')
            status = result['status']
            conn.execute('INSERT INTO secretary_skill_receipts(action_id,receipt_json,recorded_at) VALUES (?,?,?)',
                         (action_id, json.dumps(result), now.isoformat()))
            conn.execute('UPDATE secretary_skill_releases SET status=?,receipt_json=? WHERE action_id=?',
                         (status, json.dumps(result), action_id))
            conn.execute('UPDATE action_requests SET state=?,receipt_json=?,executed_at=?,updated_at=? WHERE id=?',
                         ({'ok': 'done', 'failed': 'failed', 'unknown': 'unknown_effect'}[status],
                          json.dumps(result), now.isoformat(), now.isoformat(), action_id))
            if status == 'ok':
                for t in plan['targets']:
                    # A restored head points back to its original publish operation.
                    original = action_id
                    if plan['operation'] == 'revoke' and t['version'] is not None:
                        original = self._origin(conn, t['profile'], plan['skill_id'], t['version'])
                    conn.execute('INSERT OR REPLACE INTO secretary_skill_heads VALUES (?,?,?,?,?)',
                                 (t['profile'], plan['skill_id'], original, t['version'], t['content_hash']))
                if plan['operation'] == 'revoke':
                    for t in plan['targets']:
                        conn.execute('INSERT OR IGNORE INTO secretary_skill_withdrawals VALUES (?,?,?,?)',
                                     (t['profile'], plan['skill_id'], plan['version'], action_id))
                still_current = conn.execute('SELECT 1 FROM secretary_skill_heads WHERE skill_id=? AND version=?',
                                             (plan['skill_id'], plan['version'])).fetchone()
                old_state = self._get(conn, plan['skill_id'], plan['version'])['state']
                state = 'published' if still_current else 'revoked'
                if old_state == 'needs_review' and still_current:
                    state = 'needs_review'
                conn.execute('UPDATE secretary_skill_candidates SET state=? WHERE skill_id=? AND version=?',
                             (state, plan['skill_id'], plan['version']))
            if status != 'unknown':
                conn.execute('DELETE FROM secretary_skill_locks WHERE action_id=?', (action_id,))
        self._notify_consumer()
        return result

    @staticmethod
    def _origin(conn, profile, skill, version):
        for row in conn.execute("SELECT action_id,plan_json FROM secretary_skill_releases WHERE status='ok' ORDER BY rowid DESC"):
            plan = json.loads(row[1])
            if plan['operation'] == 'publish' and plan['skill_id'] == skill and plan['version'] == version and profile in plan['profiles']:
                return row[0]
        raise ValueError('previous approved release missing')

    def revoke_source(self, source_id, now):
        """P5 notification port: durable invalidation; return affected profiles for review.

        Host must stop discovery of these skills until an approved revoke/review completes.
        No silent filesystem writes or implicit user approval are manufactured here.
        """
        with self._tx() as conn:
            conn.execute('INSERT OR IGNORE INTO secretary_skill_revoked_sources VALUES (?,?)', (source_id, now.isoformat()))
            affected = []
            for row in conn.execute('SELECT skill_id,version,candidate_json FROM secretary_skill_candidates').fetchall():
                if any(s['source_id'] == source_id for s in json.loads(row[2]).get('sources', {}).values()):
                    conn.execute("UPDATE secretary_skill_candidates SET state='needs_review' WHERE skill_id=? AND version=?", (row[0], row[1]))
                    affected.append({'skill_id': row[0], 'version': row[1]})
            releases = []
            for row in conn.execute('SELECT action_id,plan_json FROM secretary_skill_releases').fetchall():
                plan = json.loads(row[1])
                if any(t['candidate'] and any(r['source_id'] == source_id for r in t['candidate']['sources'].values())
                       for t in plan['targets']):
                    conn.execute("INSERT OR IGNORE INTO secretary_skill_reviews VALUES (?,?,'needs_review',?)",
                                 (row[0], source_id, now.isoformat()))
                    releases.append(row[0])
            result = {'status': 'needs_review', 'affected': affected, 'releases': releases}
        self._notify_consumer()
        return result

    def discovery_status(self, profile, skill):
        """Host discovery guard. Never surface a revoked-source skill as ready to use."""
        with self._tx() as conn:
            if conn.execute('SELECT 1 FROM secretary_skill_locks WHERE profile=? AND skill_id=?',
                            (profile, skill)).fetchone():
                return {'status': 'unknown'}
            head = self._head(conn, profile, skill)
            if not head:
                return {'status': 'absent'}
            draft = self._get(conn, skill, head['version'])
            if not self._sources_active(conn, draft) or draft['state'] == 'needs_review':
                return {'status': 'needs_review', 'version': head['version']}
            return {'status': 'ok', 'version': head['version'], 'content_hash': head['content_hash']}

    def consumer_snapshot(self, profile):
        """Current host-only read authority derived from the existing P6 tables.

        All candidate names are reserved across profiles, including unpublished
        and withdrawn names. This prevents a local same-name copy from becoming
        an alternative approval authority. Record I/O stays outside Store's
        transaction; a second snapshot rejects concurrent publication/revocation.
        Consumers must compare snapshots again after reading native content.
        No approval, filesystem mutation or new persistent registry is created.
        """
        if profile not in self.profiles:
            raise PermissionError('profile outside release allowlist')

        def captured():
            result = {}
            with self._tx() as conn:
                names = [r[0] for r in conn.execute('SELECT DISTINCT skill_id FROM secretary_skill_candidates')]
                for name in names:
                    if conn.execute('SELECT 1 FROM secretary_skill_locks WHERE profile=? AND skill_id=?',
                                    (profile, name)).fetchone():
                        result[name] = {'status': 'unknown'}
                        continue
                    head = self._head(conn, profile, name)
                    if head is None:
                        result[name] = {'status': 'absent'}
                        continue
                    draft = self._get(conn, name, head['version'])
                    if (not self._sources_active(conn, draft) or
                            draft['state'] not in ('tested', 'awaiting_approval', 'approved', 'published', 'revoked')):
                        result[name] = {'status': 'needs_review', 'version': head['version']}
                        continue
                    result[name] = dict(head, status='ok', artifact_hash=self._artifact_hash(draft),
                        candidate={key: draft[key] for key in
                                   ('document', 'version', 'content_hash', 'sources', 'validation')})
            return result

        before = captured()
        checked = {}
        for name, state in before.items():
            if state['status'] != 'ok':
                continue
            draft = state['candidate']
            try:
                records = self.records.read(tuple(draft['document']['provenance']))
                checked[name] = (records == draft['sources'] and bool(records) and
                                 all(r.get('active') is True and r.get('verified') is True
                                     for r in records.values()))
            except Exception:
                checked[name] = False
        after = captured()
        result = {}
        for name in before.keys() | after.keys():
            if before.get(name) != after.get(name):
                result[name] = {'status': 'unknown'}
            elif before[name]['status'] == 'ok' and not checked.get(name):
                result[name] = {'status': 'needs_review', 'version': before[name]['version']}
            else:
                result[name] = before[name]
        return result
