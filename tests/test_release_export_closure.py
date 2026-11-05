import hashlib
import importlib.util
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
def load(name, path):
    spec=importlib.util.spec_from_file_location(name,path)
    mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod
builder=load('release_export',ROOT/'tools/public_release/export_candidate.py')
rules=load('release_rules',ROOT/'tools/public_release/frontend_rules.py')
backend=load('release_backend',ROOT/'backend/deploy/org_sync/export.py')
privacy=backend.Privacy(json.loads((ROOT/'backend/deploy/org_sync/private-policy.json').read_text()))

class ExportClosureTests(unittest.TestCase):
    def test_runtime_and_portable_tests_selected_but_evidence_omitted(self):
        for name in ['web/shell/prototype.js','web/assets/mimi/body.png','server/app.py','contracts/common/feature-lifecycle.json','prompts/genui/capability.md','tests/integration/i0/runtime.test.mjs','tests/features/mcp_lifecycle/join_fixture.py','tests/features/meeting_authority/check_join.py']:
            self.assertTrue(rules.include(name),name)
        for name in ['tests/features/notifications/attempt3/green/desktop-dom.html','tests/features/routines_guard/repair3/native/hermes_cli/auth.py','tests/features/mimi_memory/ci-40315115754/ui-immutable-inputs.json']:
            self.assertFalse(rules.include(name),name)
        for name in builder.PORTABLE_VPS: self.assertTrue(builder.included_backend(name,backend,privacy.policy),name)
        self.assertFalse(builder.included_backend('vps/opt-assisthub/intelligence-production/first-production-result.json',backend,privacy.policy))

    def test_public_attribution_remains_byte_identical_and_secret_scan_active(self):
        name=next(iter(builder.REVIEWED_ATTRIBUTION));p=ROOT/name;data=p.read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(),builder.REVIEWED_ATTRIBUTION[name])
        actual=builder.inspect_text(p,name,privacy,backend,rules,[],[],{})
        self.assertEqual(data,actual)
        with self.assertRaises(builder.Blocked): builder.raw_credentials("api_key='sk-"+'Z'*32+"'",name,privacy,backend)

    def test_attendance_openapi_keeps_contract_but_not_personal_class_mapping(self):
        import ast
        name='backend/attendance/api/attendance_api.py'; p=ROOT/name
        result=builder.inspect_text(p,name,privacy,backend,rules,[],[],{}).decode()
        ast.parse(result)
        self.assertNotIn('student_class_map:', result)
        self.assertIn('group_unknown', result)
        self.assertIn('code_verified', result)
        self.assertIn("'/v1/attendance'", result)

    def test_release_body_baseline_checks_original_and_retains_it(self):
        html='<body>original<script type="module"'
        public='<body>sanitized<script type="module"'
        old=hashlib.sha256(b'original').hexdigest()
        manifest=json.dumps({'original_body_sha256':old}).encode()
        test=b'assert.equal(x, manifest.original_body_sha256);'
        result, rewritten=builder.release_body_baseline(html,public,manifest,test)
        parsed=json.loads(result)
        self.assertEqual(parsed['original_body_sha256'],old)
        self.assertEqual(parsed['public_body_sha256'],hashlib.sha256(b'sanitized').hexdigest())
        self.assertIn(b'manifest.public_body_sha256',rewritten)
        with self.assertRaises(builder.Blocked): builder.release_body_baseline(html+'changed',public,json.dumps({'original_body_sha256':'0'*64}).encode(),test)

    def test_reviewed_fixture_cannot_authorize_new_secret(self):
        name='deploy/mimi_cli/tests/test_private_native_headers.py'; text=(ROOT/'backend'/name).read_text()
        builder.raw_credentials(text,name,privacy,backend)
        with self.assertRaises(builder.Blocked): builder.raw_credentials(text+"\napi_key='sk-"+'Z'*32+"'\n",name,privacy,backend)

if __name__=='__main__': unittest.main()
