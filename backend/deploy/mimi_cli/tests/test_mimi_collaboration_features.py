import base64
import os
from pathlib import Path
import tempfile
import unittest

from deploy.mimi_cli.mimi_collaboration_features import OwnedBrowser, meeting_options
from adapters.browser_runtime.host import BrowserHostError


class MeetingOptionsTests(unittest.TestCase):
    def test_current_host_mapping_and_audio_port(self):
        class Owner:
            core = app = client = object()
            principal, profile = 'p', 'q'
        owner = Owner()
        result = meeting_options(owner)
        self.assertIs(result['enterprise_meetings']['client'], owner.client)
        self.assertEqual(result['enterprise_meetings']['selectors'], {('p', 'q'): 'live-owner'})
        self.assertNotIn('meeting_audio', result)
        with self.assertRaises(ValueError):
            meeting_options(owner, audio=object())


@unittest.skipUnless(os.getenv('MIMI_TEST_CHROMIUM'), 'set MIMI_TEST_CHROMIUM for real browser')
class ActualBrowserTests(unittest.TestCase):
    def test_owned_browser_render_input_and_cleanup(self):
        allowed = [True]
        browser = OwnedBrowser(lambda **scope: allowed[0] and scope == dict(principal='p', profile='q', session_id='s'),
                               executable=os.environ['MIMI_TEST_CHROMIUM'])
        self.addCleanup(browser.close)
        identity = dict(authenticated=True, principal='p', profile='q')
        with tempfile.TemporaryDirectory() as root:
            page = Path(root) / 'page.html'
            page.write_text('<h1>Local browser proof</h1><input id="x" style="position:absolute;left:40px;top:100px;width:240px;height:40px">')
            self.assertEqual(browser.call('context', {'session_id':'s'}, identity)['availability'], 'available')
            state = browser.call('open', {'session_id':'s'}, identity)
            browser.navigate('p', 'q', 's', page.as_uri())
            frame = browser.call('frame', {'handle':state['handle'], 'generation':1}, identity)
            self.assertTrue(base64.b64decode(frame['frame']['data_base64']).startswith(b'\x89PNG'))
            state = browser.call('takeover', {'handle':state['handle'], 'generation':1}, identity)
            h, g = state['handle'], state['generation']
            browser.call('input', dict(handle=h, generation=g, kind='click', x=100, y=120), identity)
            browser.call('input', dict(handle=h, generation=g, kind='key', key='A'), identity)
            async def read():
                engine = browser.service._bindings[('p','q','s')]['bound'].engine
                return await engine._page.locator('#x').input_value()
            self.assertEqual(browser._run(read()), 'A')
            state = browser.call('renew', dict(handle=h, generation=g), identity)
            state = browser.call('release', dict(handle=h, generation=g), identity)
            self.assertEqual(state['control'], 'agent')
            self.assertFalse(browser.call('disconnect', dict(handle=h, generation=state['generation']), identity)['released'])
            allowed[0] = False
            with self.assertRaises(BrowserHostError):
                browser.call('context', {'session_id':'s'}, identity)
        browser.close()
        self.assertFalse(browser.thread.is_alive())


