"""Real Core/P6/filesystem boundary; native tool transport is an explicit collaborator."""
import importlib.util
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from assisthub_core.store import Store
from assisthub_core.skills_release.service import SkillReleaseService
from adapters.secretary_school.discovery import FilesystemDiscovery
from adapters.secretary_school.publisher import LocalPublisher
from adapters.secretary_school.tests.test_skill_candidates import document, records, Scenarios
from core.tests.test_skill_release import Confirmations


NOW = datetime(2026, 11, 10, tzinfo=timezone.utc)


@pytest.fixture
def release(tmp_path):
    root = tmp_path.resolve()
    store = Store(root / 'core.db', root / 'blobs')
    published = root / 'published'; published.mkdir()
    home = root / 'home'; home.mkdir()
    other = root / 'other'; other.mkdir()
    discovery = FilesystemDiscovery(published, {'default': home, 'ai-daily': other})
    publisher = LocalPublisher(published, ['default', 'ai-daily'], discovery,
                               school_uid=os.geteuid() + 10000)
    confirmation = Confirmations()
    source = records()
    service = SkillReleaseService(store, source, ['read_calendar'], Scenarios(),
                                  confirmation, publisher, ['default', 'ai-daily'])
    def publish(procedure=None, profiles=None):
        doc = document()
        if procedure: doc['procedure'] = procedure
        draft = service.save(doc)
        action = service.stage('meeting-brief', draft['version'], profiles or ['default'], NOW)
        confirmation.grants['fixture-user'] = action['body_hash']
        service.approve(action['id'], 'fixture-user', NOW)
        receipt = service.execute(action['id'], NOW)
        return action, receipt
    value = SimpleNamespace(store=store, service=service, source=source, publisher=publisher,
        discovery=discovery, confirmation=confirmation, root=root, published=published,
        home=home, publish=publish)
    yield value
    store.close()
    for base, _, _ in os.walk(root): os.chmod(base, 0o755)


def reader_type():
    spec = importlib.util.find_spec('deploy.mimi_cli.mimi_skill_features')
    assert spec is not None, 'Mimi approved-skill consumer is not mounted'
    from deploy.mimi_cli.mimi_skill_features import ManagedSkillReader
    return ManagedSkillReader


class NativeFiles:
    """Native list/view contract backed by actual published files, no model transport."""
    def __init__(self, released, profile='default'):
        self.release, self.profile = released, profile
        self.alternate = None
        self.on_view = None
        self.preprocessed = []
        (self.release.root / 'ordinary-native.md').write_text('ordinary native content')
    @staticmethod
    def _parse_frontmatter(text):
        from agent.skill_utils import parse_frontmatter
        return parse_frontmatter(text)
    @staticmethod
    def is_background_review(): return False
    @staticmethod
    def _check_skill_view_dedup(*args): return None
    @staticmethod
    def _record_skill_view(*args): pass
    def _preprocess_skill(self, content, directory, task_id, *args):
        self.preprocessed.append('ordinary-native')
        return content
    @staticmethod
    def _skill_lookup_path_error(name):
        from tools.skills_tool import _skill_lookup_path_error
        return _skill_lookup_path_error(name)
    def _skill_search_dirs(self): return [], [], self.release.root
    def _locate_skill(self, name, *args):
        if name == 'ordinary-native':
            return None, None, self.release.root / 'ordinary-native.md'
        path = self.alternate or self.release.published / self.profile / 'view/meeting-brief/SKILL.md'
        return (None, path.parent, path) if path.exists() else ('not found', None, None)
    def skills_list(self, category=None, task_id=None):
        view = self.release.published / self.profile / 'view'
        names = [p.name for p in view.iterdir() if p.is_dir()] if view.exists() else []
        return json.dumps({'success': True, 'skills': [dict(name=n, description='fixture', category=None)
            for n in names + ['ordinary-native']], 'categories': [], 'count': len(names) + 1})
    def skill_view(self, name, file_path=None, task_id=None, preprocess=True):
        if name == 'ordinary-native':
            return json.dumps({'success': True, 'name': name, 'content': 'ordinary native content',
                '_source_path': str(self.release.root / 'ordinary-native.md'),
                'skill_dir': None,
                'setup_needed': False, 'readiness_status': 'available'})
        path = self.alternate or self.release.published / self.profile / 'view' / 'meeting-brief' / 'SKILL.md'
        if not path.exists(): return json.dumps({'success': False, 'error': 'not found'})
        result = dict(success=True, name='meeting-brief', content=path.read_text(),
                      _source_path=str(path), setup_needed=False, readiness_status='available')
        if self.on_view is not None:
            callback, self.on_view = self.on_view, None
            callback()
        if preprocess: self.preprocessed.append(name)
        return json.dumps(result)
    def _skill_view_with_bump(self, args, **kwargs):
        return self.skill_view(args['name'], file_path=args.get('file_path'),
                               task_id=kwargs.get('task_id'))


