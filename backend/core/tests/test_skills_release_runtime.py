import asyncio
import importlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from datetime import datetime, timezone

from adapters.secretary_school.tests import test_runtime as runtime_tests
from adapters.secretary_school.tests.test_skill_candidates import document, Scenarios


class TrustedScenarioBoundsTests(unittest.TestCase):
    def test_outer_deadline_preserves_probe_diagnostics_and_replays_once(self):
        from assisthub_core.skills_release import runtime
        # The probe must have trusted ancestors. A source checkout can live under
        # a shared scratch root; that is correctly rejected by production code.
        # Use an owned private fixture location without weakening that check.
        with tempfile.TemporaryDirectory(prefix='mimi-scenario-probe-', dir=Path.home()) as directory:
            command = Path(directory) / 'probe'
            command.write_text('#!/bin/sh\nexit 1\n'); command.chmod(0o700)
            replayed = []
            runner = runtime.TrustedScenarioCommand([str(command)], replay=lambda: replayed.append(True))
            observation = {'status': 'unknown', 'observed': None, 'reason': 'probe_exception',
                'evidence': [{'failure_stage': 'conversation', 'exception_type': 'TimeoutError',
                    'usage_refs': ['durable-fixture-ref'], 'tool_trace': [{'name': 'skills_list', 'outcome': 'listed'}]}]}
            with patch.object(runtime.subprocess, 'run', return_value=SimpleNamespace(
                    returncode=0, stdout=json.dumps(observation))) as run:
                self.assertEqual(runner.run({'content_hash': 'fixture'}, 'positive'), observation)
            self.assertEqual(run.call_args.kwargs['timeout'], 70)
            self.assertEqual(run.call_args.kwargs['env'], {'PATH': '/usr/bin:/bin', 'PYTHONDONTWRITEBYTECODE': '1'})
            self.assertEqual(json.loads(run.call_args.kwargs['input'])['scenario'], 'positive')
            self.assertEqual(replayed, [True])
            replayed.clear()
            with patch.object(runtime.subprocess, 'run', side_effect=runtime.subprocess.TimeoutExpired(
                    [str(command)], 70, output='private-provider-output')):
                failed = runner.run({}, 'positive')
            self.assertEqual(failed, {'status': 'unknown', 'observed': None, 'evidence': []})
            self.assertEqual(replayed, [True])
            self.assertNotIn('private-provider-output', str(failed))


