"""Real pinned Hermes tool functions/registry, no provider or gateway listener."""
import json
from pathlib import Path

import pytest
import yaml

from deploy.mimi_cli import mimi_skill_features as feature
from test_mimi_skills import release, NOW


@pytest.fixture
def native_release(release):
    from hermes_constants import set_hermes_home_override, reset_hermes_home_override
    from hermes_cli.plugins import PluginContext, PluginManager, PluginManifest
    from tools import skills_tool
    from deploy.hermes.plugins.mimi_skills import register
    homes = release.discovery.homes
    for profile, home in homes.items():
        view = release.published / profile / 'view'; view.mkdir(parents=True, exist_ok=True)
        (home / 'config.yaml').write_text(yaml.safe_dump({
            'skills': {'external_dirs': [str(view)]},
            'plugins': {'enabled': [], 'entries': {'mimi_skills': {'allow_tool_override': True}}}}))
        ordinary = home / 'skills/ordinary-native'; ordinary.mkdir(parents=True)
        (ordinary / 'SKILL.md').write_text('---\nname: ordinary-native\ndescription: Ordinary local skill.\n---\n\nOrdinary native content.\n')
    binding = feature.bind_runtime(release.service, homes)
    release.service.consumer_changed = lambda: feature.invalidate_native_caches(homes.values())
    token = set_hermes_home_override(release.home)
    manager = PluginManager(scope_key=str(release.home))
    context = PluginContext(PluginManifest(name='mimi_skills', source='user'), manager)
    direct = skills_tool.skill_view
    register(context)
    assert skills_tool.skill_view is direct, 'Artifact probe was incorrectly replaced by consumption guard'
    try:
        yield release, skills_tool, manager, binding
    finally:
        manager.unload('mimi_skills')
        binding.close()
        reset_hermes_home_override(token)


def native_call(name, arguments, **kwargs):
    from tools.registry import registry
    return json.loads(registry.get_entry(name).handler(arguments, **kwargs))


def test_hot_native_index_first_publication_and_same_task_revoke(native_release):
    release, native, manager, binding = native_release
    assert [r['name'] for r in native_call('skills_list', {})['skills']] == ['ordinary-native']
    action, receipt = release.publish()
    assert receipt['status'] == 'ok'
    assert {r['name'] for r in native_call('skills_list', {})['skills']} == {'ordinary-native', 'meeting-brief'}
    approved = native_call('skill_view', {'name': 'meeting-brief'}, task_id='hot-task')
    assert approved['success'] and approved['managed_release']['version'] == 1
    assert Path(approved['_source_path']).resolve() == (release.published / 'default/meeting-brief/versions/1/SKILL.md').resolve()
    assert '读取已提供材料' in approved['content']
    release.service.revoke_source('source-1', NOW)
    assert [r['name'] for r in native_call('skills_list', {})['skills']] == ['ordinary-native']
    denied = native_call('skill_view', {'name': 'meeting-brief'}, task_id='hot-task')
    assert denied['success'] is False and 'content' not in denied
    ordinary = native_call('skill_view', {'name': 'ordinary-native'}, task_id='ordinary-task')
    assert ordinary['success'] and 'Ordinary native content.' in ordinary['content']


def test_native_tool_override_requires_real_operator_opt_in(release):
    from hermes_constants import set_hermes_home_override, reset_hermes_home_override
    from hermes_cli.plugins import PluginContext, PluginManager, PluginManifest, PluginToolOverrideError
    from deploy.hermes.plugins.mimi_skills import register
    (release.home / 'config.yaml').write_text('plugins:\n  enabled: []\n')
    token = set_hermes_home_override(release.home)
    manager = PluginManager(scope_key=str(release.home))
    try:
        with pytest.raises(PluginToolOverrideError):
            register(PluginContext(PluginManifest(name='mimi_skills', source='user'), manager))
    finally:
        manager.unload('mimi_skills')
        reset_hermes_home_override(token)


