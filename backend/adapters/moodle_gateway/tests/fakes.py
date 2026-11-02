"""Synthetic providers only; fake Core owns its isolated Store."""
import copy
import hashlib
import sys
from datetime import datetime, timezone
from pathlib import Path
from assisthub_core.store import Store

NOW = '2026-10-03T00:00:00Z'
REF = dict(site_ref='synthetic-site', account_ref='synthetic-account', course_id=1001,
           kind='assignment', object_id=3001)


def result(data=None, outcome='ok', request_id='synthetic-request'):
    return dict(protocol_version='moodle-gateway/v1', request_id=request_id, outcome=outcome,
                data=data, coverage_gaps=([dict(name='page2', status='inaccessible')] if outcome == 'partial' else []),
                evidence=[], error=(dict(code='synthetic_failure', message='Synthetic failure')
                if outcome in ('login_required', 'denied', 'unavailable') else None))


def bundle(complete=True):
    status = 'explicitly_absent' if complete else 'not_checked'
    return dict(assignment_ref=copy.deepcopy(REF), components=[dict(name='rubric', status=status,
                data=None, evidence_refs=[])], evidence_refs=[], attachments=[], rubric=None,
                related_notices=[], conflicts=[], missing_items=[] if complete else ['rubric'],
                coverage=dict(scope='synthetic', items=[dict(name='rubric', status=status)],
                              complete_within_scope=complete), as_of=NOW)


def evidence(sha, staging='staging:synthetic'):
    return dict(source_ref=copy.deepcopy(REF), revision=None, sha256=sha, mime='application/pdf',
                original_name='synthetic.pdf', blob_ref=staging, fetched_at=NOW, locators=[],
                kind='original', cmid=2001, module_instance_id=3001,
                url='https://example.invalid/mod/assign/view.php?id=2001', parser_version='synthetic/1')


def cli_argv():
    return [sys.executable, str(Path(__file__).with_name('fake_cli.py'))]


class FakeNode:
    def __init__(self, response=None):
        self.response = response
        self.calls = []
    def call(self, operation, params, *, request_id=None):
        self.calls.append((operation, copy.deepcopy(params)))
        data = {'catalog': [{'object_ref': copy.deepcopy(REF), 'title': 'Synthetic A2'}]}
        if operation == 'read':
            data = {'object_ref': copy.deepcopy(REF), 'text': 'Synthetic content'}
        elif operation == 'bundle':
            data = {'bundle': bundle()}
        elif operation == 'changes':
            data = {'changes': []}
        r = copy.deepcopy(self.response) if self.response is not None else result(data)
        r['request_id'] = request_id or 'synthetic-request'
        return r


class FakeCore:
    def __init__(self, root):
        self.root = Path(root)
        self.store = Store(self.root / 'core.db', self.root / 'blobs')
        self.calls = []
        self.cached = None
        self.offline = False
        self.bundles = {'bundle:synthetic': dict(owner_ref='synthetic-owner',
                        account_ref=REF['account_ref'], site_ref=REF['site_ref'], bundle=bundle())}
        self.staged = {}
    def ingest(self, envelope):
        self.calls.append(('ingest', copy.deepcopy(envelope)))
        if self.offline:
            raise ConnectionError('Synthetic Core unavailable')
        return self.store.ingest(envelope)
    def adopt_original(self, staging_ref, *, media_type, sha256, size):
        self.calls.append(('adopt_original', dict(staging_ref=staging_ref, media_type=media_type,
                                               sha256=sha256, size=size)))
        if self.offline:
            raise ConnectionError('Synthetic Core unavailable')
        data = self.staged[staging_ref].read_bytes()
        if hashlib.sha256(data).hexdigest() != sha256 or len(data) != size:
            raise ValueError('Synthetic hash/size mismatch')
        return self.store.put_blob(data, media_type)
    def read_cached(self, tool, params, *, owner_ref, account_ref, site_ref):
        self.calls.append(('read_cached', tool))
        return copy.deepcopy(self.cached)
    def resolve_bundle(self, bundle_ref, owner_ref):
        self.calls.append(('resolve_bundle', bundle_ref))
        b = self.bundles.get(bundle_ref)
        return copy.deepcopy(b) if b and b['owner_ref'] == owner_ref else None
    def enqueue_job(self, kind, payload, dedupe_key):
        self.calls.append(('enqueue_job', dict(kind=kind, payload=payload, dedupe_key=dedupe_key)))
        return {'job_ref': 'job:synthetic'}


class FakePackager:
    def __init__(self):
        self.calls = []
    def build(self, bundle, staging_dir):
        self.calls.append((bundle, staging_dir))
        data = b'synthetic original package'
        return {'package_ref': 'package:synthetic', 'sha256': hashlib.sha256(data).hexdigest(),
                'bytes': len(data), 'manifest': {'originals': [], 'derived': []}}


class FakePublisher:
    def __init__(self, status='delivered'):
        self.status = status
        self.calls = []
        self.bad_hash = False
    def publish(self, package_ref, delivery_binding):
        self.calls.append((package_ref, delivery_binding))
        data = b'synthetic original package'
        return {'status': self.status, 'sha256': '0'*64 if self.bad_hash else hashlib.sha256(data).hexdigest(),
                'bytes': len(data), 'delivery_ref': 'delivery:synthetic'}


def host_context(root):
    return dict(owner_ref='synthetic-owner', account_ref=REF['account_ref'], site_ref=REF['site_ref'],
                chat_ref='synthetic-chat', delivery_binding={'destination_ref': 'synthetic-self'},
                staging_dir=str(Path(root) / 'staging'), spool_dir=str(Path(root) / 'spool'),
                limits=dict(max_cache_age_s=60, bundle_estimate_s=1, bundle_sync_timeout_s=10,
                            max_file_bytes=100*1024*1024, max_bundle_bytes=512*1024*1024))


def clock():
    return datetime.fromisoformat(NOW.replace('Z', '+00:00')).astimezone(timezone.utc)