class PreparedMinutesCoreTests(unittest.TestCase):
    def test_real_core_preparation_commit_and_stale_rejection(self):
        from core.tests.test_enterprise_host import EnterpriseSocketTests
        from deploy.mimi_cli.mimi_collaboration_features import PreparedMinutes
        from types import SimpleNamespace
        fixture = EnterpriseSocketTests('test_confirmation_and_receipts_over_socket')
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        owner = SimpleNamespace(client=fixture.client, bindings=SimpleNamespace(session_context=fixture.context),
                                _select=lambda auth: 'trusted' if auth == 'owned' else None)
        segment = dict(text='Plan the follow-up.', start_ms=0, end_ms=100)
        provider_calls = []
        def provider(snapshot):
            # A second Core call here would deadlock if preparation held the effect fence.
            provider_calls.append(fixture.call('meetings', 'load_transcript', {'transcript_id':'meeting'}))
            return dict(decisions=[], disagreements=[], unresolved=[], actions=[dict(text='Plan the follow-up', segment_indices=[0])])
        prepared = PreparedMinutes(owner, provider)
        fixture.bind(minutes_generator=prepared)
        fixture.call('meetings', 'save_transcript', dict(transcript_id='meeting', expected_revision=0, segments=[segment]))
        self.assertTrue(prepared.prepare('owned', 'meeting', 1)['prepared'])
        view = fixture.call('meetings', 'get_minutes', dict(transcript_id='meeting', revision=1))['payload']
        self.assertEqual(view['sections']['actions'][0]['segmentIndexes'], [0])
        self.assertEqual(len(provider_calls), 1)
        import hashlib
        from assisthub_core.enterprise_meetings.action_repository import encode
        from assisthub_core.enterprise_auth.grants import Grant, AuthoritySnapshot
        from datetime import timedelta
        proposal = hashlib.sha256(encode(['meeting', 1, view['sections']['actions'][0]]).encode()).hexdigest()
        grants = fixture.value.authority.grants + tuple(Grant('customer-a', 'alice', 'owner',
            'meeting_action', proposal, action, fixture.now + timedelta(days=1), False)
            for action in ('read', 'write'))
        fixture.value = fixture.projection.TrustedProjection(fixture.binding, 'owner', AuthoritySnapshot('alice', True, grants))
        minute = dict(text='Plan the follow-up', sources=[dict(transcript_id='meeting', revision=1, **segment)])
        request = dict(idempotency_key='intent', minute=minute, assignee='alice', deadline='2026-11-30')
        receipt = fixture.call('meetings', 'confirm_action', request)['payload']
        self.assertEqual(receipt['status'], 'created')
        self.assertEqual(fixture.call('meetings', 'confirm_action', request)['payload'], receipt)
        self.assertEqual(fixture.call('meetings', 'receipt_by_key', {'idempotency_key':'intent'})['payload'], receipt)
        self.assertEqual(fixture.server.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0], 1)
        fixture.call('meetings', 'save_transcript', dict(transcript_id='meeting', expected_revision=1, segments=[segment]))
        with self.assertRaises(ValueError):
            prepared.prepare('owned', 'meeting', 1)
        from dataclasses import replace
        revoked = tuple(replace(g, revoked=True) if (g.object_kind, g.object_id, g.action) ==
                        ('enterprise_meetings', 'get_minutes', 'execute') else g for g in grants)
        fixture.value = fixture.projection.TrustedProjection(fixture.binding, 'owner', AuthoritySnapshot('alice', True, revoked))
        with self.assertRaises(PermissionError):
            prepared.prepare('owned', 'meeting', 2)
        self.assertEqual(len(provider_calls), 1)

    def test_rejects_invalid_model_sources(self):
        from deploy.mimi_cli.mimi_collaboration_features import validate_minutes_output
        snapshot = {'segments':[{'text':'x'}]}
        for index in (-1, 1, True):
            output = dict(decisions=[], disagreements=[], unresolved=[], actions=[dict(text='x', segment_indices=[index])])
            with self.assertRaises(ValueError):
                validate_minutes_output(snapshot, output)