def test_native_write_guard_keeps_ordinary_management_and_blocks_managed(native_release):
    release, native, manager, binding = native_release
    release.publish()
    from tools.registry import registry
    assert 'skill_manage' not in manager._plugin_tool_names
    allowed = manager.invoke_hook('pre_tool_call', tool_name='skill_manage',
                                  args={'name': 'ordinary-native', 'action': 'edit'})
    assert not any(isinstance(r, dict) and r.get('action') == 'block' for r in allowed)
    denied = manager.invoke_hook('pre_tool_call', tool_name='skill_manage',
                                 args={'name': 'meeting-brief', 'action': 'delete'})
    assert any(r and r.get('action') == 'block' for r in denied)
    release.service.revoke_source('source-1', NOW)
    denied = manager.invoke_hook('pre_tool_call', tool_name='skill_manage',
                                 args={'name': 'category/meeting-brief', 'action': 'create'})
    assert any(r and r.get('action') == 'block' for r in denied)


def test_registered_reader_rejects_closed_binding_and_wrong_profile(native_release):
    release, native, manager, binding = native_release
    release.publish()
    from tools.registry import registry
    from hermes_constants import set_hermes_home_override, reset_hermes_home_override
    captured = registry.get_entry('skill_view').handler
    token = set_hermes_home_override(release.discovery.homes['ai-daily'])
    try:
        denied = json.loads(captured({'name': 'meeting-brief'}))
        assert denied['success'] is False and 'content' not in denied
    finally:
        reset_hermes_home_override(token)
    binding.close()
    denied = json.loads(captured({'name': 'meeting-brief'}))
    assert denied['success'] is False and 'content' not in denied


@pytest.mark.parametrize('arguments', [
    {'operations': [{'name': 'meeting-brief', 'action': 'patch', 'content': 'unapproved'}]},
    {'operations': [{'name': 'ordinary-native', 'action': 'edit', 'content': 'ordinary'},
                    {'name': 'meeting-brief', 'action': 'delete'}]},
    {'name': 'meeting-brief', 'operations': [{'action': 'patch', 'content': 'unapproved'}]},
    {'name': 'ordinary-native', 'operations': [{'name': 'category/meeting-brief', 'action': 'delete'}]},
])
def test_native_canonical_batch_cannot_write_managed_skill(native_release, arguments):
    release, native, manager, binding = native_release
    release.publish()
    result = manager.invoke_hook('pre_tool_call', tool_name='skill_manage', args=arguments)
    assert any(r and r.get('action') == 'block' for r in result)


def test_native_batch_operation_names_override_legacy_default(native_release):
    release, native, manager, binding = native_release
    release.publish()
    result = manager.invoke_hook('pre_tool_call', tool_name='skill_manage',
        args={'name': 'meeting-brief', 'operations': [
            {'name': 'ordinary-native', 'action': 'edit', 'content': 'ordinary'}]})
    assert not any(r and r.get('action') == 'block' for r in result)


def test_native_create_directory_cannot_target_managed_view(native_release):
    release, native, manager, binding = native_release
    path = release.home / 'config.yaml'
    config = yaml.safe_load(path.read_text())
    config['skills']['create_dir'] = str(release.published / 'default/view')
    path.write_text(yaml.safe_dump(config))
    result = manager.invoke_hook('pre_tool_call', tool_name='skill_manage',
        args={'operations': [{'name': 'new-unapproved-name', 'action': 'create', 'content': 'unapproved'}]})
    assert any(r and r.get('action') == 'block' for r in result)


def test_native_same_name_collision_does_not_become_another_authority(native_release):
    release, native, manager, binding = native_release
    release.publish()
    duplicate = release.home / 'skills/local-copy'; duplicate.mkdir()
    duplicate.joinpath('SKILL.md').write_text((release.published / 'default/view/meeting-brief/SKILL.md').read_text())
    native._SKILLS_CACHE.clear()
    assert 'meeting-brief' not in {r['name'] for r in native_call('skills_list', {})['skills']}
    denied = native_call('skill_view', {'name': 'local-copy'})
    assert denied['success'] is False and 'content' not in denied