class ReleaseRuntimeTests(unittest.TestCase):
    setUp = runtime_tests.RuntimeTests.setUp
    call = runtime_tests.RuntimeTests.call
    def test_factory_same_store_real_records_confirmation_discovery_revoke(self):
        path=Path(__file__).resolve().parents[1]/'assisthub_core/skills_release/runtime.py'
        self.assertTrue(path.is_file(),'release runtime factory missing')
        runtime=importlib.import_module('assisthub_core.skills_release.runtime')
        eid=self.call('enroll_learning_book',{})['data']['enrollment_id']
        self.call('study_book',{'enrollment_id':eid,'batch_limit':1})
        records=runtime.LearningRecords(self.store,'owner')
        snapshot=records.for_enrollment(eid)
        self.assertEqual(len(snapshot),1)
        from adapters.secretary_school.discovery import FilesystemDiscovery
        publish=self.root/'publish';publish.mkdir()
        target=self.root/'target';target.mkdir()
        discovery=FilesystemDiscovery(publish,{'mimi-secretary':target})
        factory=runtime.release_factory(owner='owner',root=publish,profiles=['mimi-secretary'],
            school_uid=os.geteuid()+10000,discovery=discovery,tools=['read_calendar'],scenarios=Scenarios(),
            confirmations=runtime.BoundConfirmations(self.verifier))
        from assisthub_core.service_host import CoreServiceHost
        host=CoreServiceHost(self.store,{'secretary-school':{'owner':'owner','profile':'secretary-school','chat':'chat'}},factory)
        self.assertIs(host.release.store,self.store)
        doc=document();doc['provenance']=list(snapshot)
        draft=host.release.save(doc);self.assertEqual(draft['state'],'tested')
        now=datetime.now(timezone.utc)
        action=host.release.stage(doc['skill_id'],draft['version'],['mimi-secretary'],now)
        event=dict(self.event,text='确认发布 '+action['body_hash']);event.pop('upload')
        auth=self.signer.issue(event,'confirm_skill_release',{'binding_hash':action['body_hash']})
        host.release.approve(action['id'],auth,now)
        self.assertEqual(host.release.execute(action['id'],now)['status'],'ok')
        self.assertIsNotNone(discovery.reload_view('mimi-secretary',doc['skill_id']))
        host.learning['secretary-school'].call('manage',{'enrollment_id':eid,'operation':'revoke'})
        self.assertIsNone(discovery.reload_view('mimi-secretary',doc['skill_id']))
        with self.assertRaises(PermissionError):
            host.release.approve(action['id'],auth,now)

    def test_no_model_confirmation_or_fabricated_record(self):
        path=Path(__file__).resolve().parents[1]/'assisthub_core/skills_release/runtime.py'
        self.assertTrue(path.is_file(),'release runtime factory missing')
        runtime=importlib.import_module('assisthub_core.skills_release.runtime')
        self.assertFalse(runtime.BoundConfirmations(self.verifier).verify({'approved':True},'hash'))
        self.assertEqual(runtime.LearningRecords(self.store,'owner').read(('model-record',)),{})
        with self.assertRaises(ValueError): runtime.TrustedScenarioCommand(['python','-c','print("ok")'])

    def test_native_skill_candidate_calls_real_p2_skill_port_with_usage(self):
        self.assertTrue(hasattr(self.broker,'draft_candidate'),'host skill P2 runtime missing')
        eid=self.call('enroll_learning_book',{})['data']['enrollment_id']
        self.call('study_book',{'enrollment_id':eid,'batch_limit':1})
        from assisthub_core.skills_release.runtime import LearningRecords
        records=LearningRecords(self.store,'owner').for_enrollment(eid)
        calls=[]
        from adapters.intelligence.openrouter_client import HTTPResponse
        async def transport(url, headers, body, timeout):
            payload=json.loads(body['messages'][1]['content'])['input'];calls.append(payload)
            doc=document();doc['provenance']=list(records)
            return HTTPResponse(200,{'choices':[{'finish_reason':'stop','message':{'content':json.dumps(doc)}}]})
        self.broker.transport=transport
        result=asyncio.run(self.broker.draft_candidate(eid,'形成秘书工作候选'))
        self.assertEqual(result['status'],'ok',result)
        self.assertEqual(result['data']['document']['provenance'],list(records))
        self.assertEqual(len(calls),1)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM usage_ledger').fetchone()[0],2)

    def test_native_commands_only_explicit_signed_text_stage_confirm_publish(self):
        self.assertTrue(hasattr(self.broker,'host_command'),'native release command bridge missing')
        from assisthub_core.skills_release.runtime import release_factory, BoundConfirmations, LearningRecords
        from adapters.secretary_school.discovery import FilesystemDiscovery
        publish=self.root/'publish';publish.mkdir();target=self.root/'target';target.mkdir()
        self.broker.release=release_factory(owner='owner',root=publish,profiles=['mimi-secretary'],
            school_uid=os.geteuid()+10000,discovery=FilesystemDiscovery(publish,{'mimi-secretary':target}),tools=['read_calendar'],
            scenarios=Scenarios(),confirmations=BoundConfirmations(self.verifier))(self.store)
        eid=self.call('enroll_learning_book',{})['data']['enrollment_id'];self.call('study_book',{'enrollment_id':eid,'batch_limit':1})
        records=LearningRecords(self.store,'owner').for_enrollment(eid)
        from adapters.intelligence.openrouter_client import HTTPResponse
        async def transport(*args):
            doc=document();doc['provenance']=list(records)
            return HTTPResponse(200,{'choices':[{'finish_reason':'stop','message':{'content':json.dumps(doc)}}]})
        self.broker.transport=transport
        from adapters.secretary_school.school_commands import parse_command
        def native(text):
            event=dict(self.event,text=text);event.pop('upload')
            name,args=parse_command(text)
            return self.call(name,args,event)
        drafted=native('生成技能候选：'+eid+' 形成会议简报');self.assertEqual(drafted['data']['state'],'tested',drafted)
        stage=native('准备发布技能：meeting-brief 1 mimi-secretary');self.assertEqual(stage['status'],'ok',stage)
        action=stage['data']
        forged=self.call('confirm_school_release',{'action_id':action['id'],'binding_hash':action['body_hash']})
        self.assertEqual(forged['status'],'failed')
        result=native('确认发布：'+str(action['id'])+' '+action['body_hash']);self.assertEqual(result['status'],'ok',result)

    def test_pause_restart_resume_does_not_permanently_revoke_source(self):
        self.assertTrue(hasattr(importlib.import_module('assisthub_core.skills_release.runtime'),'refresh_visibility'),'restart visibility repair missing')
        from assisthub_core.skills_release.runtime import release_factory, BoundConfirmations, LearningRecords, refresh_visibility
        from adapters.secretary_school.discovery import FilesystemDiscovery
        publish=self.root/'publish';publish.mkdir();target=self.root/'target';target.mkdir()
        discovery=FilesystemDiscovery(publish,{'mimi-secretary':target})
        factory=release_factory(owner='owner',root=publish,profiles=['mimi-secretary'],school_uid=os.geteuid()+10000,
          discovery=discovery,tools=['read_calendar'],scenarios=Scenarios(),confirmations=BoundConfirmations(self.verifier))
        release=factory(self.store)
        eid=self.call('enroll_learning_book',{})['data']['enrollment_id'];self.call('study_book',{'enrollment_id':eid,'batch_limit':1})
        doc=document();doc['provenance']=list(LearningRecords(self.store,'owner').for_enrollment(eid))
        draft=release.save(doc);now=datetime.now(timezone.utc)
        action=release.stage('meeting-brief',1,['mimi-secretary'],now)
        event=dict(self.event,text='确认发布 '+action['body_hash']);event.pop('upload')
        release.approve(action['id'],self.signer.issue(event,'confirm_skill_release',{'binding_hash':action['body_hash']}),now)
        self.assertEqual(release.execute(action['id'],now)['status'],'ok')
        self.broker.learning.call('manage',{'enrollment_id':eid,'operation':'pause'})
        factory(self.store);refresh_visibility(self.store,release,'owner')
        self.assertIsNone(discovery.reload_view('mimi-secretary','meeting-brief'))
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM secretary_skill_revoked_sources').fetchone()[0],0)
        self.broker.learning.call('manage',{'enrollment_id':eid,'operation':'resume'})
        self.assertEqual(discovery.reload_view('mimi-secretary','meeting-brief')['version'],1)

    def test_large_candidate_notes_refused_before_provider(self):
        eid=self.call('enroll_learning_book',{})['data']['enrollment_id'];self.call('study_book',{'enrollment_id':eid,'batch_limit':1})
        row=self.store.conn.execute('SELECT note_json FROM school_records WHERE enrollment_id=?',(eid,)).fetchone()
        note=json.loads(row[0]);note['author_claim']='x'*100000
        self.store.conn.execute('UPDATE school_records SET note_json=? WHERE enrollment_id=?',(json.dumps(note),eid))
        from adapters.intelligence.openrouter_client import HTTPResponse
        from assisthub_core.skills_release.runtime import LearningRecords
        async def transport(*args):
            self.calls.append('oversized-provider-attempt')
            doc=document();doc['provenance']=list(LearningRecords(self.store,'owner').for_enrollment(eid))
            return HTTPResponse(200,{'choices':[{'finish_reason':'stop','message':{'content':json.dumps(doc)}}]})
        self.broker.transport=transport
        before=len(self.calls)
        result=asyncio.run(self.broker.draft_candidate(eid,'draft bounded input'))
        self.assertEqual(result['status'],'failed')
        self.assertEqual(len(self.calls),before)

    def test_large_record_collection_sends_only_three_host_selected_records(self):
        eid=self.call('enroll_learning_book',{})['data']['enrollment_id'];self.call('study_book',{'enrollment_id':eid,'batch_limit':1})
        row=self.store.conn.execute('SELECT * FROM school_records WHERE enrollment_id=?',(eid,)).fetchone()
        for number in range(20):
            values=list(row);values[1]='extra%03d'%number;values[2]='operation%03d'%number
            self.store.conn.execute('INSERT INTO school_records VALUES (?,?,?,?,?,?,?)',values)
        from adapters.intelligence.openrouter_client import HTTPResponse
        async def transport(url, headers, body, timeout):
            payload=json.loads(body['messages'][1]['content'])['input']
            self.assertEqual(len(payload['reading_records']),3)
            self.assertLessEqual(len(json.dumps(payload).encode()),64*1024)
            doc=document();doc['provenance']=list(payload['reading_records'])
            return HTTPResponse(200,{'choices':[{'finish_reason':'stop','message':{'content':json.dumps(doc)}}]})
        self.broker.transport=transport
        result=asyncio.run(self.broker.draft_candidate(eid,'only bounded records'))
        self.assertEqual(result['status'],'ok',result)
        self.assertEqual(len(result['data']['document']['provenance']),3)

    def test_publish_apply_then_finish_error_is_unknown_and_redacted(self):
        from unittest.mock import Mock
        release=Mock()
        applied=[]
        def execute(action_id, now):
            applied.append(action_id)
            raise OSError('private-path-and-secret-diagnostic')
        release.execute.side_effect=execute
        self.broker.release=release
        action={'id':'abc','body_hash':'sha256:'+'f'*64}
        from unittest.mock import patch
        args={'action_id':'abc','binding_hash':action['body_hash']}
        event=dict(self.event,text='确认发布：abc '+action['body_hash']);event.pop('upload')
        with patch('assisthub_core.actions._row',return_value=action):
            result=self.call('confirm_school_release',args,event)
        self.assertEqual(applied,['abc'])
        self.assertEqual(result['status'],'unknown')
        self.assertNotIn('private-path',str(result));self.assertNotIn('secret-diagnostic',str(result))
