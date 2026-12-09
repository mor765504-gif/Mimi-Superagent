"""Real S1/SQLite + Store transactions; TEST-ONLY U dispatch injection.

No claim of named socket/MCP registration or deployed admin routing.
"""
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch
from assisthub_core import admin_cases as core_admin, cases, context, contracts as c
from assisthub_core import store as core_store
from assisthub_core.store import Store, open_reader
from adapters.secretary_school import admin_cases as admin

NOW=datetime(2026,10,7,4,tzinfo=timezone.utc)


class AdminTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='assisthub-u-admin-',dir='/tmp');self.addCleanup(self.tmp.cleanup)
        self.store=Store(Path(self.tmp.name)/'core.db',Path(self.tmp.name)/'blobs');self.addCleanup(self.store.close)
        self.counter=0

    def command(self,op,args,owner='legacy',scope='shared'):
        with patch.dict(context.COMMANDS,{op:getattr(admin,op)}):
            return self.store.command(op,args,NOW,owner_ref=owner,scope=scope)

    def create(self,key='create',owner='legacy',scope='shared'):
        return self.command('create_admin_case',dict(kind='visa',subject='Visa application',request_key=key),owner,scope)['case']

    def evidence(self,case,phase,**facts):
        self.counter+=1
        env=c.make_envelope('manual','admin-'+str(self.counter),'admin_observation',
             {'admin_observation':dict(case_id=case['case_id'],phase=phase,**facts)},NOW.isoformat())
        self.store.ingest(env)
        row=self.store.conn.execute('SELECT * FROM source_events WHERE idempotency_key=?',(env['idempotency_key'],)).fetchone()
        return {k:row[k] for k in ('source','idempotency_key','version','content_hash')}

    def phase(self,case,phase,expected_phase_version=0,owner='legacy',scope='shared',**facts):
        return self.command('set_admin_phase',dict(case_id=case['case_id'],phase=phase,
            expected_case_version=case['version'],expected_phase_version=expected_phase_version,
            observation_ref=self.evidence(case,phase,**facts),request_key='phase:'+str(self.counter)),owner,scope)

    def read(self,case,owner='legacy',scope='shared'):
        return admin.read_admin_case(self.store.conn,case['case_id'],owner_ref=owner,scope=scope)

    def test_uconn_current_worktree_module_origins(self):
        repository=Path(__file__).resolve().parents[3]
        for module in (core_admin,cases,context,c,core_store):
            expected=repository/'core'/'assisthub_core'/(module.__name__.rsplit('.',1)[-1]+'.py')
            self.assertEqual(Path(module.__file__).resolve(),expected)
            print('Uconn module origin: '+module.__name__+' = '+str(expected),flush=True)
        self.assertEqual(Path(admin.__file__).resolve(),repository/'adapters/secretary_school/admin_cases.py')

    def test_uconn_all_finite_delegates_execute_actual_core_through_facade(self):
        outer=self
        class HostPort:
            def command(self,operation,args):
                return outer.command(operation,dict(args,request_key='uconn:'+operation))
            def read_admin_case(self,case_id):
                return admin.read_admin_case(outer.store.conn,case_id,owner_ref='legacy',scope='shared')
        consumer=admin.AdminCaseConsumer(HostPort())
        def call(operation,args):
            with patch.object(core_admin,operation,wraps=getattr(core_admin,operation)) as delegate:
                result=consumer.call(operation,args)
                delegate.assert_called_once()
                self.assertIs(delegate.call_args.args[0],self.store.conn)
                self.assertEqual(delegate.call_args.args[1],dict(args,request_key='uconn:'+operation))
                self.assertEqual(delegate.call_args.args[2],NOW)
                self.assertEqual(delegate.call_args.kwargs,{'owner_ref':'legacy','scope':'shared'})
                self.assertTrue(result['applied'],result)
                return result
        case=call('create_admin_case',{'kind':'visa','subject':'Visa application'})['case']
        def common(phase,case_version,phase_version,**facts):
            return dict(case_id=case['case_id'],expected_case_version=case_version,
                expected_phase_version=phase_version,observation_ref=self.evidence(case,phase,**facts))
        phase=call('set_admin_phase',dict(common('submitted',1,0),phase='submitted'))
        supplement=call('request_admin_supplement',common('needs_more',1,phase['phase_context']['version'],
            supplement_title='Transcript',counterparty='Registrar'))
        decision=call('decide_admin_case',dict(common('decided',1,supplement['phase_context']['version'],
            outcome='granted'),outcome='granted'))
        closed=call('close_admin_case',common('closed',decision['case']['version'],decision['phase_context']['version']))
        with patch.object(core_admin,'read_admin_case',wraps=core_admin.read_admin_case) as delegate:
            result=consumer.read(case['case_id'])
            delegate.assert_called_once_with(self.store.conn,case['case_id'],owner_ref='legacy',scope='shared')
        self.assertEqual(result['case'],closed['case']);self.assertEqual(result['phase'],'closed')
        self.assertEqual({step['object_kind'] for step in result['steps']},{'task','waiting'})
        self.assertFalse(self.store.conn.in_transaction)

    def test_uconn_actual_source_preparation_facade_and_core_decision(self):
        import hashlib
        from adapters.secretary_school.service import StudentHostAssembly
        case=self.create()
        grant={'owner_ref':'legacy','scope':'shared','operations':['read_admin_case','decide_admin_case'],
               'mail_account_ref':'person@example.test'}
        config={'checkpoint_dir':str(Path(self.tmp.name).resolve()/'checkpoints'),'school_grants':{},
                'admin_grants':{'admin':grant},'deadline_bindings':[]}
        outer=self
        class InProcessClient:
            # Transport substitute only: actual released Core owns the transaction.
            def service(self,domain,operation,args,*,scope):
                outer.assertEqual((domain,scope),('student_admin','admin'))
                return outer.store.student_admin(operation,args,NOW,admin_selector=scope,student_pack=config)
        assembly=StudentHostAssembly(self.store,config,host_socket='unused-test-socket',
            verifier=None,moodle_port=None,client=InProcessClient())
        payload={'admin_observation':{'case_id':case['case_id'],'phase':'decided','outcome':'granted'},
            'coverage':dict.fromkeys(('complete','thread_complete','attachments_complete','scope_resolved'),True),
            'body_hash':c.content_hash({'fixture':'body'}),'thread_hash':c.content_hash({'fixture':'thread'})}
        source_id='account:'+hashlib.sha256(b'person@example.test').hexdigest()+':semantic:uconn'
        receipt=self.store.ingest(c.make_envelope('gmail',source_id,'email_semantic',payload,NOW.isoformat()))
        args=dict(case_id=case['case_id'],expected_case_version=1,expected_phase_version=0,
                  receipt_id=receipt['receipt_id'],outcome='granted')
        actual_call=admin.AdminCaseConsumer.call
        with patch.object(admin.AdminCaseConsumer,'call',autospec=True,side_effect=actual_call) as facade, \
                patch.object(core_admin,'decide_admin_case',wraps=core_admin.decide_admin_case) as delegate:
            result=assembly._admin_source(assembly.admin['admin'],'decide_admin_case',args)
            self.assertEqual(facade.call_args.args[1:],('decide_admin_case',args))
            delegate.assert_called_once()
            self.assertEqual(delegate.call_args.args[1]['observation_ref']['content_hash'],receipt['content_hash'])
        self.assertTrue(result['applied'],result);self.assertEqual(self.read(case)['phase'],'decided')
        self.assertEqual(self.read(case)['case']['outcome'],'granted')
        before=self.business_rows()
        config['admin_grants']['admin']['operations']=['read_admin_case']
        with patch.object(core_admin,'decide_admin_case',wraps=core_admin.decide_admin_case) as delegate:
            refused=admin.AdminCaseConsumer(assembly.admin['admin']).call('decide_admin_case',args)
            delegate.assert_not_called()
        self.assertEqual(refused['reason'],'student_admin_grant_denied')
        self.assertEqual(self.business_rows(),before)

    def test_uconn_current_authority_change_refuses_write_and_read(self):
        case=self.create(owner='student',scope='school')
        args=dict(case_id=case['case_id'],phase='submitted',expected_case_version=1,expected_phase_version=0,
                  observation_ref=self.evidence(case,'submitted'),request_key='authority-change')
        self.assertEqual(self.read(case,'student','school')['case'],case)
        # A changed trusted caller binding must refresh actual object authority.
        current_owner='other-student'
        before=self.business_rows()
        with patch.object(core_admin,'set_admin_phase',wraps=core_admin.set_admin_phase) as delegate:
            result=self.command('set_admin_phase',args,current_owner,'school')
            delegate.assert_called_once()
        self.assertEqual(result['reason'],'authority_unavailable');self.assertEqual(self.business_rows(),before)
        with patch.object(core_admin,'read_admin_case',wraps=core_admin.read_admin_case) as delegate:
            with self.assertRaises(c.CommandAbort):self.read(case,current_owner,'school')
            delegate.assert_called_once()
        self.assertEqual(self.read(case,'student','school')['case'],case)

    def business_rows(self):
        tables=('cases','case_events','context_items','context_events','case_relations',
                'tasks','task_events','waiting','waiting_events')
        return {table:[tuple(row) for row in self.store.conn.execute('SELECT * FROM '+table+' ORDER BY rowid')]
                for table in tables}

    def test_uconn_late_typed_abort_propagates_until_caller_rolls_back_all_rows(self):
        case=self.create()
        first=self.command('request_admin_supplement',dict(case_id=case['case_id'],expected_case_version=1,
            expected_phase_version=0,request_key='uconn:first',observation_ref=self.evidence(case,'needs_more',
                supplement_title='First',counterparty='Registrar')))
        args=dict(case_id=case['case_id'],expected_case_version=1,expected_phase_version=1,
            waiting_id=first['waiting']['waiting_id'],expected_waiting_version=first['waiting']['version'],
            request_key='uconn:late',observation_ref=self.evidence(case,'needs_more',
                supplement_title='Later',counterparty='Different registrar'))
        before=self.business_rows()
        self.store.conn.execute('BEGIN IMMEDIATE')
        try:
            with patch.object(core_admin,'request_admin_supplement',wraps=core_admin.request_admin_supplement) as delegate:
                with self.assertRaises(c.CommandAbort) as raised:
                    admin.request_admin_supplement(self.store.conn,args,NOW,owner_ref='legacy',scope='shared')
                delegate.assert_called_once_with(self.store.conn,args,NOW,owner_ref='legacy',scope='shared')
            self.assertEqual(raised.exception.refusal.to_receipt()['reason'],'admin_counterparty_mismatch')
            self.assertTrue(self.store.conn.in_transaction)
            pending=self.business_rows()
            for table in ('tasks','task_events','case_relations'):
                self.assertGreater(len(pending[table]),len(before[table]),table)
        finally:
            self.store.conn.execute('ROLLBACK')
        self.assertEqual(self.business_rows(),before)
        self.assertFalse(self.store.conn.in_transaction)

    def test_uconn_public_facade_errors_unconfigured_and_exact_create_forwarding(self):
        from unittest.mock import Mock
        consumer=admin.AdminCaseConsumer()
        self.assertEqual(consumer.read('case'),{'status':'unavailable','reason':'student_admin_unconfigured'})
        self.assertEqual(consumer.create_from_turn('visa','Visa',{}),
                         {'applied':False,'reason':'student_admin_unconfigured'})
        for operation,args in (('execute',{}),('create_admin_case',[]),('create_admin_case',{'request_key':'forged'})):
            with self.assertRaises(ValueError):consumer.call(operation,args)
        for value in ('',None):
            with self.assertRaises(ValueError):consumer.read(value)
            with self.assertRaises(ValueError):consumer.create_from_turn(value,'Visa',{})
        port=Mock();credential={'synthetic':'credential'}
        result=admin.AdminCaseConsumer(port).create_from_turn('visa','Visa',credential)
        port.command.assert_called_once_with('create_admin_case',{'kind':'visa','subject':'Visa','credential':credential})
        self.assertIs(result,port.command.return_value)

    def test_acknowledgement_not_decision_or_close_and_real_context_link(self):
        case=self.create(); result=self.phase(case,'acknowledged')
        self.assertTrue(result['applied']); read=self.read(case)
        self.assertEqual(read['phase'],'acknowledged')
        self.assertEqual(read['case']['lifecycle'],'open');self.assertIsNone(read['case']['outcome'])
        self.assertEqual(read['case']['version'],1)
        self.assertEqual(read['phase_context']['domain'],'admin_phase')
        self.assertEqual(read['phase_context']['subject_key'],'case:'+case['case_id']+':admin_phase')
        self.assertEqual(read['phase_context']['owner_ref'],'legacy')
        self.assertEqual(read['relations'][0]['object_id'],read['phase_context']['context_id'])

    def test_needs_more_creates_steps_and_reuses_only_linked_waiting(self):
        case=self.create()
        args=dict(case_id=case['case_id'],expected_case_version=1,expected_phase_version=0,
            observation_ref=self.evidence(case,'needs_more',supplement_title='Provide transcript',counterparty='Registrar'),
            request_key='supplement1')
        r=self.command('request_admin_supplement',args);self.assertTrue(r['applied'],r)
        self.assertEqual(r['waiting']['status'],'needs_more');self.assertEqual(r['task']['status'],'open')
        self.assertEqual(self.read(case)['phase'],'needs_more')
        second=dict(args,expected_phase_version=r['phase_context']['version'],request_key='supplement2',
            observation_ref=self.evidence(case,'needs_more',supplement_title='Provide signed transcript',counterparty='Registrar'),
            task_id=r['task']['task_id'],expected_task_version=r['task']['version'],
            waiting_id=r['waiting']['waiting_id'],expected_waiting_version=r['waiting']['version'])
        r2=self.command('request_admin_supplement',second);self.assertTrue(r2['applied'],r2)
        self.assertEqual(r2['task']['task_id'],r['task']['task_id'])
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0],1)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM waiting').fetchone()[0],1)

    def test_explicit_decision_and_separate_CAS_close_no_sibling_closure(self):
        case=self.create()
        supplement=self.command('request_admin_supplement',dict(case_id=case['case_id'],expected_case_version=1,
            expected_phase_version=0,request_key='steps',
            observation_ref=self.evidence(case,'needs_more',supplement_title='Provide transcript',counterparty='Registrar')))
        r=self.command('decide_admin_case',dict(case_id=case['case_id'],expected_case_version=1,
            expected_phase_version=supplement['phase_context']['version'],outcome='granted',request_key='decision',
            observation_ref=self.evidence(case,'decided',outcome='granted')))
        self.assertTrue(r['applied']);self.assertEqual(r['case']['outcome'],'granted')
        self.assertEqual(r['case']['lifecycle'],'open');self.assertEqual(r['case']['version'],2)
        args=dict(case_id=case['case_id'],expected_case_version=1,expected_phase_version=r['phase_context']['version'],
            request_key='close',observation_ref=self.evidence(case,'closed'))
        stale=self.command('close_admin_case',args);self.assertEqual(stale['reason'],'version_conflict')
        args['expected_case_version']=2
        close=self.command('close_admin_case',args);self.assertTrue(close['applied']);self.assertEqual(close['case']['version'],3)
        self.assertEqual(self.read(case)['phase'],'closed')
        self.assertEqual(self.store.conn.execute('SELECT status FROM tasks').fetchone()[0],'open')
        self.assertEqual(self.store.conn.execute('SELECT status FROM waiting').fetchone()[0],'needs_more')

    def test_scoped_context_positive_and_step_authority_refusal(self):
        case=self.create(owner='student',scope='school')
        self.assertTrue(self.phase(case,'submitted',owner='student',scope='school')['applied'])
        self.assertEqual(self.read(case,'student','school')['phase'],'submitted')
        r=self.command('request_admin_supplement',dict(case_id=case['case_id'],expected_case_version=1,
            expected_phase_version=1,request_key='steps',
            observation_ref=self.evidence(case,'needs_more',supplement_title='Provide transcript',counterparty='Registrar')),
            'student','school')
        self.assertEqual(r['reason'],'authority_unavailable')
        self.assertEqual(self.read(case,'student','school')['phase'],'submitted')
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0],0)
        for owner,scope in (('other','school'),('student','other')):
            with self.assertRaises(c.CommandAbort):self.read(case,owner,scope)

    def test_later_stale_waiting_refusal_rolls_back_task_context_and_links(self):
        case=self.create();r=self.command('request_admin_supplement',dict(case_id=case['case_id'],
            expected_case_version=1,expected_phase_version=0,request_key='first',
            observation_ref=self.evidence(case,'needs_more',supplement_title='First',counterparty='Registrar')))
        self.store.command('update_waiting',{'waiting_id':r['waiting']['waiting_id'],'status':'received','expected_version':r['waiting']['version']})
        before=self.read(case); count=self.store.conn.execute('SELECT count(*) FROM task_events').fetchone()[0]
        r2=self.command('request_admin_supplement',dict(case_id=case['case_id'],expected_case_version=1,
            expected_phase_version=1,request_key='second',waiting_id=r['waiting']['waiting_id'],expected_waiting_version=1,
            observation_ref=self.evidence(case,'needs_more',supplement_title='Second',counterparty='Registrar')))
        self.assertEqual(r2['reason'],'version_conflict')
        self.assertEqual(self.read(case),before)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0],1)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM task_events').fetchone()[0],count)

    def test_later_context_refusal_rolls_back_successful_S1_decision_and_receipt(self):
        case=self.create();self.phase(case,'submitted')
        before=self.read(case)
        r=self.command('decide_admin_case',dict(case_id=case['case_id'],expected_case_version=1,
            expected_phase_version=0,outcome='rejected',request_key='decision-rollback',
            observation_ref=self.evidence(case,'decided',outcome='rejected')))
        self.assertEqual(r['reason'],'version_conflict')
        self.assertEqual(self.read(case),before)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM case_events').fetchone()[0],1)

    def test_later_real_waiting_refusal_rolls_back_created_task_and_phase_links(self):
        from assisthub_core import waiting
        case=self.create()
        first=self.command('request_admin_supplement',dict(case_id=case['case_id'],expected_case_version=1,
            expected_phase_version=0,request_key='first',observation_ref=self.evidence(case,'needs_more',
                              supplement_title='First',counterparty='Registrar')))
        before=self.read(case)
        actual=waiting.update_waiting
        def late_refusal(conn,args,now):
            # TEST-ONLY dependent-call fault injection into the actual Core
            # waiting evaluator after U has already created a task and links.
            return actual(conn,dict(args,expected_version=args['expected_version']+1),now)
        with patch.object(waiting,'update_waiting',late_refusal):
            r=self.command('request_admin_supplement',dict(case_id=case['case_id'],expected_case_version=1,
                expected_phase_version=1,waiting_id=first['waiting']['waiting_id'],
                expected_waiting_version=first['waiting']['version'],request_key='later',
                observation_ref=self.evidence(case,'needs_more',supplement_title='Later',counterparty='Registrar')))
        self.assertEqual(r['reason'],'version_conflict');self.assertEqual(self.read(case),before)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0],1)

    def test_same_contact_different_case_cannot_use_sibling_waiting(self):
        a=self.create('a');b=self.create('b')
        r=self.command('request_admin_supplement',dict(case_id=a['case_id'],expected_case_version=1,
            expected_phase_version=0,request_key='a:step',observation_ref=self.evidence(a,'needs_more',
                                    supplement_title='Transcript',counterparty='Registrar')))
        result=self.command('request_admin_supplement',dict(case_id=b['case_id'],expected_case_version=1,
            expected_phase_version=0,request_key='b:step',waiting_id=r['waiting']['waiting_id'],expected_waiting_version=2,
            observation_ref=self.evidence(b,'needs_more',supplement_title='Transcript',counterparty='Registrar')))
        self.assertEqual(result['reason'],'case_step_not_linked');self.assertIsNone(self.read(b)['phase'])

    def test_context_receipt_conflict_and_unchanged_wrong_evidence_fail_closed(self):
        case=self.create();r=self.phase(case,'submitted')
        args=dict(case_id=case['case_id'],phase='submitted',expected_case_version=1,expected_phase_version=1,
            observation_ref=self.evidence(case,'submitted'),request_key='same-phase-new-source')
        before=self.business_rows()
        # TEST-ONLY Context boundary receipts. Normal Core now repairs metadata,
        # so an unchanged row with old evidence must be injected explicitly.
        for reason,expected in (('version_conflict','version_conflict'),
                                ('idempotency_conflict','idempotency_conflict'),
                                ('unchanged','phase_receipt_mismatch')):
            with self.subTest(reason=reason), patch.object(context,'upsert_context',return_value={
                    'applied':False,'reason':reason,'context':r['phase_context']}) as upsert:
                r2=self.command('set_admin_phase',args)
                upsert.assert_called_once()
                self.assertFalse(r2['applied']);self.assertEqual(r2['reason'],expected)
                self.assertEqual(self.business_rows(),before)
        self.assertEqual(self.read(case)['phase_context'],r['phase_context'])

    def test_same_phase_metadata_repair_repeat_and_conflict(self):
        case=self.create();first=self.phase(case,'submitted')['phase_context']
        ref=self.evidence(case,'submitted')
        source_ref=ref['idempotency_key']+'@'+str(ref['version'])+'#'+ref['content_hash']
        args=dict(case_id=case['case_id'],phase='submitted',expected_case_version=1,
            expected_phase_version=first['version'],observation_ref=ref,request_key='metadata-repair')
        repaired=self.command('set_admin_phase',args)
        self.assertTrue(repaired['applied'],repaired)
        current=repaired['phase_context']
        self.assertEqual(current['context_id'],first['context_id'])
        self.assertEqual(current['version'],first['version']+1)
        self.assertEqual(current['summary'],first['summary'])
        self.assertEqual(current['source_ref'],source_ref)
        self.assertNotEqual(current['source_ref'],first['source_ref'])
        self.assertEqual(self.read(case)['phase_context'],current)
        self.assertEqual(repaired['relations'][0]['source_ref'],source_ref)
        self.assertEqual([tuple(row) for row in self.store.conn.execute(
            'SELECT command,version FROM context_events ORDER BY id')],[('create',1),('update',2)])
        before=self.business_rows()
        for retry,reason in ((args,'already_recorded'),
                (dict(args,observation_ref=self.evidence(case,'submitted')),'idempotency_conflict'),
                (dict(args,request_key='stale-metadata'),'version_conflict')):
            result=self.command('set_admin_phase',retry)
            self.assertFalse(result['applied']);self.assertEqual(result['reason'],reason)
            self.assertEqual(self.business_rows(),before)
        # A fresh command with current CAS and identical evidence is unchanged
        # in Context. The composite may acknowledge it without duplicating rows.
        same=self.command('set_admin_phase',dict(args,expected_phase_version=current['version'],
                                               request_key='same-current-evidence'))
        self.assertTrue(same['applied'],same)
        self.assertEqual(same['phase_context'],current)
        self.assertEqual(self.business_rows(),before)

    def test_wrong_returned_context_evidence_rolls_back_real_metadata_write(self):
        case=self.create();self.phase(case,'submitted')
        args=dict(case_id=case['case_id'],phase='submitted',expected_case_version=1,
            expected_phase_version=1,observation_ref=self.evidence(case,'submitted'),request_key='wrong-return')
        before=self.business_rows();actual=context.upsert_context
        for field,value in (('source_ref','wrong-evidence'),('source','wrong-source'),
                            ('version',99),('context_id','wrong-context')):
            def wrong_return(conn,args,now,**binding):
                receipt=actual(conn,args,now,**binding)
                self.assertTrue(receipt['applied'])
                return dict(receipt,context=dict(receipt['context'],**{field:value}))
            with self.subTest(field=field), patch.object(context,'upsert_context',wrong_return):
                result=self.command('set_admin_phase',args)
                self.assertFalse(result['applied']);self.assertEqual(result['reason'],'phase_receipt_mismatch')
                self.assertEqual(self.business_rows(),before)

    def test_correct_returned_evidence_cannot_hide_wrong_current_evidence(self):
        case=self.create();self.phase(case,'submitted')
        args=dict(case_id=case['case_id'],phase='submitted',expected_case_version=1,
            expected_phase_version=1,observation_ref=self.evidence(case,'submitted'),request_key='wrong-current')
        before=self.business_rows();actual=context.upsert_context
        for applied in (True,False):
            def wrong_current(conn,args,now,**binding):
                if not applied:
                    # TEST-ONLY invented unchanged receipt with requested
                    # evidence while the current row retains its old evidence.
                    item=context._by_subject(conn,args['subject_key'],binding['owner_ref'],binding['scope'])
                    return {'applied':False,'reason':'unchanged',
                            'context':dict(item,source_ref=args['source_ref'])}
                receipt=actual(conn,args,now,**binding)
                self.assertTrue(receipt['applied'])
                # TEST-ONLY corruption inside the same transaction after the
                # real write. The receipt still has the requested evidence.
                conn.execute('UPDATE context_items SET source_ref=? WHERE context_id=?',
                             ('wrong-current-evidence',receipt['context']['context_id']))
                return receipt
            with self.subTest(applied=applied), patch.object(context,'upsert_context',wrong_current):
                result=self.command('set_admin_phase',args)
                self.assertFalse(result['applied']);self.assertEqual(result['reason'],'phase_receipt_mismatch')
                self.assertEqual(self.business_rows(),before)

    def test_source_case_phase_and_stale_revision_do_not_grant_permission(self):
        case=self.create();other=self.create('other')
        for ref in (self.evidence(other,'submitted'),self.evidence(case,'acknowledged')):
            r=self.command('set_admin_phase',dict(case_id=case['case_id'],phase='submitted',expected_case_version=1,
                expected_phase_version=0,request_key='forged'+str(self.counter),observation_ref=ref))
            self.assertEqual(r['reason'],'admin_evidence_mismatch')
        ref=self.evidence(case,'submitted')
        env=c.make_envelope('manual','admin-'+str(self.counter),'admin_observation',
            {'admin_observation':dict(case_id=case['case_id'],phase='acknowledged')},NOW.isoformat())
        self.store.ingest(env)
        r=self.command('set_admin_phase',dict(case_id=case['case_id'],phase='submitted',expected_case_version=1,
            expected_phase_version=0,request_key='stale',observation_ref=ref))
        self.assertEqual(r['reason'],'source_version_conflict')
        self.assertIsNone(self.read(case)['phase'])

    def test_decided_closed_not_generic_phase_and_strict_CAS(self):
        case=self.create()
        for phase in ('needs_more','decided','closed'):
            with self.assertRaises(ValueError):self.phase(case,phase)
        for version in (True,'1',None,0):
            with self.assertRaises(ValueError):
                self.command('set_admin_phase',dict(case_id=case['case_id'],phase='submitted',expected_case_version=version,
                    expected_phase_version=0,request_key='invalid',observation_ref=self.evidence(case,'submitted')))
        with self.assertRaises(ValueError):
            self.command('create_admin_case',dict(kind='visa',subject='Visa',request_key='bad',owner_ref='forged'))

    def test_read_only_and_withdrawn_phase_is_unknown(self):
        case=self.create();r=self.phase(case,'processing')
        conn=open_reader(self.store.db_path)
        try:self.assertEqual(admin.read_admin_case(conn,case['case_id'],owner_ref='legacy',scope='shared')['phase'],'processing')
        finally:conn.close()
        self.store.command('withdraw_context',dict(subject_key=r['phase_context']['subject_key'],expected_version=1,request_key='withdraw'))
        self.assertIsNone(self.read(case)['phase'])
        self.assertIn('admin_phase_unavailable',self.read(case)['gaps'])

    def test_actual_consumer_routes_only_finite_host_calls_and_host_supplies_key(self):
        self.assertEqual(admin.AdminCaseConsumer().call('create_admin_case',{'kind':'visa','subject':'Visa'})['reason'],
                         'student_admin_unconfigured')
        outer=self
        class HostPort:
            # TEST-ONLY transport assembly, actual S1/Store evaluator underneath.
            def command(self,operation,args):
                return outer.command(operation,dict(args,request_key='host-generated'))
            def read_admin_case(self,case_id):
                return admin.read_admin_case(outer.store.conn,case_id,owner_ref='legacy',scope='shared')
        consumer=admin.AdminCaseConsumer(HostPort())
        case=consumer.call('create_admin_case',{'kind':'visa','subject':'Visa'})['case']
        self.assertEqual(consumer.read(case['case_id'])['case'],case)
        for field in ('request_key','owner_ref','scope'):
            with self.assertRaises(ValueError):consumer.call('create_admin_case',{'kind':'visa','subject':'Visa',field:'forged'})
        with self.assertRaises(ValueError):consumer.call('run_commands_atomically',{})

    def test_late_relation_fault_rolls_back_context_task_waiting(self):
        case=self.create();before=self.read(case)
        actual=cases.link_case_object
        def failed_link(conn,args,now,**binding):
            if args['object_kind']=='waiting':raise c.CommandAbort(c.CommandRefusal('authority_unavailable'))
            return actual(conn,args,now,**binding)
        with patch.object(cases,'link_case_object',failed_link):
            r=self.command('request_admin_supplement',dict(case_id=case['case_id'],expected_case_version=1,
                expected_phase_version=0,request_key='late-link',observation_ref=self.evidence(case,'needs_more',
                                        supplement_title='Transcript',counterparty='Registrar')))
        self.assertEqual(r['reason'],'authority_unavailable');self.assertEqual(self.read(case),before)
        for table in ('tasks','waiting','context_items','context_events','case_relations','task_events','waiting_events'):
            self.assertEqual(self.store.conn.execute('SELECT count(*) FROM '+table).fetchone()[0],0,table)

    def test_incomplete_evidence_and_duplicate_supplement_never_write_again(self):
        case=self.create()
        env=c.make_envelope('manual','incomplete','admin_observation',{
            'admin_observation':{'case_id':case['case_id'],'phase':'submitted'},
            'coverage_gaps':['attachment_missing']},NOW.isoformat())
        self.store.ingest(env)
        ref={'source':'manual','idempotency_key':env['idempotency_key'],'version':1,'content_hash':env['content_hash']}
        r=self.command('set_admin_phase',dict(case_id=case['case_id'],phase='submitted',expected_case_version=1,
            expected_phase_version=0,request_key='partial',observation_ref=ref))
        self.assertEqual(r['reason'],'admin_evidence_unresolved');self.assertIsNone(self.read(case)['phase'])
        args=dict(case_id=case['case_id'],expected_case_version=1,expected_phase_version=0,request_key='retry',
            observation_ref=self.evidence(case,'needs_more',supplement_title='Transcript',counterparty='Registrar'))
        self.assertTrue(self.command('request_admin_supplement',args)['applied'])
        before=self.read(case)
        retry=self.command('request_admin_supplement',args)
        self.assertFalse(retry['applied']);self.assertEqual(self.read(case),before)
        self.assertEqual(self.store.conn.execute('SELECT count(*) FROM tasks').fetchone()[0],1)

    def test_explicit_corrected_outcome_keeps_real_decided_phase_and_new_evidence_link(self):
        case=self.create()
        first=self.command('decide_admin_case',dict(case_id=case['case_id'],expected_case_version=1,
            expected_phase_version=0,outcome='rejected',request_key='first-decision',
            observation_ref=self.evidence(case,'decided',outcome='rejected')))
        second=self.command('decide_admin_case',dict(case_id=case['case_id'],expected_case_version=2,
            expected_phase_version=first['phase_context']['version'],outcome='granted',request_key='correction',
            observation_ref=self.evidence(case,'decided',outcome='granted')))
        self.assertTrue(second['applied'],second);self.assertEqual(second['case']['outcome'],'granted')
        self.assertEqual(second['case']['lifecycle'],'open');self.assertEqual(second['case']['version'],3)
        self.assertEqual(second['phase_context'],first['phase_context'])
        self.assertNotEqual(second['relations'][0]['source_ref'],first['relations'][0]['source_ref'])