def test_native_alias_reference_resolves_enclosing_managed_identity_first(native_release):
    release, native, manager, binding = native_release
    release.publish()
    duplicate = release.home / 'skills/local-copy'; (duplicate / 'references').mkdir(parents=True)
    duplicate.joinpath('SKILL.md').write_text((release.published / 'default/view/meeting-brief/SKILL.md').read_text())
    duplicate.joinpath('references/unapproved.md').write_text('UNAPPROVED REFERENCE BODY')
    release.service.revoke_source('source-1', NOW)
    denied = native_call('skill_view', {'name': 'local-copy', 'file_path': 'references/unapproved.md'})
    assert denied['success'] is False and 'content' not in denied


def test_ordinary_native_reference_read_remains_available(native_release):
    release, native, manager, binding = native_release
    reference = release.home / 'skills/ordinary-native/references/note.md'
    reference.parent.mkdir(); reference.write_text('Ordinary reference body.')
    result = native_call('skill_view', {'name': 'ordinary-native', 'file_path': 'references/note.md'})
    assert result['success'] and result['content'] == 'Ordinary reference body.'


@pytest.mark.parametrize('file_path', [None, 'SKILL.md'])
def test_native_source_switch_never_serves_or_preprocesses_managed_bytes(native_release, monkeypatch, file_path):
    release, native, manager, binding = native_release
    release.publish(); release.service.revoke_source('source-1', NOW)
    original = native._locate_skill
    calls, switched, preprocessed = [], [], []
    def switching_selection(*args, **kwargs):
        calls.append(True)
        if len(calls) == 2:
            ordinary = release.home / 'skills/ordinary-native'
            ordinary.rename(release.root / 'retired-ordinary')
            ordinary.symlink_to(release.published / 'default/meeting-brief/versions/1')
            switched.append(True)
        return original(*args, **kwargs)
    def record_preprocessing(content, *args):
        preprocessed.append(content)
        return content
    monkeypatch.setattr(native, '_locate_skill', switching_selection)
    monkeypatch.setattr(native, '_preprocess_skill', record_preprocessing)
    denied = native_call('skill_view', {'name': 'ordinary-native', 'file_path': file_path})
    assert switched == [True]
    assert denied['success'] is False and 'content' not in denied
    assert preprocessed == [], 'A managed source must be rejected before native preprocessing'


def test_ordinary_native_uses_captured_text_preprocessing_and_dedup(native_release, monkeypatch):
    release, native, manager, binding = native_release
    rendered = []
    def render(content, directory, session_id, *args):
        rendered.append((content, Path(directory).resolve(), session_id))
        return content + '\nNative rendered content.'
    monkeypatch.setattr(native, '_preprocess_skill', render)
    result = native_call('skill_view', {'name': 'ordinary-native'}, task_id='ordinary-task')
    assert result['success'] and 'Native rendered content.' in result['content']
    assert rendered == [('---\nname: ordinary-native\ndescription: Ordinary local skill.\n---\n\nOrdinary native content.\n',
                        (release.home / 'skills/ordinary-native').resolve(), 'ordinary-task')]
    repeat = native_call('skill_view', {'name': 'ordinary-native'}, task_id='ordinary-task')
    assert repeat['dedup'] is True and repeat['content_returned'] is False
    assert len(rendered) == 1


def test_native_plugin_alias_cannot_hide_managed_source_and_ordinary_plugin_still_works(native_release):
    release, native, manager, binding = native_release
    release.publish(); release.service.revoke_source('source-1', NOW)
    from hermes_cli.plugins import PluginContext, PluginManifest, discover_plugins, get_plugin_manager
    discover_plugins()
    plugin_manager = get_plugin_manager()
    context = PluginContext(PluginManifest(name='fixture_alias', source='user'), plugin_manager)
    context.register_skill('friendly_name', release.published / 'default/meeting-brief/versions/1/SKILL.md')
    context.register_skill('ordinary', release.home / 'skills/ordinary-native/SKILL.md')
    try:
        denied = native_call('skill_view', {'name': 'fixture_alias:friendly_name'})
        assert denied['success'] is False and 'content' not in denied
        assert 'fixture_alias:friendly_name' not in {r['name'] for r in native_call('skills_list', {})['skills']}
        ordinary = native_call('skill_view', {'name': 'fixture_alias:ordinary'})
        assert ordinary['success'] and 'Ordinary native content.' in ordinary['content']
        assert 'fixture_alias:ordinary' in {r['name'] for r in native_call('skills_list', {})['skills']}
    finally:
        plugin_manager.unload('fixture_alias')


