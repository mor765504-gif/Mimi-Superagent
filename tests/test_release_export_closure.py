import hashlib
import importlib.util
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / 'backend' if (ROOT / 'backend').is_dir() else ROOT
def load(name, path):
    spec=importlib.util.spec_from_file_location(name,path)
    mod=importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod
builder=load('release_export',ROOT/'tools/public_release/export_candidate.py')
rules=load('release_rules',ROOT/'tools/public_release/frontend_rules.py')
backend=load('release_backend',BACKEND/'deploy/org_sync/export.py')
privacy=backend.Privacy(json.loads((BACKEND/'deploy/org_sync/private-policy.json').read_text()))

class ExportClosureTests(unittest.TestCase):
    def test_runtime_and_portable_tests_selected_but_evidence_omitted(self):
        for name in ['web/shell/prototype.js','web/assets/mimi/body.png','server/app.py','contracts/common/feature-lifecycle.json','prompts/genui/capability.md','tests/integration/i0/runtime.test.mjs','tests/features/mcp_lifecycle/join_fixture.py','tests/features/meeting_authority/check_join.py']:
            self.assertTrue(rules.include(name),name)
        for name in ['tests/features/notifications/attempt3/green/desktop-dom.html','tests/features/routines_guard/repair3/native/hermes_cli/auth.py','tests/features/mimi_memory/ci-40315115754/ui-immutable-inputs.json']:
            self.assertFalse(rules.include(name),name)
        for name in builder.PORTABLE_VPS: self.assertTrue(builder.included_backend(name,backend,privacy.policy),name)
        self.assertFalse(builder.included_backend('vps/opt-assisthub/intelligence-production/first-production-result.json',backend,privacy.policy))

    def test_public_attribution_remains_byte_identical_and_secret_scan_active(self):
        name=next(iter(builder.REVIEWED_ATTRIBUTION));p=BACKEND/name.removeprefix('backend/');data=p.read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(),builder.REVIEWED_ATTRIBUTION[name])
        actual=builder.inspect_text(p,name,privacy,backend,rules,[],[],{})
        self.assertEqual(data,actual)
        with self.assertRaises(builder.Blocked): builder.raw_credentials("api_key='sk-"+'Z'*32+"'",name,privacy,backend)

    def test_attendance_openapi_keeps_contract_but_not_personal_class_mapping(self):
        import ast
        name='backend/attendance/api/attendance_api.py'; p=BACKEND/name.removeprefix('backend/')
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

    def test_reviewed_workspace_body_and_public_transformation(self):
        frontend=ROOT/'frontend'
        html=(frontend/'index.html').read_text()
        manifest=(frontend/'web/shell/import-manifest.json').read_bytes()
        test=(frontend/'tests/integration/i0/import.test.mjs').read_bytes()
        original=json.loads(manifest)
        self.assertEqual(original['original_body_sha256'], '14411047748058872f23314ec5aafcc5d6ef42c0c6368eec7fce72ccc5449c92')
        self.assertEqual(original['reviewed_body_sha256'], 'ed5525e1559ad2175945baff4a66e177579f2b1323f10e88fca7d06860d25d9e')
        self.assertTrue(original['reviewed_body_reason'])
        public=builder.inspect_text(frontend/'index.html','frontend/index.html',privacy,backend,rules,[],[],{}).decode()
        result, rewritten=builder.release_body_baseline(html,public,manifest,test)
        parsed=json.loads(result)
        body=public.split('<body>',1)[1].split('<script type="module"',1)[0]
        self.assertEqual(parsed['original_body_sha256'],original['original_body_sha256'])
        self.assertEqual(parsed['reviewed_body_sha256'],original['reviewed_body_sha256'])
        self.assertEqual(parsed['public_body_sha256'],hashlib.sha256(body.encode()).hexdigest())
        self.assertIn('<span class="brand-actions">', body)
        self.assertIn(b'manifest.public_body_sha256);',rewritten)
        self.assertNotIn(b'manifest.reviewed_body_sha256);',rewritten)
        self.assertIn(original['original_body_sha256'].encode(),rewritten)
        with self.assertRaises(builder.Blocked) as blocked:
            builder.release_body_baseline(html.replace('<body>', '<body>unrelated drift', 1),public,manifest,test)
        self.assertEqual(blocked.exception.category,'source_body_baseline_mismatch')
        with self.assertRaises(builder.Blocked) as blocked:
            other_manifest = json.dumps(dict(original, reviewed_body_sha256='0' * 64)).encode()
            builder.release_body_baseline(html, public, other_manifest, test)
        self.assertEqual(blocked.exception.category, 'source_body_baseline_mismatch')
        with self.assertRaises(builder.Blocked) as blocked:
            builder.release_body_baseline(html,public,manifest,test.replace(b'manifest.reviewed_body_sha256);',b'manifest.original_body_sha256);'))
        self.assertEqual(blocked.exception.category,'source_body_test_shape_changed')

    def test_reviewed_fixture_cannot_authorize_new_secret(self):
        name='deploy/mimi_cli/tests/test_private_native_headers.py'; text=(BACKEND/name).read_text()
        builder.raw_credentials(text,name,privacy,backend)
        with self.assertRaises(builder.Blocked): builder.raw_credentials(text+"\napi_key='sk-"+'Z'*32+"'\n",name,privacy,backend)

    def test_integrated_fixture_exceptions_are_path_and_literal_scoped(self):
        names = [
            'deploy/hermes/test_ui26_native_turn.py',
            'deploy/mimi_cli/tests/test_mimi_enterprise_context.py',
            'deploy/mimi_cli/tests/test_mimi_product_runtime.py',
            'deploy/mimi_cli/tests/test_mimi_setup_web.py',
            'deploy/mimi_cli/tests/test_ui26_profile_transport.py',
        ]
        for name in names:
            with self.subTest(name=name):
                text=(BACKEND/name).read_text()
                builder.raw_credentials(text,name,privacy,backend)
                with self.assertRaises(builder.Blocked):
                    builder.raw_credentials(text,'different/path.py',privacy,backend)
                with self.assertRaises(builder.Blocked):
                    builder.raw_credentials(text+"\napi_key='unrecognized-value-784239'\n",name,privacy,backend)
                with self.assertRaises(builder.Blocked):
                    builder.raw_credentials(text+"\napi_key='sk-"+'Z'*32+"'\n",name,privacy,backend)

    def test_finance_retention_fixture_exceptions_are_exact_and_path_scoped(self):
        name='deploy/mimi_cli/tests/test_c1_finance_source_retention.py'
        literals=privacy.policy['reviewed_synthetic_literals'][name]
        self.assertEqual({hashlib.sha256(value.encode()).hexdigest() for value in literals}, {
            '98332eacdb8a1417645de17b9a6f7b2b49d393b0e375f2c6a4af3f60e61a2728',
            'a30b60c3b307522b6edc5d5ff9909711e6b29707a73b890e34208b62eafa2cc2',
        })
        for value in literals:
            with self.subTest(digest=hashlib.sha256(value.encode()).hexdigest()):
                builder.raw_credentials(value,name,privacy,backend)
                with self.assertRaises(builder.Blocked):
                    builder.raw_credentials(value,'deploy/mimi_cli/tests/other.py',privacy,backend)
                with self.assertRaises(builder.Blocked):
                    builder.raw_credentials(value+"\napi_key='unrecognized-value-784239'\n",name,privacy,backend)
                with self.assertRaises(builder.Blocked):
                    builder.raw_credentials(value+"\napi_key='sk-"+'Z'*32+"'\n",name,privacy,backend)

    def test_static_icon_svgs_included_and_unsafe_svg_blocked(self):
        icon_path = ROOT / 'frontend/web/assets/icons/brand/deepseek.svg'
        self.assertTrue(rules.include('web/assets/icons/brand/deepseek.svg'))
        self.assertTrue(rules.include('web/assets/icons/NOTICE.md'))
        self.assertTrue(rules.include('web/shared/activity/NOTICE.md'))
        self.assertTrue(rules.include('web/shared/chat/activity-projector.js'))
        self.assertTrue(rules.include('web/features/target_role/activity-panel.js'))
        self.assertFalse(rules.include('web/assets/other/arbitrary.svg'))
        out = builder.inspect_text(icon_path, 'frontend/web/assets/icons/brand/deepseek.svg', privacy, backend, rules, [], [], {})
        self.assertIn(b'<svg', out)
        with self.assertRaises(builder.Blocked):
            builder.validate_static_icon_svg(b'<svg><script>alert(1)</script></svg>', 'frontend/web/assets/icons/brand/evil.svg')
        with self.assertRaises(builder.Blocked):
            builder.validate_static_icon_svg(b'<svg onload="x()"></svg>', 'frontend/web/assets/icons/brand/evil.svg')
        with self.assertRaises(builder.Blocked):
            builder.validate_static_icon_svg(b'<svg></svg>', 'frontend/web/assets/other/not-icons.svg')

if __name__=='__main__': unittest.main()
