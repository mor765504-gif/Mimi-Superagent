"""Bounded I0 capture wiring checks, private exact source supplied as argument.

U08 native analysis/scoring/job modules are UNACCEPTED: only their declared
frozen ports are faked here. Native integration remains NOT_RUN.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[2]
sys.path[:0] = [str(BACKEND), str(BACKEND / 'core'), str(BACKEND / 'deploy/mimi-bili')]
from deploy.mimi_cli import ui26_bili_scoring_host as host
from deploy.mimi_cli.patch_bili_round_scoring import patch_stopped_copy, preflight, HOOK, ROUND_SHA, STORAGE_SHA
from bili_api import BiliAPI
from ui26_preferences import U07BiliGrant

PRIVATE_SOURCE = None
OUTPUT = None
OBSERVATIONS = []
BV = 'BV1xx411c7mD'
BATCH_VIDEOS = {BV: (71, 83), 'BV1yy411c7mD': (72, 83), 'BV1zz411c7mD': (73, 94)}
IDENTITY = dict(authenticated=True, principal='synthetic-owner', profile_id='synthetic-profile',
                profile={'timezone': 'UTC'}, allowed_sessions=['synthetic-analysis'])


class SourceHarness:
    def __init__(self, directory):
        self.root = directory
        self.source = directory / 'stopped-source'
        (self.source / 'app/mcp_server').mkdir(parents=True)
        for relative in ('bili_round.py', 'app/mcp_server/storage.py'):
            shutil.copyfile(PRIVATE_SOURCE / relative, self.source / relative)
        self.runtime = directory / 'runtime'
        self.runtime.mkdir()
        mcp = self.runtime / 'fake-mcp'
        mcp.write_text('#!' + sys.executable + '\n' + (HERE / 'fake_mcp.py').read_text())
        mcp.chmod(0o700)
        self.artifacts = directory / 'job-artifacts'
        self.artifacts.mkdir(mode=0o700)
        self.identity = deepcopy(IDENTITY)
        self.http = []
        self.batch = False
        def opener(request, timeout):
            self.http.append((request.method, request.full_url))
            assert request.method == 'GET' and '/x/web-interface/view?' in request.full_url
            bvid = parse_qs(urlparse(request.full_url).query)['bvid'][0]
            aid, mid = BATCH_VIDEOS[bvid]
            return io.BytesIO(json.dumps({'code': 0, 'data': {'bvid': bvid, 'aid': aid,
                                         'owner': {'mid': mid}}}).encode())
        self.api = BiliAPI(cookie='SYNTHETIC_NOT_A_CREDENTIAL', csrf='SYNTHETIC', opener=opener)
        self.allow = True
        self.runner_calls = 0
        self.last_result = None

    def run_process(self, argv, **kwargs):
        self.runner_calls += 1
        kwargs['env'] = {**kwargs.get('env', os.environ),
                         'SCORING_CAPTURE_BATCH': '1' if self.batch else '0'}
        result = subprocess.run([sys.executable, str(HERE / 'round_entry.py'), argv[1],
            str(self.runtime), *argv[2:]], **kwargs)
        self.last_result = result
        return result

    def port(self):
        return host.CaptureRoundPort(round_path=self.source / 'bili_round.py', artifact_dir=self.artifacts,
            job_id='existing-job-42', capture_id='existing-attempt-7',
            identity_provider=lambda: deepcopy(self.identity), api=self.api,
            authorized=lambda principal, operation: self.allow and principal == IDENTITY['principal'] and operation == 'browse',
            runner=self.run_process)

    def run(self, port=None, mode='normal', force=True):
        port = port or self.port()
        env = {**os.environ, 'SCORING_WATCH_MODE': mode}
        env.pop(host.ENV, None)
        result = port.runner([sys.executable, str(self.source / 'bili_round.py'), '["learning"]', '3', '3',
                              *(['--force'] if force else [])], capture_output=True, text=True, timeout=15, env=env)
        if result.returncode != 0:
            raise AssertionError('round subprocess failed: ' + result.stderr)
        digest = next((self.runtime / 'digests').glob('round-*.md'))
        return port, digest, result


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='i0-scoring-a16-')
        self.h = SourceHarness(Path(self.temp.name).resolve())

    def tearDown(self):
        self.temp.cleanup()

    def test_exact_preflight_idempotent_unknown_partial_no_write(self):
        root = self.h.source
        (root / 'bili_round.py').chmod(0o700)
        original = (root / 'bili_round.py').read_bytes()
        self.assertEqual(hashlib.sha256(original).hexdigest(), ROUND_SHA)
        self.assertEqual(patch_stopped_copy(root)['status'], 'patched')
        self.assertEqual((root / 'bili_round.py').stat().st_mode & 0o777, 0o700)
        patched = (root / 'bili_round.py').read_bytes()
        self.assertEqual(patch_stopped_copy(root)['status'], 'unchanged')
        self.assertEqual(patched, (root / 'bili_round.py').read_bytes())
        for bad in (patched + b'\n# changed\n', original.replace(b'    scratch.cleanup()', b'    # partial hook\n    scratch.cleanup()')):
            (root / 'bili_round.py').write_bytes(bad)
            with self.assertRaises(ValueError): patch_stopped_copy(root)
            self.assertEqual((root / 'bili_round.py').read_bytes(), bad)
        (root / 'bili_round.py').write_bytes(original)
        storage = root / 'app/mcp_server/storage.py'
        storage.write_bytes(storage.read_bytes() + b'\n# changed\n')
        with self.assertRaises(ValueError): patch_stopped_copy(root)
        self.assertEqual((root / 'bili_round.py').read_bytes(), original)

    def test_actual_hook_full_artifact_reader_native_ids_and_private(self):
        patch_stopped_copy(self.h.source)
        port, md, result = self.h.run()
        records = list(port.captured_sources(md))
        self.assertEqual(len(records), 1)
        source = records[0]
        artifact_path = self.h.artifacts / host.CAPTURE_FILE
        artifact = json.loads(artifact_path.read_text())
        text = source['content'][0]['text']
        self.assertGreater(len(text), 1200)
        self.assertIn('尾部 exact ending', text)
        self.assertNotIn('尾部 exact ending', md.read_text())
        self.assertNotIn('尾部 exact ending', result.stdout)
        self.assertNotIn('NEVER_COPY', artifact_path.read_text())
        self.assertEqual(list((self.h.runtime / 'scratch-root').iterdir()), [])
        self.assertEqual(source['video'], dict(content_id='bilibili:' + BV, bvid=BV, aid=71, mid=83))
        self.assertEqual(source['author_evidence'], [])
        self.assertEqual(set(source), {'source_event_id', 'video', 'content', 'author_evidence'})
        self.assertEqual(source['source_event_id'], host.event_id(port.context, BV))
        self.assertEqual(artifact_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.h.artifacts / host.CONTEXT_FILE).stat().st_mode & 0o777, 0o600)
        self.assertEqual(len(self.h.http), 1)
        provenance = artifact['records'][0]['provenance']
        synthetic_watch = self.h.root / 'reference-watch.json'
        subprocess.run([sys.executable, str(HERE / 'fake_watch.py'), BV, str(synthetic_watch)], check=True)
        self.assertEqual(provenance['watch_sha256'], host.digest(synthetic_watch.read_bytes()))
        self.assertFalse(provenance['original_bytes_retained'])
        # Digest existence is irrelevant to source truth: no digest read at all.
        md.unlink()
        self.assertEqual(list(port.captured_sources(md)), records)
        shutil.copytree(self.h.artifacts, OUTPUT / 'synthetic-capture', dirs_exist_ok=True)
        OBSERVATIONS.append(dict(check='actual-round-full-capture', characters=len(text),
            source=source, provenance=provenance, stdout=result.stdout,
            native_transport='actual BiliAPI with authored in-memory GET response'))

    def test_batch_distinct_author_work_canonical_retry_and_digest(self):
        self.h.batch = True
        patch_stopped_copy(self.h.source)
        # Same real round without capture opt-in supplies the human digest baseline.
        env = dict(os.environ); env.pop(host.ENV, None)
        baseline = self.h.run_process([sys.executable, str(self.h.source / 'bili_round.py'),
            '["learning"]', '3', '3', '--force'], capture_output=True, text=True, timeout=15, env=env)
        self.assertEqual(baseline.returncode, 0)
        human_before = next((self.h.runtime / 'digests').glob('*')).read_text().split('\n', 1)[1]
        seen_before = json.loads((self.h.runtime / 'state/seen.json').read_text())
        port, md, _ = self.h.run()
        self.assertEqual(md.read_text().split('\n', 1)[1], human_before)
        self.assertEqual(set(json.loads((self.h.runtime / 'state/seen.json').read_text())), set(seen_before))
        artifact_path = self.h.artifacts / host.CAPTURE_FILE
        raw = artifact_path.read_bytes()
        artifact = json.loads(raw)
        sources = list(port.captured_sources(md))
        by_bvid = {s['video']['bvid']: s for s in sources}
        self.assertEqual(set(by_bvid), set(BATCH_VIDEOS))
        self.assertEqual(len(self.h.http), 3)  # only existing authenticated resolve_video reads
        self.assertNotEqual(sources[0]['video']['bvid'], BV)
        for record in artifact['records']:
            bvid = record['bvid']; source = by_bvid[bvid]
            self.assertEqual(source['source_event_id'], host.event_id(port.context, bvid))
            self.assertEqual(source['content'], [{'ref': record['source_event_id'] + ':transcript',
                                                  'text': record['text']}])
            self.assertIn('尾部 unique captured tail for ' + bvid, record['text'])
            self.assertEqual(host.digest(record['text'].encode()), record['provenance']['text_sha256'])
            watch_path = self.h.root / ('reference-' + bvid + '.json')
            subprocess.run([sys.executable, str(HERE / 'fake_watch.py'), bvid, str(watch_path)],
                           env={**os.environ, 'SCORING_CAPTURE_BATCH': '1'}, check=True)
            self.assertEqual(record['provenance']['watch_sha256'], host.digest(watch_path.read_bytes()))
            self.assertEqual(record['provenance']['watch_bytes'], watch_path.stat().st_size)
            self.assertNotIn('unique captured tail', md.read_text())
        other = by_bvid['BV1yy411c7mD']
        self.assertEqual(by_bvid[BV]['author_evidence'], [{
            'ref': other['source_event_id'] + ':author-work:transcript',
            'text': other['content'][0]['text']}])
        self.assertEqual(other['author_evidence'], [])
        self.assertEqual(by_bvid['BV1zz411c7mD']['author_evidence'], [])
        author_refs = {e['ref'] for s in sources for e in s['author_evidence']}
        self.assertFalse(author_refs & {e['ref'] for s in sources for e in s['content']})
        retry, retry_md, _ = self.h.run()
        self.assertEqual(artifact_path.read_bytes(), raw)
        self.assertEqual(list(retry.captured_sources(retry_md)), sources)
        # Canonical event does not depend on capture-record iteration order.
        artifact['records'].reverse()
        artifact_path.write_text(json.dumps(artifact, ensure_ascii=False))
        self.assertEqual({s['video']['bvid']: s for s in port.captured_sources(md)}, by_bvid)
        artifact_path.write_bytes(raw)
        self.assertEqual(port.context['capture_id'], 'existing-attempt-7')
        self.assertEqual(list((self.h.runtime / 'scratch-root').iterdir()), [])
        shutil.copytree(self.h.artifacts, OUTPUT / 'synthetic-author-batch', dirs_exist_ok=True)
        OBSERVATIONS.append(dict(check='same-batch-author-evidence', canonical_bvid=BV,
            sources=sources, capture_id=port.context['capture_id'], immutable_retry=True,
            human_digest_unchanged=True, provenance=artifact['records']))

    def test_batch_invalid_or_revoked_never_emits_partial_author_data(self):
        self.h.batch = True
        patch_stopped_copy(self.h.source)
        port, md, _ = self.h.run()
        path = self.h.artifacts / host.CAPTURE_FILE
        raw = path.read_bytes()
        for mutate in (
            lambda a: a['context']['scope'].update(principal='foreign-owner'),
            lambda a: a['context']['scope'].update(profile_id='foreign-profile'),
            lambda a: a.update(schema='mimi.bili.capture.v0'),
            lambda a: a['records'][-1].pop('text'),
            lambda a: a['records'][-1].update(text='X' * (host.MAX_TEXT + 1)),
            lambda a: a['records'][-1].update(source_event_id='foreign-event'),
            lambda a: a['records'][-1]['provenance'].update(text_sha256='0' * 64),
        ):
            artifact = json.loads(raw); mutate(artifact)
            path.write_text(json.dumps(artifact))
            with self.assertRaises((ValueError, PermissionError)):
                next(port.captured_sources(md))
        path.write_bytes(raw)
        resolve = self.h.api.resolve_video
        def mismatched_mid(bvid):
            video = resolve(bvid)
            if bvid == 'BV1yy411c7mD': video['mid'] = 101
            return video
        with patch.object(self.h.api, 'resolve_video', side_effect=mismatched_mid):
            sources = list(port.captured_sources(md))
            self.assertTrue(all(s['author_evidence'] == [] for s in sources))
        for mode in ('missing-mid', 'mismatched-bvid', 'duplicate-aid', 'revoke', 'profile-change'):
            def invalid_video(bvid):
                video = resolve(bvid)
                if bvid == BV:  # last record: no earlier source may escape
                    if mode == 'missing-mid': video.pop('mid')
                    if mode == 'mismatched-bvid': video['bvid'] = 'BV1yy411c7mD'
                    if mode == 'duplicate-aid': video['aid'] = 72
                    if mode == 'revoke': self.h.allow = False
                    if mode == 'profile-change': self.h.identity['profile_id'] = 'foreign'
                return video
            with self.subTest(mode=mode), patch.object(self.h.api, 'resolve_video', side_effect=invalid_video):
                with self.assertRaises((ValueError, PermissionError)):
                    next(port.captured_sources(md))
            self.h.allow = True; self.h.identity = deepcopy(IDENTITY)
        path.unlink()
        with self.assertRaises(FileNotFoundError): next(port.captured_sources(md))

    def test_no_opt_in_original_behavior_and_seen_semantics(self):
        root = self.h.source
        before = (root / 'bili_round.py').read_bytes()
        env = dict(os.environ); env.pop(host.ENV, None)
        argv = [sys.executable, str(root / 'bili_round.py'), '["learning"]', '3', '3']
        original = self.h.run_process(argv, capture_output=True, text=True, timeout=15, env=env)
        self.assertEqual(original.returncode, 0)
        digest_before = next((self.h.runtime / 'digests').glob('*')).read_text()
        seen_before = (self.h.runtime / 'state/seen.json').read_text()
        patch_stopped_copy(root)
        # Reuse same force setting to compare same captured content; normalize stamp only.
        patched = self.h.run_process([*argv, '--force'], capture_output=True, text=True, timeout=15, env=env)
        self.assertEqual(patched.returncode, 0)
        digest_after = sorted((self.h.runtime / 'digests').glob('*'))[-1].read_text()
        self.assertEqual(digest_before.split('\n', 1)[1], digest_after.split('\n', 1)[1])
        self.assertEqual(json.loads(seen_before).keys(), json.loads((self.h.runtime / 'state/seen.json').read_text()).keys())
        self.assertFalse((self.h.artifacts / host.CAPTURE_FILE).exists())
        # Current seen means subsequent non-force run does not watch again.
        second = self.h.run_process(argv, capture_output=True, text=True, timeout=15, env=env)
        self.assertIn('watching=0', second.stdout)
        self.assertNotIn('publish_round_capture', before.decode())

    def test_identity_profile_event_and_hash_fail_before_scoring(self):
        patch_stopped_copy(self.h.source)
        port, md, _ = self.h.run()
        path = self.h.artifacts / host.CAPTURE_FILE
        good = path.read_bytes()
        for mutate in (
            lambda a: a['context']['scope'].update(principal='foreign'),
            lambda a: a['context']['scope'].update(profile_id='foreign'),
            lambda a: a['records'][0].update(source_event_id='invented'),
            lambda a: a['records'][0].update(bvid='BV1yy411c7mD'),
            lambda a: a['records'][0].update(text='summary masquerading as transcript'),
            lambda a: a['records'][0]['provenance'].update(text_sha256='0' * 64),
            lambda a: a['records'][0].update(author_display='invented'),
        ):
            artifact = json.loads(good)
            mutate(artifact); path.write_text(json.dumps(artifact))
            with self.assertRaises((ValueError, PermissionError)): list(port.captured_sources(md))
        path.write_bytes(good)
        for key, changed in [('principal', 'foreign'), ('profile_id', 'foreign'), ('profile', {'timezone': 'Asia/Shanghai'}), ('authenticated', False)]:
            self.h.identity[key] = changed
            with self.assertRaises((ValueError, PermissionError)): list(port.captured_sources(md))
            self.h.identity = deepcopy(IDENTITY)
        for key in ('principal', 'profile_id', 'profile'):
            self.h.identity.pop(key)
            with self.assertRaises((ValueError, PermissionError)): list(port.captured_sources(md))
            self.h.identity = deepcopy(IDENTITY)
        self.h.allow = False
        with self.assertRaises(PermissionError): list(port.captured_sources(md))
        self.assertEqual(self.h.http, [])
        path.unlink()
        self.h.allow = True
        with self.assertRaises(FileNotFoundError): list(port.captured_sources(md))

    def test_native_resolver_mismatch_or_missing_ids_never_yields_source(self):
        patch_stopped_copy(self.h.source)
        port, md, _ = self.h.run()
        for video in ({'content_id': 'bilibili:' + BV, 'bvid': BV, 'aid': 71},
                      {'content_id': 'bilibili:' + BV, 'bvid': BV, 'aid': 71, 'mid': 'author display name'},
                      {'content_id': 'unbound', 'bvid': BV, 'aid': 71, 'mid': 83}):
            with patch.object(self.h.api, 'resolve_video', return_value=video):
                with self.assertRaises(ValueError): list(port.captured_sources(md))
        # Revocation while the authenticated metadata GET was in flight also
        # denies before any source leaves the reader.
        def changed(bvid):
            self.h.identity['principal'] = 'foreign'
            return dict(content_id='bilibili:' + bvid, bvid=bvid, aid=71, mid=83)
        with patch.object(self.h.api, 'resolve_video', side_effect=changed):
            with self.assertRaises(PermissionError): list(port.captured_sources(md))

    def test_oversize_and_missing_truthful_rejection_keeps_digest(self):
        patch_stopped_copy(self.h.source)
        for mode in ('oversize', 'missing'):
            with self.subTest(mode=mode):
                # Distinct existing attempts have distinct host-owned directories.
                directory = self.h.root / mode; directory.mkdir(mode=0o700)
                self.h.artifacts = directory
                port, md, _ = self.h.run(mode=mode)
                artifact = json.loads((directory / host.CAPTURE_FILE).read_text())
                self.assertEqual(artifact['schema'], host.REJECTED_SCHEMA)
                self.assertTrue(md.exists())
                with self.assertRaises(ValueError): list(port.captured_sources(md))
        self.assertEqual(self.h.http, [])

    def test_retry_stable_immutable_and_one_invocation(self):
        patch_stopped_copy(self.h.source)
        port, md, _ = self.h.run()
        before = (self.h.artifacts / host.CAPTURE_FILE).read_bytes()
        with self.assertRaises(ValueError): self.h.run(port)
        retry, md, _ = self.h.run()
        self.assertEqual(before, (self.h.artifacts / host.CAPTURE_FILE).read_bytes())
        self.assertEqual(list(port.captured_sources(md)), list(retry.captured_sources(md)))
        # Changed capture does not overwrite the old event with a fresh ID.
        with self.assertRaises(AssertionError): self.h.run(mode='oversize')
        self.assertEqual(before, (self.h.artifacts / host.CAPTURE_FILE).read_bytes())

    def test_unpatched_private_dir_and_source_permission_denied(self):
        with self.assertRaises(ValueError): self.h.port()
        patch_stopped_copy(self.h.source)
        self.h.artifacts.chmod(0o755)
        with self.assertRaises(ValueError): self.h.port()
        self.h.artifacts.chmod(0o700)
        port = self.h.port()
        self.h.allow = False
        with self.assertRaises(PermissionError): self.h.run(port)
        self.assertEqual(self.h.runner_calls, 0)
        self.assertFalse((self.h.artifacts / host.CAPTURE_FILE).exists())

    def test_actual_encoded_artifact_limit_before_atomic_write(self):
        value = {'items': ['x'] * 500000}
        self.assertLess(len(host.canonical(value).encode()), host.MAX_BYTES)
        class NeverWrite:
            def atomic_json(inner, *args): self.fail('oversize write reached storage')
        with self.assertRaisesRegex(ValueError, 'capture_file_oversize'):
            host.immutable_json(NeverWrite(), self.h.artifacts / 'oversize.json', value)
        self.assertFalse((self.h.artifacts / 'oversize.json').exists())


class FactoryTests(CaptureTests):
    # Inherit only setup/teardown, no duplicate execution of producer suite.
    __unittest_skip__ = False

    def test_actual_current_u07_read_binding_and_denied_writes(self):
        from assisthub_core.store import Store
        from adapters.ui26_connections import BilibiliSource, ConnectionService, ConnectionError
        store = Store(self.h.root / 'u07.db', self.h.root / 'u07-blobs')
        class ExistingLifecyclePort:
            def enabled(inner): return True
        calls = []
        def nav(method, url, headers):
            calls.append((method, url))
            return 200, {'code': 0, 'data': {'isLogin': True, 'mid': 17}}
        try:
            source = BilibiliSource(lambda: 'SYNTHETIC', 17, lifecycle=ExistingLifecyclePort(), http=nav)
            scope = (IDENTITY['principal'], IDENTITY['profile_id'])
            service = ConnectionService(store, {scope: {'bilibili': source}}, {scope: {'bilibili': {'read'}}})
            store.conn.execute('INSERT INTO ui26_source_bindings(principal,profile,source,target,enabled,version) VALUES(?,?,?,?,?,?)',
                               (*scope, 'bilibili', '17', 1, 1))
            identity = {**IDENTITY, 'profile': IDENTITY['profile_id']}
            grant = U07BiliGrant(service, lambda: identity, account_mid=17)
            self.assertTrue(grant(IDENTITY['principal'], 'browse'))
            for operation in ('collect', 'follow'):
                with self.assertRaises(ConnectionError) as raised:
                    grant(IDENTITY['principal'], operation)
                self.assertEqual(raised.exception.code, 'source_permission_denied')
            self.assertEqual(len(calls), 1)
            OBSERVATIONS.append(dict(check='actual-current-U07', read=True, writes='denied by actual 403 source_permission_denied',
                owner_integration_note='U08 current U07BiliGrant propagates ConnectionError for unavailable collect/follow; review before final native job acceptance'))
        finally:
            store.close()

    def test_shared_factory_exact_ports_current_identity_before_report(self):
        from assisthub_core.preferences import PreferencesClient, CorePreferencesHost
        from assisthub_core.store import Store
        from deploy.mimi_cli.ui26_host import bind_connection_sources
        from adapters.ui26_connections import ConnectionService
        self.h.batch = True
        patch_stopped_copy(self.h.source)
        trace, factory_calls, consumes, after_wait = [], [], [], []
        class NativeHost:
            def _profile_scope(inner, profile):
                self.assertEqual(profile, IDENTITY['profile_id'])
                @contextmanager
                def scope():
                    trace.append('native-profile-enter')
                    yield
                    trace.append('native-profile-exit')
                return scope()
            def _ensure_session_db(inner):
                return types.SimpleNamespace(get_session=lambda sid: deepcopy(row))
        row = dict(source='api_server', user_id=IDENTITY['principal'], profile_name=IDENTITY['profile_id'],
                   session_key='existing-native-session-key', model='existing-session-model')
        class AnalysisPort:
            def __init__(inner, session_id): inner.session_id, inner.last_receipt = session_id, None
            @classmethod
            def from_api_host(cls, api_host, **kwargs):
                factory_calls.append(kwargs)
                return cls(kwargs['session_id'])
            def analyze(inner, source):
                trace.append('declared-native-analysis-port')
                return 'NO_MODEL_CALL'
        class ScoringPort:
            def __init__(inner, preferences, api, analysis, **kwargs):
                inner.identity = kwargs['identity_provider']; inner.analysis = analysis
                inner.authorized = kwargs['authorized']; inner.preferences = preferences
                self.assertIsNone(kwargs['threshold']); self.assertIsNone(kwargs['author_threshold'])
                self.assertIsNone(kwargs['folder_id'])
                self.assertEqual(kwargs['interests_provider'](inner.identity()), ['current synthetic interests'])
            def consume(inner, source, *, expected_identity):
                self.assertEqual(expected_identity, inner.identity())
                self.assertTrue(inner.authorized(expected_identity['principal'], 'browse'))
                # Only the declared port is fake. U08 alone owns policy/reserve/parser.
                consumes.append(source); trace.append('consume')
                return {'analysis_status': 'DECLARED_PORT_FAKE', 'effects': {}}
        api_mod = types.ModuleType('gateway.platforms.api_server')
        api_mod._api_request_profile = ContextVar('test-native-profile', default=None)
        rating = types.ModuleType('ui26_rating'); rating.HermesRatingAnalysis = AnalysisPort
        scoring = types.ModuleType('ui26_scoring'); scoring.MimiBiliScoring = ScoringPort
        constants = types.ModuleType('hermes_constants'); constants.get_hermes_home = lambda: self.h.root
        @contextmanager
        def admitted():
            trace.append('existing-host-admit')
            # Simulate authority changing while the existing admission guard waits.
            if after_wait:
                after_wait.pop(0)()
            yield
            trace.append('existing-host-release')
        store = Store(self.h.root / 'core.db', self.h.root / 'blobs')
        binding = {'owner-selector': dict(principal=IDENTITY['principal'], profile=IDENTITY['profile'])}
        core_prefs = CorePreferencesHost(store, binding)
        class ExistingCorePort:
            def call(inner, operation, request):
                self.assertEqual(operation, 'ui26_preferences')
                return core_prefs.call(request, privileged=True)
        preferences = PreferencesClient(ExistingCorePort(), {IDENTITY['principal']: 'owner-selector'})
        self.assertEqual(preferences.get(IDENTITY['principal'], IDENTITY['profile'])['version'], 0)
        class ExistingLifecyclePort:
            def enabled(inner): return True
        def nav(method, url, headers):
            trace.append('actual-u07-nav-GET')
            return 200, {'code': 0, 'data': {'isLogin': True, 'mid': 17}}
        scope_key = (IDENTITY['principal'], IDENTITY['profile_id'])
        sources = bind_connection_sources({scope_key: {'bilibili': dict(
            cookie_reader=lambda: 'SYNTHETIC', account_id=17, api=self.h.api, api_account_id=17,
            lifecycle=ExistingLifecyclePort(), http=nav)}})
        grants = {scope_key: {'bilibili': {'read'}}}
        connections = ConnectionService(store, sources, grants)
        store.conn.execute('INSERT INTO ui26_source_bindings(principal,profile,source,target,enabled,version) VALUES(?,?,?,?,?,?)',
                           (*scope_key, 'bilibili', '17', 1, 1))
        setup = dict(api=self.h.api, interests_provider=lambda identity: ['current synthetic interests'],
            api_host=NativeHost(), session_id='synthetic-analysis', gateway_session_key='existing-native-session-key',
            configured_profile_home=self.h.root, native_execution_scope=admitted,
            confirmed_runtime_lock=False, artifact_dir=self.h.artifacts,
            job_id='existing-job-42', capture_id='existing-attempt-7', threshold=None,
            author_threshold=None, folder_id=None, round_runner=self.h.run_process)
        job_kwargs = []
        def job_main(**kwargs):
            # Authored fake ONLY at frozen U08 main port. Its real implementation
            # is not integrated until C0 supplies an accepted owner manifest.
            job_kwargs.append(kwargs)
            _, md, _ = self.h.run(kwargs['runner'].__self__)
            for source in kwargs['captured_sources'](md):
                kwargs['scoring'].consume(source, expected_identity=kwargs['identity_provider']())
            trace.append('final-job-report-port')
            return 0
        job = types.ModuleType('bili_job'); job.main = job_main
        modules = {'ui26_rating': rating, 'ui26_scoring': scoring,
                   'gateway.platforms.api_server': api_mod, 'hermes_constants': constants, 'bili_job': job}
        try:
            with patch.dict(sys.modules, modules):
                result = host.run_scoring_job({'connections': connections}, preferences=preferences,
                    identity_provider=lambda: deepcopy(self.h.identity), account_mid=17,
                    round_path=self.h.source / 'bili_round.py', scoring_setup=setup)
                self.assertEqual(result, 0)
                self.assertEqual(len(job_kwargs), 1)
                kwargs = job_kwargs[0]
                self.assertEqual(set(kwargs), {'preferences', 'identity_provider', 'authorized', 'round_path',
                                              'runner', 'scoring', 'captured_sources'})
                self.assertEqual(len(consumes), 3)
                self.assertEqual({s['video']['bvid'] for s in consumes}, set(BATCH_VIDEOS))
                author_inputs = [s for s in consumes if s['author_evidence']]
                self.assertEqual([s['video']['bvid'] for s in author_inputs], [BV])
                self.assertEqual(author_inputs[0]['author_evidence'], [{
                    'ref': host.event_id(kwargs['runner'].__self__.context, 'BV1yy411c7mD') + ':author-work:transcript',
                    'text': next(s['content'][0]['text'] for s in consumes if s['video']['bvid'] == 'BV1yy411c7mD')}])
                self.assertTrue(all(len(s['content']) == 1 for s in consumes))
                self.assertLess(trace.index('consume'), trace.index('final-job-report-port'))
                self.assertNotIn('declared-native-analysis-port', trace)
                self.assertEqual(factory_calls, [dict(session_id='synthetic-analysis',
                    gateway_session_key='existing-native-session-key', session_model='existing-session-model',
                    confirmed_runtime_lock=False)])
                # The API must be the actual object installed in this U07 scope.
                original_source = sources[scope_key]['bilibili']
                sources[scope_key]['bilibili'] = type(original_source)(
                    lambda: 'SYNTHETIC', 17, lifecycle=ExistingLifecyclePort(), http=nav,
                    installed_operations={'collect': BiliAPI().collect, 'follow': BiliAPI().follow})
                with self.assertRaises(PermissionError):
                    list(kwargs['captured_sources'](self.h.runtime / 'digests/missing.md'))
                sources[scope_key]['bilibili'] = original_source
                grants[scope_key]['bilibili'].clear()
                from adapters.ui26_connections import ConnectionError
                with self.assertRaises(ConnectionError):
                    list(kwargs['captured_sources'](self.h.runtime / 'digests/missing.md'))
                grants[scope_key]['bilibili'].add('read')
                kwargs['scoring'].analysis.analyze(None)
                self.assertIn('declared-native-analysis-port', trace)
                calls_before = trace.count('declared-native-analysis-port')
                version = preferences.get(IDENTITY['principal'], IDENTITY['profile'])['version']
                preferences.save(IDENTITY['principal'], IDENTITY['profile'],
                    {'auto_collect_follow_enabled': False}, expected_version=version, request_key='disable-before-native')
                self.assertEqual(kwargs['scoring'].analysis.analyze(None), 'NO_MODEL_CALL')
                calls_before += 1
                self.assertEqual(trace.count('declared-native-analysis-port'), calls_before)
                # Action preference OFF neither denies analysis nor grants writes.
                for operation in ('collect', 'follow'):
                    with self.assertRaises(ConnectionError):
                        kwargs['authorized'](IDENTITY['principal'], operation)
                grants[scope_key]['bilibili'].clear()
                with self.assertRaises(ConnectionError): kwargs['scoring'].analysis.analyze(None)
                self.assertEqual(trace.count('declared-native-analysis-port'), calls_before)
                grants[scope_key]['bilibili'].add('read')
                after_wait.append(lambda: grants[scope_key]['bilibili'].clear())
                with self.assertRaises(ConnectionError): kwargs['scoring'].analysis.analyze(None)
                grants[scope_key]['bilibili'].add('read')
                for changes in ({'principal': 'other-owner'}, {'profile_id': 'other-profile'},
                                {'profile': {'timezone': 'Asia/Shanghai'}}, {'allowed_sessions': []}):
                    after_wait.append(lambda changes=changes: self.h.identity.update(changes))
                    with self.assertRaises(PermissionError): kwargs['scoring'].analysis.analyze(None)
                    self.h.identity = deepcopy(IDENTITY)
                for key in ('user_id', 'profile_name', 'session_key', 'model'):
                    good = row[key]; row[key] = None
                    with self.assertRaises((PermissionError, ValueError)):
                        kwargs['scoring'].analysis.analyze(None)
                    row[key] = good
                    after_wait.append(lambda key=key: row.update({key: None}))
                    with self.assertRaises((PermissionError, ValueError)):
                        kwargs['scoring'].analysis.analyze(None)
                    row[key] = good
                self.assertEqual(trace.count('declared-native-analysis-port'), calls_before)
                self.assertEqual(grants[scope_key]['bilibili'], {'read'})
                self.assertFalse(preferences.get(IDENTITY['principal'], IDENTITY['profile'])
                                 ['values']['auto_collect_follow_enabled'])
                self.h.identity.pop('allowed_sessions')
                with self.assertRaises(PermissionError): kwargs['identity_provider']()
                self.h.identity = deepcopy(IDENTITY)
                # Wrong actual current home cannot fall back to default.
                constants.get_hermes_home = lambda: self.h.root / 'wrong-profile'
                with self.assertRaises(PermissionError): kwargs['scoring'].analysis.analyze(None)
            OBSERVATIONS.append(dict(check='shared-factory-contract', factory=factory_calls,
                trace=trace, consumes=len(consumes), core='actual current CoreStore + PreferencesClient',
                u07='actual ConnectionService/BilibiliSource/bind_connection_sources; protocol nav fixture',
                native='NOT_RUN; declared U08 analysis/scorer ports fake',
                job='NOT_RUN; frozen U08 job source inspected only'))
        finally:
            store.close()


def main():
    global PRIVATE_SOURCE, OUTPUT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--private-source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--case', choices=['all', 'factory', 'u07', 'author-batch'], default='all')
    args = parser.parse_args()
    PRIVATE_SOURCE = args.private_source.resolve(); OUTPUT = args.output.resolve()
    OUTPUT.mkdir(parents=True, exist_ok=True, mode=0o700)
    if Path.home().joinpath('.control-plane/failover/STOP_REQUESTED').exists():
        raise SystemExit('STOP_REQUESTED')
    # Select exact cases to avoid inheriting/repeating the capture checks.
    suite = unittest.TestSuite()
    if args.case == 'all':
        suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(CaptureTests))
    if args.case == 'author-batch':
        for name in ('test_batch_distinct_author_work_canonical_retry_and_digest',
                     'test_batch_invalid_or_revoked_never_emits_partial_author_data',
                     'test_actual_hook_full_artifact_reader_native_ids_and_private',
                     'test_identity_profile_event_and_hash_fail_before_scoring',
                     'test_oversize_and_missing_truthful_rejection_keeps_digest'):
            suite.addTest(CaptureTests(name))
    if args.case in ('all', 'factory', 'author-batch'):
        suite.addTest(FactoryTests('test_shared_factory_exact_ports_current_identity_before_report'))
    if args.case in ('all', 'u07'):
        suite.addTest(FactoryTests('test_actual_current_u07_read_binding_and_denied_writes'))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    report = dict(status='PASS' if result.wasSuccessful() else 'FAIL', tests=result.testsRun,
                  failures=len(result.failures), errors=len(result.errors), observations=OBSERVATIONS,
                  actual_native_U08_integration='NOT_RUN', real_model='NOT_RUN', real_bili_effects='NOT_RUN')
    (OUTPUT / 'checks.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    return 0 if result.wasSuccessful() else 1


if __name__ == '__main__':
    raise SystemExit(main())