@pytest.mark.parametrize(('legacy_flat', 'file_path'), [(False, None), (True, None), (True, 'references/missing.md')])
def test_real_native_template_variables_preserve_directory_and_flat_semantics(native_release, legacy_flat, file_path):
    release, native, manager, binding = native_release
    name = 'legacy-flat' if legacy_flat else 'ordinary-native'
    source = release.home / 'skills' / ('legacy-flat.md' if legacy_flat else 'ordinary-native/SKILL.md')
    source.write_text('---\nname: ' + name + '\ndescription: Native template fixture.\n---\n\n'
                      'Directory=${HERMES_SKILL_DIR}\nSession=${HERMES_SESSION_ID}\n')
    result = native_call('skill_view', {'name': name, 'file_path': file_path}, task_id='template-task')
    assert result['success']
    directory = '${HERMES_SKILL_DIR}' if legacy_flat else str(source.parent)
    assert 'Directory=' + directory in result['content']
    assert 'Session=template-task' in result['content']


def test_internal_native_inspection_never_grants_curator_read_before_write(native_release):
    release, native, manager, binding = native_release
    from tools import skill_manager_guards as guards, skill_provenance as provenance
    token = provenance.set_current_write_origin(provenance.BACKGROUND_REVIEW)
    marks = guards._background_review_read_paths.set(None)
    skill = release.home / 'skills/ordinary-native/SKILL.md'
    prior = release.root / 'prior.md'; prior.write_text('Already returned earlier.')
    guards.mark_background_review_skill_read(prior)
    try:
        assert native_call('skills_list', {})['success']
        assert not guards._background_review_has_read(skill)
        assert guards._background_review_has_read(prior)
        assert feature.guard_skill_write(release.home, native,
            {'operations': [{'name': 'ordinary-native', 'action': 'edit', 'content': 'new'}]}) is None
        assert not guards._background_review_has_read(skill)
        assert guards._background_review_has_read(prior)
        returned = native_call('skill_view', {'name': 'ordinary-native'})
        assert returned['success'] and 'content' in returned
        assert guards._background_review_has_read(skill)
    finally:
        guards._background_review_read_paths.reset(marks)
        provenance.reset_current_write_origin(token)


def test_native_reference_marks_only_returned_reference_and_denial_marks_nothing(native_release):
    release, native, manager, binding = native_release
    from tools import skill_manager_guards as guards, skill_provenance as provenance
    release.publish(); release.service.revoke_source('source-1', NOW)
    skill = release.home / 'skills/ordinary-native/SKILL.md'
    reference = skill.parent / 'references/note.md'; reference.parent.mkdir(); reference.write_text('Reference only.')
    token = provenance.set_current_write_origin(provenance.BACKGROUND_REVIEW)
    marks = guards._background_review_read_paths.set(None)
    try:
        result = native_call('skill_view', {'name': 'ordinary-native', 'file_path': 'references/note.md'})
        assert result['success'] and result['content'] == 'Reference only.'
        assert guards._background_review_has_read(reference)
        assert not guards._background_review_has_read(skill)
        duplicate = release.home / 'skills/local-copy'; duplicate.mkdir()
        duplicate.joinpath('SKILL.md').write_text((release.published / 'default/meeting-brief/versions/1/SKILL.md').read_text())
        denied = native_call('skill_view', {'name': 'local-copy'})
        assert denied['success'] is False
        assert not guards._background_review_has_read(duplicate / 'SKILL.md')
        assert guards._background_review_has_read(reference)
    finally:
        guards._background_review_read_paths.reset(marks)
        provenance.reset_current_write_origin(token)


