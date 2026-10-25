import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT.parent / 'I0')]
from server.app import App, Request
from server.shared.transport import ApiError
from server.features.org_formal.feature import register
from server.features.org_formal.registry import RegistryReader

class AdapterTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'seats.yaml'
        self.rows = [dict(id='alpha',name='同名',layer='middle',parent=None,status='active',entry={'kind':'hermes'}),
                     dict(id='beta',name='同名',layer='core',parent='alpha',called_via=['alpha'],status='paused')]
        self.write()
        self.auth = dict(authenticated=True, principal='host-user', allowed_seats=['alpha', 'beta'], allowed_sessions=[], profile={})
        self.config = dict(registry_path=self.path,source_kind='registry',source_id='isolated-host')
        self.app = App(services={'org_formal':self.config})
        self.app.set_auth_provider(lambda request:self.auth)
        register(self.app)

    def write(self):
        self.path.write_text(json.dumps({'seats':self.rows}))

    def read(self):
        return self.app.handle(Request('GET','/api/features/org_formal/registry',{},{}))[1]

    def expect_code(self, code):
        with self.assertRaises(ApiError) as caught:self.read()
        self.assertEqual(caught.exception.code,code)

    def test_actual_mount_read_and_refresh_add_rename_archive(self):
        first=self.read()
        self.rows[0]['name']='新名称'
        self.rows[1]['status']='archived'
        self.rows.append(dict(id='gamma',name='同名',layer='support',parent='alpha',status='active'))
        self.auth['allowed_seats'].append('gamma')
        self.write()
        second=self.read()
        self.assertNotEqual(first['version'],second['version'])
        self.assertEqual([(s['seat_id'],s['name'],s['status']) for s in second['seats']], [('alpha','新名称','active'),('beta','同名','archived'),('gamma','同名','active')])
        self.assertEqual(second['seats'][0]['runtime_availability'],'unknown')
        self.assertIsNone(second['instances'])
        self.assertNotIn('model',second['seats'][0])

    def test_host_identity_and_seat_scope_not_query_authorized(self):
        self.auth['allowed_seats']=['beta']
        result=self.read()
        self.assertEqual([s['seat_id'] for s in result['seats']],['beta'])
        self.assertIsNone(result['seats'][0]['parent'])
        self.assertEqual(result['seats'][0]['called_via'],[])
        self.auth['allowed_seats']=[]
        self.expect_code('SEAT_ACCESS_DENIED')
        self.auth['authenticated']=False
        self.expect_code('AUTH_REQUIRED')

    def test_real_mode_never_uses_example_or_fixture(self):
        self.config['registry_path']=self.path.with_name('seats.example.yaml')
        self.expect_code('EXAMPLE_NOT_REGISTRY')
        self.config.update(registry_path=self.path,source_kind='fixture')
        self.expect_code('FIXTURE_FORBIDDEN')
        self.app.fixture=True
        self.assertEqual(self.read()['source']['kind'],'fixture')

    def test_host_reader_policy_and_no_browser_path_override(self):
        self.auth['allowed_seats']=[]
        self.config['registry_readers']=['host-user']
        self.assertEqual(len(self.read()['seats']),2)
        request=Request('GET','/api/features/org_formal/registry',{'path':['/nope'],'principal':['intruder']},{'X-Principal':'intruder'})
        self.assertEqual(self.app.handle(request)[1]['source']['id'],'isolated-host')

    def test_unreadable_invalid_duplicate_cycle_missing_status(self):
        self.path.unlink()
        self.expect_code('REGISTRY_UNREADABLE')
        self.path.write_text('seats: [')
        self.expect_code('REGISTRY_INVALID')
        self.rows[1]['id']='alpha';self.write();self.expect_code('REGISTRY_INVALID')
        self.rows[1]['id']='beta';self.rows[0]['parent']='beta';self.write();self.expect_code('REGISTRY_INVALID')
        self.rows[0]['parent']=None;del self.rows[0]['status'];self.write();self.expect_code('REGISTRY_INVALID')

    def test_instances_stay_separate_and_are_attributed_to_spawner(self):
        self.config['instances']=lambda identity:[dict(run_id='r1',spawned_by='alpha',seat='temporary-agent',status='running'),dict(run_id='r2',spawned_by='beta',seat='temp',status='completed')]
        result=self.read()
        self.assertEqual([i['run_id'] for i in result['instances']],['r1'])
        self.assertEqual([s['seat_id'] for s in result['seats']],['alpha','beta'])
        self.assertEqual(result['instances'][0]['spawned_by'],'alpha')

    def test_invalid_native_values_and_hidden_diagnostics(self):
        self.auth['allowed_seats']=['alpha']
        self.rows[1]['id']=['not-a-stable-id']
        self.write()
        with self.assertRaises(ApiError) as caught:self.read()
        self.assertEqual(caught.exception.code,'REGISTRY_INVALID')
        self.assertIsNone(caught.exception.details)
        self.path.write_text('seats:\n  - id: alpha\n    name: A\n    layer: core\n    parent: null\n    status: active\n    budget: 2026-10-26\n')
        self.expect_code('REGISTRY_INVALID')
        self.config['instances']=lambda identity:[dict(run_id='r',spawned_by='alpha',seat='temp')]
        self.rows=self.rows[:1];self.write()
        self.expect_code('INSTANCES_INVALID')

    def test_no_write_route(self):
        with self.assertRaises(ApiError) as caught:
            self.app.handle(Request('POST','/api/features/org_formal/registry',{}, {}, {'seats':[]}))
        self.assertEqual(caught.exception.status,405)

if __name__=='__main__':unittest.main()
