"""Tests for S02 Hermes link-intake Skill wrapper and LINK12 alignment."""
from __future__ import annotations

import importlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from adapters.capability_contracts import MaterialRef
from adapters.link_intake.contracts import Candidate, LinkResolution
from adapters.link_intake.fetch import FetchError, SecureFetcher
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding, Retention
from adapters.link_intake.service import LinkIntakeService, ProviderRegistry
from deploy.mimi_cli.mimi_skill_features import (
    discover_skills_tier1,
    parse_skill_frontmatter,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
SKILL_DIR = REPO_ROOT / 'deploy' / 'hermes' / 'skills' / 'link-intake'
INTAKE_PATH = SKILL_DIR / 'intake.py'
SKILL_MD_PATH = SKILL_DIR / 'SKILL.md'


def _load_intake_module():
    spec = importlib.util.spec_from_file_location('link_intake_skill_mod', INTAKE_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class _FakeAuthority:
    def authorize(self, selector, *, owner, task, resource, action):
        return True


class _FakeCore:
    def __init__(self, *, fail_adopt=False, stage_root=None):
        self.fail_adopt = fail_adopt
        self.stage_root = stage_root
        self.calls = []

    def service(self, domain, op, payload):
        self.calls.append((domain, op, payload))
        if self.fail_adopt:
            from assisthub_core.core_protocol import CoreUnavailable
            raise CoreUnavailable('core_timeout')
        import hashlib
        raw = (self.stage_root / payload['staged_name']).read_bytes() if self.stage_root else b''
        digest = hashlib.sha256(raw).hexdigest()
        return {
            'sha256': digest,
            'media_type': payload['declared_mime'],
            'bytes': len(raw),
            'blob_ref': digest,
        }


class _FakeRecords:
    def find(self, material, binding):
        return None

    def resolve(self, opaque_ref, binding):
        return None


class _FakeProvider:
    def __init__(self, locators, clock, *, access='public', fail_fetch=False, cancel_fetch=False):
        self.locators = locators
        self.clock = clock
        self.access = access
        self.fail_fetch = fail_fetch
        self.cancel_fetch = cancel_fetch

    def can_handle(self, url):
        return 'example.org' in url

    def resolve(self, url, host_ctx):
        now = self.clock()
        exp = (now + timedelta(minutes=30)).isoformat()
        tok = self.locators.issue('https://example.org/raw.html', exp)
        return LinkResolution(
            source='bilibili',
            source_id='BV1xx411c7mD',
            canonical_url='https://example.org/video/BV1xx411c7mD',
            kind='video',
            title='Sample',
            author='Author',
            published_at=None,
            access=self.access,
            resolved_at=now.isoformat(),
            expires_at=exp,
            candidates=(
                Candidate(
                    candidate_id='page_html',
                    kind='web',
                    mime='text/html',
                    original_name='page.html',
                    locator=tok,
                    expires_at=exp,
                ),
            ),
        )

    def validate_original(self, resolution, candidate, stage):
        return None


class _WireResponse:
    def __init__(self, raw: bytes, status=200, headers=None):
        import io
        self.status = status
        self.headers = headers or {'content-length': str(len(raw)), 'content-type': 'text/html'}
        self.raw = io.BytesIO(raw)
        self.closed = False

    def read(self, size):
        return self.raw.read(size)

    def close(self):
        self.closed = True


class _WireTransport:
    def __init__(self, raw: bytes, *, cancel=False):
        self.raw = raw
        self.cancel = cancel

    def open(self, *args, **kwargs):
        if self.cancel:
            raise FetchError('request_cancelled')
        return _WireResponse(self.raw)


def _make_fetcher(root: Path, clock, *, cancel=False):
    return SecureFetcher(
        root,
        resolver=lambda *a: ('93.184.216.34',),
        transport=_WireTransport(b'<html><body>page</body></html>', cancel=cancel),
        clock=clock,
    )


class LinkIntakeSkillTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.intake = _load_intake_module()

    def test_skill_frontmatter_and_tier1_discovery(self):
        meta = parse_skill_frontmatter(SKILL_MD_PATH.read_text(encoding='utf-8'))
        self.assertEqual(meta['name'], 'link-intake')
        self.assertIn('no_default_external_send', meta['safety_flags'])
        self.assertIn('explicit_external_action_required', meta['safety_flags'])
        self.assertEqual(set(meta['triggers']), set(self.intake.SUPPORTED_PLATFORMS))

        discovered = discover_skills_tier1([SKILL_DIR.parent])
        names = [entry['name'] for entry in discovered]
        self.assertIn('link-intake', names)

    def test_12_platform_matrix_aligns_with_providers(self):
        import ast
        expected = (
            'bilibili', 'douyin', 'youtube', 'x', 'reddit', 'xiaohongshu',
            'instagram', 'tiktok', 'wechat', 'chatgpt', 'claude', 'gemini',
        )
        self.assertEqual(self.intake.SUPPORTED_PLATFORMS, expected)
        self.assertEqual(set(self.intake.PLATFORM_PROVIDERS), set(expected))
        for platform, dotted_paths in self.intake.PLATFORM_PROVIDERS.items():
            self.assertTrue(dotted_paths, f'missing provider for {platform}')
            for dotted in dotted_paths:
                mod_name, cls_name = dotted.rsplit('.', 1)
                mod_path = REPO_ROOT / (mod_name.replace('.', '/') + '.py')
                self.assertTrue(mod_path.is_file(), f'missing provider module {mod_path}')
                tree = ast.parse(mod_path.read_text(encoding='utf-8'))
                defined_classes = {
                    node.name for node in tree.body if isinstance(node, ast.ClassDef)
                }
                self.assertIn(cls_name, defined_classes, f'missing {cls_name} in {mod_path}')

        link_host_src = (REPO_ROOT / 'adapters' / 'share_intake' / 'link_host.py').read_text(encoding='utf-8')
        for platform, dotted_paths in self.intake.PLATFORM_PROVIDERS.items():
            for dotted in dotted_paths:
                cls_name = dotted.rsplit('.', 1)[1]
                self.assertIn(cls_name, link_host_src, f'{cls_name} not wired in link_host.py')

    def test_no_hardcoded_lark_channels_or_private_repos(self):
        forbidden = ('assisthub-private', 'oc_', 'Mimi-Superagent', 'git@github.com:')
        for path in (SKILL_MD_PATH, SKILL_DIR / 'README.md', INTAKE_PATH, SKILL_DIR / '__init__.py'):
            content = path.read_text(encoding='utf-8')
            for needle in forbidden:
                self.assertNotIn(needle, content, f'forbidden string {needle!r} in {path.name}')

    def test_mcp_wrapper_preserves_original_vs_derived_honesty(self):
        class _FakeMCPClient:
            def __init__(self, out):
                self.out = out
                self.calls = []

            def call(self, op, args):
                self.calls.append((op, args))
                return self.out

        # Case 1: HTML original returned, transcript requested but unavailable -> derived_success MUST be False
        html_only_payload = {
            'status': 'partial',
            'source': 'youtube',
            'reason': 'transcript_not_wired',
            'message': '已取得1个内容文件。所请求的转换未全部完成，请查看转换回执。',
            'cards_delivered': False,
            'files': [{
                'snapshot_id': 'snap-1',
                'filename': 'watch.html',
                'mime': 'text/html',
                'size_bytes': 1234,
                'download_url': 'https://local.test/dl/snap-1',
                'download_expires_at': '2026-11-25T09:00:00+00:00',
                'material_ref': {'version': 1, 'material_id': 'm1'},
            }],
            'phases': [
                {'phase': 'resolve', 'status': 'ok'},
                {'phase': 'fetch', 'status': 'ok'},
                {'phase': 'adopt', 'status': 'ok'},
                {'phase': 'derive', 'status': 'unavailable', 'reason': 'transcript_not_wired'},
            ],
            'completeness': {
                'missing_reasons': ['transcript_not_wired'],
                'omitted_candidates': [],
            },
        }
        client = _FakeMCPClient(html_only_payload)
        res = self.intake.intake_via_mcp(
            'https://www.youtube.com/watch?v=dQw4w9WgXcQ',
            requested_outputs=('transcript',),
            client=client,
            channel='link',
        )
        self.assertEqual(client.calls[0][0], 'link_create')
        self.assertEqual(client.calls[0][1]['channel'], 'link')
        self.assertFalse(res['derived_success'])
        self.assertEqual(len(res['originals']), 1)
        self.assertEqual(res['derived_files'], [])
        self.assertIn('transcript_not_wired', res['coverage_gaps'])
        self.assertEqual(res['signed_downloads'][0]['snapshot_id'], 'snap-1')
        self.assertEqual(res['persistent_refs'][0]['snapshot_id'], 'snap-1')

        # Case 2: Real derived document artifact with ok status -> derived_success is True
        derived_payload = {
            'status': 'ok',
            'source': 'wechat',
            'cards_delivered': True,
            'files': [
                {
                    'snapshot_id': 'snap-orig',
                    'filename': 'article.html',
                    'mime': 'text/html',
                    'download_url': 'https://local.test/dl/orig',
                    'material_ref': {'version': 1, 'material_id': 'm-orig'},
                },
                {
                    'snapshot_id': 'snap-doc',
                    'filename': 'article.md',
                    'mime': 'text/markdown',
                    'representation': 'derived_document',
                    'derived': True,
                    'download_url': 'https://local.test/dl/doc',
                },
            ],
            'phases': [
                {'phase': 'resolve', 'status': 'ok'},
                {'phase': 'adopt', 'status': 'ok'},
                {'phase': 'derive', 'status': 'ok'},
            ],
        }
        res_ok = self.intake.run_link_intake(
            'https://mp.weixin.qq.com/s/abc',
            requested_outputs=('document',),
            mcp_caller=lambda name, args: derived_payload,
        )
        self.assertTrue(res_ok['derived_success'])
        self.assertTrue(res_ok['cards_delivered'])
        self.assertEqual(len(res_ok['originals']), 1)
        self.assertEqual(len(res_ok['derived_files']), 1)

    def test_service_wrapper_handles_originals_unknown_cancellation_and_auth(self):
        with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
            root = Path(tmp)
            stage_root = root / 'stage'
            stage_root.mkdir(mode=0o700)
            retention_root = root / 'ret'
            retention_root.mkdir(mode=0o700)
            now = lambda: datetime(2026, 11, 25, 8, 0, tzinfo=timezone.utc)
            binding = HostBinding('owner', 'task', 'sel')
            locators = EphemeralLocators(binding, clock=now)
            retention = Retention(retention_root, _FakeAuthority(), existing_records=_FakeRecords())

            # 1) Normal original adoption, deriver unconfigured -> partial, derived_success=False
            provider = _FakeProvider(locators, now)
            fetcher = _make_fetcher(stage_root, now)
            core = _FakeCore(stage_root=stage_root)
            svc = LinkIntakeService(
                ProviderRegistry({'bilibili': provider}),
                fetcher, core, retention, binding, locators, clock=now,
            )
            res = self.intake.intake_via_service(
                'https://example.org/video/BV1xx411c7mD',
                service=svc,
                requested_outputs=('transcript',),
            )
            self.assertEqual(res['status'], 'partial')
            self.assertFalse(res['derived_success'])
            self.assertEqual(len(res['originals']), 1)
            self.assertEqual(len(res['persistent_refs']), 1)
            self.assertIn('derive_unconfigured', res['coverage_gaps'])

            # 2) Cancellation -> unavailable / request_cancelled
            svc_cancel = LinkIntakeService(
                ProviderRegistry({'bilibili': _FakeProvider(locators, now)}),
                _make_fetcher(stage_root, now, cancel=True),
                _FakeCore(stage_root=stage_root), retention, binding, locators, clock=now,
            )
            res_cancel = self.intake.intake_via_service('https://example.org/video/1', service=svc_cancel)
            self.assertEqual(res_cancel['status'], 'unavailable')
            self.assertEqual(res_cancel['reason'], 'request_cancelled')

            # 3) CoreUnavailable during adopt -> unknown (never coerced to ok)
            svc_unknown = LinkIntakeService(
                ProviderRegistry({'bilibili': _FakeProvider(locators, now)}),
                _make_fetcher(stage_root, now),
                _FakeCore(fail_adopt=True, stage_root=stage_root),
                retention, binding, locators, clock=now,
            )
            res_unknown = self.intake.intake_via_service('https://example.org/video/1', service=svc_unknown)
            self.assertEqual(res_unknown['status'], 'unknown')

    def test_external_action_guard_blocks_unconfirmed_sends(self):
        for action in ('auto_send_lark', 'auto_send_private_github', 'external_upload'):
            blocked = self.intake.guard_external_action(action, user_confirmed=False)
            self.assertIsNotNone(blocked)
            self.assertEqual(blocked['action'], 'block')

            called = []
            res = self.intake.intake_via_mcp(
                'https://www.bilibili.com/video/BV1xx411c7mD',
                mcp_caller=lambda *a: called.append(a) or {},
                external_action=action,
                user_confirmed=False,
            )
            self.assertEqual(res['status'], 'blocked')
            self.assertEqual(called, [])

        self.assertIsNone(self.intake.guard_external_action('auto_send_lark', user_confirmed=True))

    def test_cli_list_platforms_and_external_guard(self):
        env = dict(os.environ, PYTHONPATH=f'{REPO_ROOT / "core"}:{REPO_ROOT}')
        proc = subprocess.run(
            [sys.executable, str(INTAKE_PATH), '--list-platforms'],
            capture_output=True, text=True, env=env, check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(len(data['platforms']), 12)

        proc_blocked = subprocess.run(
            [sys.executable, str(INTAKE_PATH), 'https://www.bilibili.com/video/BV1xx411c7mD',
             '--external-action', 'auto_send_lark'],
            capture_output=True, text=True, env=env, check=False,
        )
        self.assertEqual(proc_blocked.returncode, 1)
        self.assertEqual(json.loads(proc_blocked.stdout)['status'], 'blocked')


if __name__ == '__main__':
    unittest.main()
