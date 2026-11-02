"""Real emitted helper -> uniquely registered plugin -> signed in-process broker.

Only Hermes registry/identity/session scaffolding and socket transport are fakes.
The helper's admission, byte hash, typed result checks, plugin, verifier, consumer
and Store/readback run unchanged. No installed Hermes/AF_UNIX claim is made.
"""
import asyncio
from contextlib import suppress
import hashlib
import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

from adapters.secretary_school.tests.test_student_ics_input import InputFixture,calendar,master
from deploy.hermes.plugins.school_ingress.tests.test_student_ics_ingress import NativeFixture


class StudentICSHelperTests(InputFixture,NativeFixture,unittest.TestCase):
    def setup_broker(self):
        self.setup_native()
        path=Path(__file__).with_name('patch_hermes_student_identity.py')
        spec=importlib.util.spec_from_file_location('b07_student_patcher',path)
        self.patcher=importlib.util.module_from_spec(spec);spec.loader.exec_module(self.patcher)
        # Execute the exact helper emitted into Hermes, including its real hash.
        namespace=dict(asyncio=asyncio,suppress=suppress)
        source='class Runner:\n'+self.patcher.INBOUND_HELPERS.replace(
            'SCHOOL_HASH_PENDING',self.patcher.SCHOOL_PLUGIN_SHA256)
        exec(compile(source,str(path),'exec'),namespace)
        self.runner=namespace['Runner']()
        self.runner._set_session_env=lambda ctx:()
        self.runner._clear_session_env=lambda tokens:None
        registry=ModuleType('hermes_cli.plugins')
        self.hooks={}
        self.plugin.register(SimpleNamespace(register_hook=lambda name,callback:
            self.hooks.setdefault(name,[]).append(callback)))
        registry.iter_hook_callbacks=lambda name:tuple(self.hooks.get(name,()))
        identity=ModuleType('gateway.session_identity')
        identity.identity_of=lambda source:SimpleNamespace(runtime_profile='school')
        control=patch.dict(sys.modules,{'hermes_cli.plugins':registry,'gateway.session_identity':identity})
        control.start();self.addCleanup(control.stop)

    def invoke_helper(self):
        # Tests never call pre_command or supply the helper-only admission flag.
        return asyncio.run(self.runner._hm_student_bound_callback(self.native,self.source,'session:chat'))

    def transport(self):
        from adapters.secretary_school.broker import BrokerClient
        async def call(client,name,args,credential):
            return await self.broker.call(name,args,credential)
        return patch.object(BrokerClient,'call',call)

    def test_actual_helper_hash_and_ics_receipts_replay(self):
        self.assertEqual(hashlib.sha256(Path(self.plugin.__file__).read_bytes()).hexdigest(),
            self.patcher.SCHOOL_PLUGIN_SHA256)
        self.assertEqual(self.hooks['pre_command'],[self.plugin.pre_command])
        self.admit()
        with self.transport():
            first=self.invoke_helper();again=self.invoke_helper()
        self.assertEqual(first,('Student completed.','completed'));self.assertEqual(again,first)
        self.assertEqual(self.counts(),(2,2,0,0,0))
        outcome=self.plugin._results[self.plugin._event_key(self.who)]
        self.assert_receipts(outcome.receipt)

    def test_helper_rejects_drifted_hash_before_broker(self):
        from adapters.secretary_school.broker import BrokerClient
        self.admit()
        with patch('hashlib.sha256',return_value=SimpleNamespace(hexdigest=lambda:'0'*64)), \
                patch.object(BrokerClient,'call',side_effect=AssertionError('hash bypass')) as call:
            self.assertEqual(self.invoke_helper()[1],'refused')
        call.assert_not_called();self.assertEqual(self.counts(),(0,0,0,0,0))

    def test_helper_malformed_ics_and_missing_file_stay_unknown(self):
        samples=(
            'BEGIN:VCALENDAR\r\nNOT AN ICS PROPERTY\r\nEND:VCALENDAR\r\n',
            'BEGIN:VCALENDAR\r\nBEGIN:VTODO\r\nEND:VCALENDAR\r\n',
            calendar(master()+'\r\nBEGIN:VALARM\r\nEND:VTODO'),None)
        for index,text in enumerate(samples):
            with self.subTest(index=index):
                if text is None:self.file.unlink()
                else:self.write_ics(text)
                self.admit('malformed-'+str(index))
                with self.transport():result=self.invoke_helper()
                self.assertEqual(result[1],'unknown',result)
                self.assertEqual(self.counts(),(0,0,0,0,0))

    def test_helper_expansion_budgets_stay_unknown_without_effects(self):
        samples=(calendar(*(f'UID:u{i}\r\nDTSTART:20261007T040000Z\r\nRRULE:FREQ=DAILY;COUNT=1000' for i in range(2))),
            calendar('UID:long\r\nDTSTART:20261007T040000Z\r\nRRULE:FREQ=DAILY;COUNT=1000\r\nSUMMARY:'+'x'*9000))
        self.binding['window_end']='2030-01-01';self.save_bindings()
        for index,text in enumerate(samples):
            with self.subTest(index=index):
                self.write_ics(text);self.admit('budget-'+str(index))
                with self.transport():self.assertEqual(self.invoke_helper()[1],'unknown')
                self.assertEqual(self.counts(),(0,0,0,0,0))

    def test_helper_partial_effect_stays_unknown_without_resend(self):
        from assisthub_core.core_protocol import CoreUnavailable
        self.admit();actual=self.core_client.ingest;sent=[]
        def interrupted(envelope):
            sent.append(envelope)
            if len(sent)==2:raise CoreUnavailable('injected second ingest unavailable')
            return actual(envelope)
        with self.transport(),patch.object(self.core_client,'ingest',side_effect=interrupted):
            self.assertEqual(self.invoke_helper()[1],'unknown')
            self.assertEqual(self.invoke_helper()[1],'unknown')
        self.assertEqual(len(sent),2);self.assertEqual(self.counts(),(1,1,0,0,0))

    def test_all_existing_student_commands_reach_signed_broker_after_hash_check(self):
        from adapters.secretary_school.broker import BrokerClient
        from adapters.secretary_school.school_commands import STUDENT_COMMANDS,parse_command
        texts=('student deadline school task','student case read admin case',
            'student case create admin {"kind":"visa","subject":"Fixture"}',
            *(f'student admin {op} admin {{}}' for op in
              ('set_admin_phase','request_admin_supplement','decide_admin_case','close_admin_case')))
        calls=[]
        async def transport(client,name,args,credential):
            event=self.verifier.verify(credential,name,args)
            calls.append((name,args,event))
            # Explicit business refusal proves traversal, without fabricating a
            # success receipt or executing unrelated administrative operations.
            return dict(applied=False,reason='student_dependency_unconfigured')
        for index,text in enumerate(texts):
            with self.subTest(text=text):
                self.native.text=text;self.admit('legacy-'+str(index))
                with patch.object(BrokerClient,'call',transport):result=self.invoke_helper()
                self.assertEqual(result[1],'refused')
                self.assertEqual(len(calls),index+1)
                self.assertEqual(calls[-1][:2],parse_command(text))
                self.assertEqual(calls[-1][2],dict(self.who,text=text))
        self.assertEqual({call[0] for call in calls},STUDENT_COMMANDS)
        self.assertEqual(self.counts(),(0,0,0,0,0))


if __name__=='__main__':unittest.main()