def test_snapshot_distinguishes_unpublished_and_other_profile(release):
    service = release.service
    assert hasattr(service, 'consumer_snapshot'), 'P6 has no current consumer snapshot'
    service.save(document())
    assert service.consumer_snapshot('default')['meeting-brief']['status'] == 'absent'
    action, receipt = release.publish()
    assert receipt['status'] == 'ok'
    snapshot = service.consumer_snapshot('default')['meeting-brief']
    assert snapshot['status'] == 'ok'
    assert snapshot['version'] == 2
    assert snapshot['action_id'] == action['id']
    assert service.consumer_snapshot('ai-daily')['meeting-brief']['status'] == 'absent'


def test_snapshot_rechecks_current_record_and_revoke(release):
    assert hasattr(release.service, 'consumer_snapshot'), 'P6 does not check current source records'
    release.publish()
    release.source.records['record-1']['active'] = False
    assert release.service.consumer_snapshot('default')['meeting-brief']['status'] == 'needs_review'
    release.source.records['record-1']['active'] = True
    assert release.service.consumer_snapshot('default')['meeting-brief']['status'] == 'ok'
    release.service.revoke_source('source-1', NOW)
    assert release.service.consumer_snapshot('default')['meeting-brief']['status'] == 'needs_review'


def test_managed_read_preserves_native_unmanaged_and_profile_isolation(release):
    Reader = reader_type()
    release.publish()
    native = NativeFiles(release)
    reader = Reader(release.service, 'default', native)
    result = json.loads(reader.view('meeting-brief', task_id='same-task'))
    assert result['success'] is True
    assert '读取已提供材料' in result['content']
    assert result['managed_release']['version'] == 1
    assert native.preprocessed == []
    assert json.loads(reader.view('ordinary-native'))['content'] == 'ordinary native content'
    other = Reader(release.service, 'ai-daily', NativeFiles(release, 'ai-daily'))
    assert json.loads(other.view('meeting-brief'))['success'] is False


def test_direct_source_revoke_hides_list_and_body_without_filesystem_mutation(release):
    Reader = reader_type(); release.publish()
    native = NativeFiles(release); reader = Reader(release.service, 'default', native)
    assert json.loads(reader.view('meeting-brief'))['success']
    release.service.revoke_source('source-1', NOW)
    assert (release.published / 'default/view/meeting-brief/SKILL.md').exists()
    assert [x['name'] for x in json.loads(reader.list())['skills']] == ['ordinary-native']
    denied = json.loads(reader.view('meeting-brief', task_id='same-task'))
    assert denied['success'] is False
    assert 'content' not in denied


def test_changed_source_during_load_discards_bytes(release):
    Reader = reader_type(); release.publish()
    native = NativeFiles(release)
    native.on_view = lambda: release.service.revoke_source('source-1', NOW)
    denied = json.loads(Reader(release.service, 'default', native).view('meeting-brief'))
    assert denied['success'] is False
    assert 'content' not in denied


def test_pending_view_and_unknown_receipt_are_not_loadable(release):
    Reader = reader_type()
    service = release.service
    draft = service.save(document())
    action = service.stage('meeting-brief', draft['version'], ['default'], NOW)
    release.confirmation.grants['fixture-user'] = action['body_hash']
    service.approve(action['id'], 'fixture-user', NOW)
    seen = []
    apply = release.publisher.apply
    def pending(plan):
        result = apply(plan)
        seen.append(json.loads(Reader(service, 'default', NativeFiles(release)).view('meeting-brief')))
        return {'status': 'unknown', 'reason': 'fixture readback interrupted'}
    release.publisher.apply = pending
    assert service.execute(action['id'], NOW)['status'] == 'unknown'
    assert seen[0]['success'] is False
    assert 'content' not in seen[0]
    assert json.loads(Reader(service, 'default', NativeFiles(release)).view('meeting-brief'))['success'] is False


def test_same_name_copy_and_content_tampering_are_rejected(release):
    Reader = reader_type(); release.publish()
    native = NativeFiles(release); reader = Reader(release.service, 'default', native)
    current = release.published / 'default/view/meeting-brief/SKILL.md'
    copy = release.root / 'copy.md'; copy.write_text(current.read_text())
    native.alternate = copy
    assert json.loads(reader.view('meeting-brief'))['success'] is False
    # The caller-selected alias must not hide the canonical managed name.
    assert json.loads(reader.view('local-alias'))['success'] is False
    native.alternate = None
    current.chmod(0o644); current.write_text('UNAPPROVED REPLACEMENT')
    assert json.loads(reader.view('meeting-brief'))['success'] is False


def test_version_switch_during_load_discards_old_result(release):
    Reader = reader_type(); release.publish()
    native = NativeFiles(release)
    native.on_view = lambda: release.publish('新版本，只使用当前材料。')
    reader = Reader(release.service, 'default', native)
    assert json.loads(reader.view('meeting-brief'))['success'] is False
    assert json.loads(reader.view('meeting-brief'))['managed_release']['version'] == 2