@unittest.skipUnless(os.getenv('MIMI_TEST_NATIVE_SOURCE'), 'pinned native SessionDB path required')
class MeetingC1IntegrationTests(unittest.TestCase):
    def test_current_c1_admission_core_receipts_and_revocation(self):
        import sys, uuid
        from types import SimpleNamespace
        from assisthub_core.server import CoreServer
        from assisthub_core.tools.authority import HostIdentity
        from assisthub_core.ui26_profiles import NativeReadback
        from deploy.mimi_cli.mimi_enterprise import MimiEnterprise
        from deploy.mimi_cli.mimi_collaboration_features import MeetingAdmission, PreparedMinutes, meeting_options
        from server.shared.ui26_host import create_application
        from server.app import Request
        sys.path.insert(0, os.environ['MIMI_TEST_NATIVE_SOURCE'])
        from hermes_state import SessionDB
        self.addCleanup(lambda: sys.path.remove(os.environ['MIMI_TEST_NATIVE_SOURCE']))
        with tempfile.TemporaryDirectory(prefix='meeting-c1-', dir='/private/tmp') as td:
            root=Path(td); account=str(uuid.uuid4()); owner=MimiEnterprise(root,'owner','default',account)
            core=CoreServer(root/'core.db',root/'blobs',root/'core.sock',host_socket_path=root/'host.sock',material_turn_verifier=owner.material_turn_verifier)
            owner.bind_core(core); core.start(); native=SessionDB(root/'native.db')
            identity=HostIdentity('owner','default',account,'shared',1); port=object()
            core.services.material_staging_dir=str(root/'stage'); (root/'stage').mkdir(mode=0o700)
            options=owner.application_options(SimpleNamespace(runner=SimpleNamespace(_session_db=native)),None,lambda:identity)
            if os.getenv('MIMI_REAL_MODEL_TEST') == '1':
                import json
                from gateway.run import _resolve_runtime_agent_kwargs, _resolve_gateway_model
                from ui26_rating import HermesRatingAnalysis
                from deploy.mimi_cli.mimi_collaboration_features import HermesMinutesProvider
                config=json.loads(Path('/tmp/mimi-real-provider-20261105/config.json').read_text())
                os.environ['DEEPSEEK_API_KEY']=Path(config['provider_key_file']).expanduser().read_text().strip()
                runtime=_resolve_runtime_agent_kwargs()
                if runtime.pop('_fallback_notice', None): raise RuntimeError('unexpected_native_fallback')
                runtime['model']=runtime.get('model') or _resolve_gateway_model()
                if runtime['model'] != config['model']: raise RuntimeError('native_model_mismatch')
                provider=HermesMinutesProvider.__new__(HermesMinutesProvider)
                provider.runtime=HermesRatingAnalysis(session_id='meeting-test-resolution', runtime_kwargs=runtime)
            else:
                provider = lambda _: dict(decisions=[],disagreements=[],unresolved=[],actions=[dict(text='Send the notes',segment_indices=[0])])
            prepared=PreparedMinutes(owner,provider);options['finance_import']['minutes_generator']=prepared
            profile=dict(bindings={'mimi':'default'},config_revision='1',native_port=port,clients={'default':object()},issuer_id='test',issuer_key=b'x'*32)
            auth=dict(authenticated=True,principal='owner',profile='default')
            app=create_application(core.services,root=Path(__file__).resolve().parents[4]/'frontend',identity_for=lambda _:auth,
                verify_session=lambda _:'live-owner',native_for=lambda _:None,selectors={('owner','default'):'live-owner'},
                profile_config=dict(scopes={('owner','default'):profile}),materials=dict(registry_root=root/'materials',allowed_mimes=['application/pdf']),**options)
            owner.bind_application(app)
            app.services.update(meeting_options(owner))
            service=app.services['mimi_profiles'].services[('owner','default')]
            reservation=service.reserve('mimi','test'); attempt=service.mark_native_attempt(port,reservation['route_id'],reservation['revision'])
            route=service.complete_native(port,NativeReadback(attempt['route_id'],attempt['attempt_id'],attempt['native_sid'],'default','created'),attempt['revision'])
            sid=route['native_sid']; native.create_session(sid,'api_server')
            event=native.append_message(sid,'user','Create and summarize my meeting')
            owner.activate(auth,sid,str(event)); admission=MeetingAdmission(owner)
            def call(op,args):
                paths={'save_transcript':'save','load_transcript':'load','get_minutes':'minutes',
                       'confirm_action':'confirm','receipt':'receipt','receipt_by_key':'receipt-by-key'}
                status,result=app.handle(Request('POST','/api/features/enterprise_meetings/'+paths[op],{}, {},args))
                self.assertEqual(status,200)
                return result if op in ('confirm_action','receipt','receipt_by_key') else result['payload']
            admission2=None
            try:
                admission.create(auth,'meeting-one')
                segment=dict(text='Alice: I will send the meeting notes to the team tomorrow.',start_ms=0,end_ms=100)
                self.assertEqual(call('save_transcript',dict(transcript_id='meeting-one',expected_revision=0,segments=[segment]))['revision'],1)
                admission.admit(auth,'meeting-one','load_transcript'); admission.admit(auth,'meeting-one','get_minutes')
                self.assertEqual(call('load_transcript',{'transcript_id':'meeting-one'})['segments'],[segment])
                prepared.prepare(auth,'meeting-one',1)
                view=call('get_minutes',dict(transcript_id='meeting-one',revision=1))
                self.assertTrue(view['sections']['actions'])
                selected=view['sections']['actions'][0]
                self.assertEqual(selected['segmentIndexes'],[0])
                minute=dict(text=selected['text'].strip(),sources=[dict(transcript_id='meeting-one',revision=1,**segment)])
                proposal=admission.admit_confirmation(auth,minute,'owner','2026-11-30')['proposal']
                req=dict(idempotency_key='intent-1',minute=minute,assignee='owner',deadline='2026-11-30')
                receipt=call('confirm_action',req); self.assertEqual(receipt['status'],'created')
                self.assertEqual(call('confirm_action',req),receipt)
                self.assertEqual(call('receipt_by_key',{'idempotency_key':'intent-1'}),receipt)
                self.assertEqual(core.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0],1)
                owner.activate(auth,sid,str(event))
                before=[g for g in owner._authority.current().grants if g.object_kind=='enterprise_finance']
                admission.renew(auth)
                self.assertEqual(call('receipt',{'receipt_id':receipt['receipt_id']}),receipt)
                self.assertEqual([g for g in owner._authority.current().grants if g.object_kind=='enterprise_finance'],before)
                admission.revoke(auth,'meeting_action',proposal,'write'); admission.renew(auth)
                with self.assertRaises(PermissionError): admission.admit_confirmation(auth,minute,'owner','2026-11-30')
                from assisthub_core.enterprise_auth.grants import AuthoritySnapshot
                state=owner._authority.current()
                remaining=tuple(g for g in state.grants if g.object_kind not in ('enterprise_meetings','transcript','meeting_action'))
                owner._authority.replace(AuthoritySnapshot(state.principal,True,remaining))
                admission2=MeetingAdmission(owner); admission2.renew(auth)
                with self.assertRaises(PermissionError): admission2.admit_confirmation(auth,minute,'owner','2026-11-30')
                from server.shared.transport import ApiError
                with self.assertRaises(ApiError): call('confirm_action',req)
                self.assertEqual(call('receipt_by_key',{'idempotency_key':'intent-1'}),receipt)
                self.assertEqual(core.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0],1)
                with self.assertRaises(PermissionError): admission.admit(auth,'foreign','load_transcript')
                from dataclasses import replace
                state=owner._authority.current()
                revoked=tuple(replace(g,revoked=True) if (g.object_kind,g.object_id,g.action)==('transcript','meeting-one','read') else g for g in state.grants)
                owner._authority.replace(AuthoritySnapshot(state.principal,True,revoked))
                remaining=tuple(g for g in revoked if g.object_kind not in ('enterprise_meetings','transcript','meeting_action'))
                owner._authority.replace(AuthoritySnapshot(state.principal,True,remaining))
                admission2.close()
                admission2=MeetingAdmission(owner); admission2.renew(auth)
                with self.assertRaises(PermissionError): admission2.admit(auth,'meeting-one','load_transcript')
                with self.assertRaises(ApiError): call('load_transcript',{'transcript_id':'meeting-one'})
                with self.assertRaises(PermissionError): admission.create(dict(auth,principal='other'),'another')
            finally:
                admission.close()
                if admission2 is not None: admission2.close()
                owner.close();native.close();core.stop()