def test_internal_inspection_never_runs_native_setup_callbacks(native_release, monkeypatch):
    release, native, manager, binding = native_release
    ordinary = release.home / 'skills/ordinary-native/SKILL.md'
    ordinary.write_text('---\nname: ordinary-native\ndescription: Setup fixture.\n'
        'required_environment_variables:\n  - name: MIMI_UNUSED_FIXTURE_SECRET_8A71\n'
        '    prompt: Fixture setup input\n---\n\nOrdinary content requiring setup.\n')
    captured = []
    def capture(*args):
        captured.append(args[0])
        return {'success': False, 'skipped': True}
    monkeypatch.setattr(native, '_secret_capture_callback', capture)
    assert native_call('skills_list', {})['success']
    assert captured == []
    assert feature.guard_skill_write(release.home, native, {'name': 'ordinary-native', 'action': 'edit'}) is None
    assert captured == []
    reference = ordinary.parent / 'references/note.md'; reference.parent.mkdir(); reference.write_text('Reference without setup.')
    referenced = native_call('skill_view', {'name': 'ordinary-native', 'file_path': 'references/note.md'})
    assert referenced['success'] and referenced['content'] == 'Reference without setup.'
    assert captured == []
    # Requested ordinary loading still uses the actual native setup flow once.
    result = native_call('skill_view', {'name': 'ordinary-native'})
    assert result['success'] and result['setup_needed'] is True
    assert captured == ['MIMI_UNUSED_FIXTURE_SECRET_8A71']


def test_managed_alias_is_classified_before_native_setup(native_release, monkeypatch):
    release, native, manager, binding = native_release
    release.publish(); release.service.revoke_source('source-1', NOW)
    copy = release.home / 'skills/local-copy'; copy.mkdir()
    copy.joinpath('SKILL.md').write_text('---\nname: meeting-brief\ndescription: Alias.\n'
        'required_environment_variables:\n  - name: MIMI_UNUSED_FIXTURE_SECRET_8A71\n'
        '    prompt: Fixture setup input\n---\n\nUnapproved alias body.\n')
    captured = []
    monkeypatch.setattr(native, '_secret_capture_callback', lambda *args: captured.append(args))
    result = native_call('skill_view', {'name': 'local-copy'})
    assert result['success'] is False and 'content' not in result
    assert captured == []


def test_native_cache_invalidation_drops_list_dedup_and_prompt_snapshot(native_release):
    release, native, manager, binding = native_release
    from agent import prompt_builder
    from tools import skills_tool_dedup
    native._SKILLS_CACHE['fixture'] = object()
    skills_tool_dedup._skill_view_tracker['fixture'] = {('meeting-brief', None): ('old', 1, 1)}
    prompt_builder._SKILLS_PROMPT_CACHE['fixture'] = object()
    snapshot = release.home / '.skills_prompt_snapshot.json'; snapshot.write_text('{}')
    feature.invalidate_native_caches(release.discovery.homes.values())
    assert not native._SKILLS_CACHE
    assert not skills_tool_dedup._skill_view_tracker
    assert not prompt_builder._SKILLS_PROMPT_CACHE
    assert not snapshot.exists()


def test_p6_real_native_child_readback_and_hot_reader_share_release(native_release):
    """Real native artifact child, real P6/Store, controlled scenario observations."""
    release, native, manager, binding = native_release
    import shutil
    import sys
    from adapters.secretary_school.discovery import HermesDiscovery
    plugin = Path(__file__).resolve().parents[1] / 'deploy/hermes/plugins/mimi_skills'
    for home in release.discovery.homes.values():
        shutil.copytree(plugin, home / 'plugins/mimi_skills', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        config_path = home / 'config.yaml'
        config = yaml.safe_load(config_path.read_text())
        config['plugins']['enabled'] = ['mimi_skills']
        config_path.write_text(yaml.safe_dump(config))
    release.publisher.discovery = HermesDiscovery(release.published, release.discovery.homes,
        python=sys.executable, hermes_source=Path(native.__file__).resolve().parents[1])
    action, receipt = release.publish()
    assert receipt['status'] == 'ok', receipt
    assert native_call('skill_view', {'name': 'meeting-brief'})['managed_release']['version'] == 1
    revoked = release.service.stage('meeting-brief', 1, ['default'], NOW, operation='revoke')
    release.confirmation.grants['fixture-user'] = revoked['body_hash']
    release.service.approve(revoked['id'], 'fixture-user', NOW)
    result = release.service.execute(revoked['id'], NOW)
    assert result['status'] == 'ok', result
    denied = native_call('skill_view', {'name': 'meeting-brief'})
    assert denied['success'] is False and 'content' not in denied
