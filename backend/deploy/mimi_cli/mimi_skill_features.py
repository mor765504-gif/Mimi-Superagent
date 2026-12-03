"""Owned P6 skill consumption. Core remains the only release authority."""
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tarfile
import threading

from adapters.secretary_school.skills import digest


_BINDINGS = {}
_BINDINGS_LOCK = threading.RLock()
_DISABLED_SKILLS = set()


def set_disabled_skills(names):
    """Configure disabled skill names that MUST NOT execute or load on demand."""
    with _BINDINGS_LOCK:
        _DISABLED_SKILLS.clear()
        _DISABLED_SKILLS.update(n.strip() for n in names if isinstance(n, str) and n.strip())


def is_skill_disabled(name, *, disabled_skills=frozenset()):
    if not isinstance(name, str) or not name.strip():
        return False
    bare = name.rsplit(':', 1)[-1].rsplit('/', 1)[-1]
    with _BINDINGS_LOCK:
        return name in _DISABLED_SKILLS or bare in _DISABLED_SKILLS or name in disabled_skills or bare in disabled_skills


def invalidate_native_caches(homes=()):
    """Invalidate only already imported native caches; never import Hermes early."""
    native = sys.modules.get('tools.skills_tool')
    if native is not None:
        native._SKILLS_CACHE.clear()
        native.reset_skill_view_dedup()
    prompt = sys.modules.get('agent.prompt_builder')
    constants = sys.modules.get('hermes_constants')
    if prompt is not None and constants is not None:
        for home in homes:
            token = constants.set_hermes_home_override(home)
            try:
                prompt.clear_skills_system_prompt_cache(clear_snapshot=True)
            finally:
                constants.reset_hermes_home_override(token)


class SkillRuntime:
    """Host-owned wiring into the existing Core Store, publisher and verifier.

    A missing private config explicitly disables publication. Enabling it needs
    the real P6 source-producer OS identity and real immutable scenario program;
    this class never invents either or creates users. The two product profiles
    are the explicit, fixed publication/consumption scope.
    """
    def __init__(self, state, home, kernel):
        self.state, self.kernel = Path(state).resolve(), Path(kernel).resolve()
        home = Path(home).resolve()
        self.homes = {'default': home, 'ai-daily': home / 'profiles/ai-daily'}
        self.views, self.binding = {}, None
        self.enabled = False
        self.status = dict(enabled=False, reason='skills_release_not_configured')

    @classmethod
    def load(cls, state, home, kernel):
        runtime = cls(state, home, kernel)
        path = runtime.state / 'skills-release.json'
        if not path.exists() and not path.is_symlink():
            return runtime
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise ValueError('skills_release_private_file_required')
        config = json.loads(path.read_text())
        required = {'version', 'school_user', 'profiles', 'tools', 'scenario_command'}
        if not isinstance(config, dict) or set(config) != required or config.get('version') != 1:
            raise ValueError('skills_release_config_invalid')
        if (not isinstance(config['profiles'], list) or len(config['profiles']) != 2 or
                set(config['profiles']) != set(runtime.homes)):
            raise ValueError('skills_release_profiles_must_match_product')
        if (not isinstance(config['tools'], list) or not config['tools'] or
                any(not isinstance(name, str) or not name.strip() for name in config['tools']) or
                len(set(config['tools'])) != len(config['tools'])):
            raise ValueError('skills_release_tool_allowlist_invalid')
        if not isinstance(config['school_user'], str) or not config['school_user'].strip():
            raise ValueError('skills_release_source_identity_required')
        import pwd
        try:
            runtime.source_uid = pwd.getpwnam(config['school_user']).pw_uid
        except KeyError:
            raise ValueError('skills_release_source_identity_unavailable') from None
        if runtime.source_uid in (0, os.geteuid()):
            raise ValueError('skills_release_distinct_unprivileged_source_identity_required')
        from assisthub_core.skills_release.runtime import TrustedScenarioCommand
        from adapters.secretary_school.discovery import HermesDiscovery
        from adapters.secretary_school.publisher import LocalPublisher
        runtime.scenarios = TrustedScenarioCommand(config['scenario_command'])
        runtime.tools = tuple(config['tools'])
        runtime.root = runtime.state / 'skill-releases'
        runtime.root.mkdir(mode=0o700, exist_ok=True)
        runtime.discovery = HermesDiscovery(runtime.root, runtime.homes, python=sys.executable,
            hermes_source=runtime.kernel, release_source=Path(__file__).resolve().parents[2])
        publisher = LocalPublisher(runtime.root, runtime.homes, runtime.discovery, school_uid=runtime.source_uid)
        for profile in runtime.homes:
            publisher._managed_directory(runtime.root / profile)
            view = runtime.root / profile / 'view'
            publisher._managed_directory(view)
            runtime.views[profile] = view
        runtime.enabled = True
        runtime.status = dict(enabled=True, reason='configured')
        return runtime

    def release_factory(self, verifier):
        if not self.enabled:
            return None
        from assisthub_core.skills_release.runtime import BoundConfirmations, release_factory
        return release_factory(owner='owner', root=self.root, profiles=self.homes,
            school_uid=self.source_uid, discovery=self.discovery, tools=self.tools,
            scenarios=self.scenarios, confirmations=BoundConfirmations(verifier),
            consumer_changed=self.invalidate)

    def invalidate(self):
        invalidate_native_caches(self.homes.values())

    def bind(self, core):
        if not self.enabled:
            return
        service = core.services.release
        if service is None or service.store is not core.store:
            raise ValueError('skills_release_same_core_required')
        if self.binding is not None:
            raise RuntimeError('skills_release_already_bound')
        self.binding = bind_runtime(service, self.homes)
        # Existing P5/P6 visibility reconciliation runs before the native runner.
        core.store._school_release_visibility()

    def close(self):
        if self.binding is not None:
            self.binding.close()
            self.binding = None
        self.invalidate()


class NativeBinding:
    def __init__(self, service, homes):
        self.service = service
        self.homes = {str(Path(home).resolve()): profile for profile, home in homes.items()}
        if set(self.homes.values()) != service.profiles:
            raise ValueError('skills_release_profile_binding_mismatch')
        self.active, self.tokens = True, {}
        with _BINDINGS_LOCK:
            if set(self.homes) & set(_BINDINGS):
                raise RuntimeError('skills_release_home_already_bound')
            for home in self.homes:
                _BINDINGS[home] = self

    def refresh(self, home):
        snapshot = self.service.consumer_snapshot(self.homes[str(Path(home).resolve())])
        token = digest(snapshot)
        if self.tokens.get(str(home)) != token:
            invalidate_native_caches(self.homes)
            self.tokens[str(home)] = token

    def close(self):
        with _BINDINGS_LOCK:
            self.active = False
            for home in self.homes:
                if _BINDINGS.get(home) is self:
                    del _BINDINGS[home]
        self.tokens.clear()


def bind_runtime(service, homes):
    """Only the owned host injects live authority; plugin JSON cannot supply it."""
    return NativeBinding(service, homes)


def _binding(home):
    with _BINDINGS_LOCK:
        binding = _BINDINGS.get(str(Path(home).resolve()))
        return binding if binding is not None and binding.active else None


def _inspect_native(native, name, *, file_path=None, task_id=None):
    """Internal reads are not evidence that a curator received their contents.

    Native skill_view marks files even with preprocessing off. Isolate only its
    read-mark ContextVar, retaining the caller's existing marks and provenance.
    No native function or shared mark object is patched/cleared.
    """
    from tools.skill_manager_guards import _background_review_read_paths
    token = _background_review_read_paths.set(None)
    try:
        return native.skill_view(name, file_path=file_path, task_id=task_id, preprocess=False)
    finally:
        _background_review_read_paths.reset(token)


def native_read(home, native, operation, arguments, **kwargs):
    binding = _binding(home)
    if binding is None:
        return _denied('managed_skill_host_unavailable')
    try:
        binding.refresh(home)
        reader = ManagedSkillReader(binding.service, binding.homes[str(Path(home).resolve())], native)
        if operation == 'list':
            result = reader.list(category=arguments.get('category'), task_id=kwargs.get('task_id'))
        else:
            result = reader.view(arguments.get('name'), file_path=arguments.get('file_path'), **kwargs)
        with _BINDINGS_LOCK:
            if _binding(home) is not binding:
                return _denied('managed_skill_host_unavailable')
            reader.commit_read_mark()
            return result
    except Exception:
        return _denied('managed_skill_host_unavailable')


def refresh_bound(home):
    binding = _binding(home)
    if binding is not None:
        binding.refresh(home)


def guard_skill_write(home, native, arguments):
    """Constrain an already enabled native skill_manage; never enable that tool."""
    block = {'action': 'block', 'message': 'Managed skills are read-only; use the existing Core release workflow.'}
    binding = _binding(home)
    if binding is None:
        return block
    try:
        profile = binding.homes[str(Path(home).resolve())]
        snapshot = binding.service.consumer_snapshot(profile)
        root = binding.service.publisher.root.resolve()
        operations = arguments.get('operations')
        if operations is None:
            operations = [arguments]
        if not isinstance(operations, list) or not operations:
            return block
        # Pinned Hermes advertises an operations array, which takes precedence
        # over legacy flat fields. Missing per-operation names inherit name.
        names = []
        for operation in operations:
            if not isinstance(operation, dict):
                return block
            name = operation.get('name') or arguments.get('name')
            if not isinstance(name, str) or ManagedSkillReader._managed_name(name, snapshot):
                return block
            names.append(name)
            if operation.get('action') == 'create':
                from agent.skill_utils import get_skill_create_dir
                destination = get_skill_create_dir() or Path(home) / 'skills'
                destination = destination / (operation.get('category') or '') / name
                if destination.resolve().is_relative_to(root):
                    return block
            reader = ManagedSkillReader(binding.service, profile, native)
            source = reader._selection(name)
            if source is not None:
                if reader._classify(name, source, snapshot):
                    return block
                names.extend(value for value in (source['name'], source['canonical']) if isinstance(value, str))
        after = binding.service.consumer_snapshot(profile)
        if any(ManagedSkillReader._managed_name(name, after) for name in names):
            return block
        return None if _binding(home) is binding else block
    except Exception:
        return block


def _denied(reason='managed_skill_unavailable'):
    return json.dumps({'success': False, 'error': reason}, ensure_ascii=False)


def _markdown(document):
    # The existing LocalPublisher's immutable P6 format. A format change must
    # update its consumer together; unrecognized bytes fail closed.
    return ('---\nname: ' + document['skill_id'] +
            '\ndescription: Secretary skill approved by the owner.\n---\n\n# ' +
            document['skill_id'] + '\n\n' + '\n\n'.join(
                '## ' + key + '\n' + (json.dumps(document[key], ensure_ascii=False)
                    if isinstance(document[key], list) else document[key])
                for key in ('trigger', 'inputs', 'procedure', 'required_tools', 'outputs',
                            'stop_rules', 'applicability', 'counterexample')) + '\n')


class ManagedSkillReader:
    """Fence native list/view using the live Core service, without caching bodies.

    Native direct functions are intentionally unchanged: P6's isolated artifact
    probe must read a pending filesystem switch before Core can commit its head.
    Only actual model-facing registered readers pass through this adapter.
    """
    def __init__(self, service, profile, native):
        if profile not in service.profiles:
            raise PermissionError('profile outside release allowlist')
        self.service, self.profile, self.native = service, profile, native
        self.root = Path(service.publisher.root)
        self.returned_path = None

    def commit_read_mark(self):
        """The registered host calls this only for the final permitted result."""
        if self.returned_path is not None:
            self.native._mark_background_review_read(self.returned_path)

    @staticmethod
    def _managed_name(name, snapshot):
        if not isinstance(name, str):
            return None
        for candidate in (name, name.rsplit('/', 1)[-1], name.rsplit(':', 1)[-1]):
            if candidate in snapshot:
                return candidate
        return None

    def _artifact(self, name, state):
        if state.get('status') != 'ok':
            raise PermissionError('managed_skill_unavailable')
        base = self.root / self.profile / name
        view = self.root / self.profile / 'view' / name
        target = base / 'versions' / str(state['version'])
        if (not view.is_symlink() or os.readlink(view) != '../' + name + '/current' or
                not (base / 'current').is_symlink() or
                os.readlink(base / 'current') != 'versions/' + str(state['version']) or
                view.resolve(strict=True) != target.resolve(strict=True)):
            raise PermissionError('managed_skill_source_mismatch')
        # The publisher validates ancestry at writes. Reject redirected or
        # writable immutable payloads at consumption as well.
        self.service.publisher._secure(target)
        for filename in ('SKILL.md', 'manifest.json', 'provenance.json'):
            path = target / filename
            if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o222:
                raise PermissionError('managed_skill_artifact_changed')
        manifest = json.loads((target / 'manifest.json').read_text())
        if manifest != dict(skill_id=name, version=state['version'], content_hash=state['content_hash']):
            raise PermissionError('managed_skill_artifact_changed')
        provenance = json.loads((target / 'provenance.json').read_text())
        if (provenance != state['candidate'] or digest(provenance) != state['artifact_hash'] or
                digest({'document': provenance['document'], 'version': state['version']}) != state['content_hash']):
            raise PermissionError('managed_skill_artifact_changed')
        expected = _markdown(provenance['document'])
        if (target / 'SKILL.md').read_text() != expected:
            raise PermissionError('managed_skill_artifact_changed')
        return target / 'SKILL.md', expected

    def _source(self, requested, result):
        """Resolve native local/plugin selection to its enclosing document.

        Plugin skill responses omit _source_path and use a qualified alias. The
        current native registry supplies that missing path, never the caller.
        Unknown identity cannot become an ordinary-skill exemption.
        """
        if result.get('success') is not True or not isinstance(result.get('content'), str):
            raise PermissionError('skill_source_unavailable')
        source = result.get('_source_path')
        if not source:
            from hermes_cli.plugins import get_plugin_manager
            source = get_plugin_manager().find_plugin_skill(result.get('name') or requested)
        if not source:
            raise PermissionError('skill_source_unavailable')
        selected = self._read_source(source, result.get('name'), bool(result.get('_source_path')))
        if not result['content'].endswith(selected['raw']):
            raise PermissionError('skill_source_changed_during_read')
        selected['prefix'] = result['content'][:-len(selected['raw'])] if selected['raw'] else result['content']
        selected['flat'] = 'skill_dir' in result and result['skill_dir'] is None
        return selected

    def _read_source(self, path, name, native_marks):
        path = Path(path).resolve(strict=True)
        raw = path.read_text(encoding='utf-8-sig', errors='replace')
        frontmatter, _ = self.native._parse_frontmatter(raw)
        return dict(path=path, raw=raw, canonical=frontmatter.get('name'),
                    name=name, native_marks=native_marks, prefix='', flat=False)

    def _selection(self, name):
        """Use the pinned native path resolver without readiness/setup effects.

        skills_list and write guards must not trigger secret capture, credential
        registration, preprocessing or read-before-write marks. Qualified plugin
        paths come only from the current native PluginManager registry.
        """
        if self.native._skill_lookup_path_error(name):
            return None
        path, directory, local_category, plugin = None, None, None, False
        if ':' in name:
            from agent.skill_utils import is_valid_namespace, parse_qualified_name
            from hermes_cli.plugins import get_plugin_manager
            namespace, bare = parse_qualified_name(name)
            if not is_valid_namespace(namespace): return None
            manager = get_plugin_manager()
            path = manager.find_plugin_skill(name)
            plugin = path is not None
            if path is None:
                if manager.list_plugin_skills(namespace): return None
                local_category = f'{namespace}/{bare}' if bare else None
        if path is None:
            project_dirs, all_dirs, _ = self.native._skill_search_dirs()
            error, directory, path = self.native._locate_skill(name, local_category, project_dirs, all_dirs)
            if error is not None or path is None: return None
        source = self._read_source(path, name, not plugin)
        source['flat'] = not plugin and directory is None
        if not plugin:
            source['name'] = source['canonical'] or (Path(directory).name if directory else Path(path).stem)
        return source

    @staticmethod
    def _same_source(left, right):
        return left is not None and right is not None and all(
            left[key] == right[key] for key in ('path', 'raw', 'canonical', 'name', 'native_marks', 'flat'))

    def _verify_selection(self, name, state, source):
        path, body = self._artifact(name, state)
        if (source['name'] != name or source['path'] != path.resolve(strict=True) or source['raw'] != body):
            raise PermissionError('managed_skill_source_mismatch')

    def _classify(self, requested, source, snapshot):
        managed = (self._managed_name(requested, snapshot) or
                   self._managed_name(source['name'], snapshot) or
                   self._managed_name(source['canonical'], snapshot))
        if managed is None and source['path'].is_relative_to(self.root.resolve()):
            raise PermissionError('managed_skill_source_unavailable')
        return managed

    def _ordinary_result(self, name, file_path, payload, source, kwargs):
        """Use native effects on verified captured bytes, with no second live load.

        Mirrors the pinned registered reader's dedup/usage helpers. Its original
        handler reopens skill_view(preprocess=True), which could preprocess a
        newly switched managed path before a consumer can reject it.
        """
        task_id = kwargs.get('task_id')
        dedup_task = None if self.native.is_background_review() else task_id
        stub = self.native._check_skill_view_dedup(dedup_task, name, file_path)
        if stub is not None:
            return stub
        if not file_path or source['flat']:
            # Legacy flat .md skills explicitly have no directory. Plugin
            # responses omit this key; their registry-resolved parent applies.
            directory = source['path'].parent
            if 'skill_dir' in payload and payload['skill_dir'] is None:
                directory = None
            payload = dict(payload, content=source['prefix'] + self.native._preprocess_skill(
                source['raw'], directory, task_id,
                'Could not preprocess ordinary skill %s', source['name']))
        with suppress(Exception):
            self.native._record_skill_view(dedup_task, name, file_path, payload)
            from tools.skill_usage import bump_use, bump_view
            resolved = payload.get('name') or name
            bump_view(str(resolved))
            bump_use(str(resolved), task_id=task_id, session_id=kwargs.get('session_id'))
        return json.dumps(payload, ensure_ascii=False)

    def list(self, category=None, task_id=None):
        self.returned_path = None
        try:
            before = self.service.consumer_snapshot(self.profile)
            result = json.loads(self.native.skills_list(category=category, task_id=task_id))
            if result.get('success') is not True:
                return json.dumps(result, ensure_ascii=False)
            after = self.service.consumer_snapshot(self.profile)
            rows = []
            for row in result['skills']:
                name = row['name']
                try:
                    # Listing omits source paths, so resolve the selected local
                    # or plugin document. Aliases use the same source classifier.
                    source = self._selection(name)
                    if source is None: continue
                    managed = self._classify(name, source, before) or self._classify(name, source, after)
                    if managed is not None:
                        if (before.get(managed) != after.get(managed) or
                                after.get(managed, {}).get('status') != 'ok'):
                            continue
                        self._verify_selection(managed, after[managed], source)
                    # Keep only identity until the last source/head check, not bodies.
                    rows.append((row, {key: source[key] for key in ('path', 'canonical', 'name')}))
                except Exception:
                    continue
            final = self.service.consumer_snapshot(self.profile)
            rows = [row for row, source in rows if (name := self._classify(row['name'], source, final)) is None
                    or (after.get(name) == final.get(name) and final[name]['status'] == 'ok')]
            result.update(skills=rows, count=len(rows),
                          categories=sorted({r['category'] for r in rows if r.get('category')}))
            return json.dumps(result, ensure_ascii=False)
        except Exception:
            return _denied('skill_catalog_unavailable')

    def _verify_view(self, name, state, result):
        expected_path, expected_text = self._artifact(name, state)
        if (result.get('success') is not True or result.get('name') != name or
                result.get('setup_needed') is not False or result.get('readiness_status') != 'available' or
                Path(result.get('_source_path', '')).resolve(strict=True) != expected_path.resolve(strict=True) or
                result.get('content') != expected_text):
            raise PermissionError('managed_skill_source_mismatch')

    def view(self, name, file_path=None, **kwargs):
        self.returned_path = None
        try:
            before = self.service.consumer_snapshot(self.profile)
            managed = self._managed_name(name, before)
            if managed is not None and before[managed]['status'] != 'ok':
                return _denied()
            selected_before = self._selection(name)
            if selected_before is None:
                return _denied('skill_source_unavailable')
            managed = managed or self._classify(name, selected_before, before)
            if managed is not None:
                if file_path is not None:
                    return _denied('managed_skill_reference_not_approved')
                self._verify_selection(managed, before[managed], selected_before)
            source, payload = selected_before, None
            # A native supporting-file read returns before readiness/setup.
            # Resolve enclosing identity purely, then read only that target.
            # Legacy flat .md skills instead fall back to their main document.
            if not file_path or source['flat']:
                preview = json.loads(_inspect_native(self.native, name, task_id=kwargs.get('task_id')))
                if preview.get('success') is not True:
                    return json.dumps(preview, ensure_ascii=False)
                source = self._source(name, preview)
                if not self._same_source(source, selected_before):
                    return _denied('managed_skill_changed_during_read')
                managed = managed or self._classify(name, source, before)
                if managed is not None:
                    self._verify_view(managed, before[managed], preview)
                    after = self.service.consumer_snapshot(self.profile)
                    if after.get(managed) != before[managed]:
                        return _denied('managed_skill_changed_during_read')
                    preview['managed_release'] = dict(profile=self.profile, version=before[managed]['version'],
                        content_hash=before[managed]['content_hash'])
                    if source['native_marks']: self.returned_path = source['path']
                    return json.dumps(preview, ensure_ascii=False)
                payload = preview
            selected = source['path']
            if payload is None:
                payload = json.loads(_inspect_native(self.native, name, file_path=file_path,
                                                    task_id=kwargs.get('task_id')))
                if payload.get('success') is not True:
                    return json.dumps(payload, ensure_ascii=False)
                selected = Path(payload.get('_source_path', '')).resolve(strict=True)
                if (selected.is_relative_to(self.root.resolve()) or
                        not selected.is_relative_to(source['path'].parent)):
                    return _denied('managed_skill_source_mismatch')
            observed = self._selection(name)
            after = self.service.consumer_snapshot(self.profile)
            if (not self._same_source(observed, source) or self._classify(name, observed, after) or
                    self._managed_name(payload.get('name'), after)):
                return _denied('managed_skill_changed_during_read')
            result = self._ordinary_result(name, file_path, payload, source, kwargs)
            final = self.service.consumer_snapshot(self.profile)
            if self._classify(name, source, final):
                return _denied('managed_skill_changed_during_read')
            if source['native_marks'] and isinstance(json.loads(result).get('content'), str):
                self.returned_path = selected
            return result
        except Exception:
            return _denied()


# --- SEAM-04: Skill 3-Tier Discovery, On-Demand Loading & External-Action Guard ---

_FRONTMATTER_MAX_BYTES = 8192
_ALLOWED_TIER3_DIRS = frozenset({'scripts', 'references'})
_BLOCKED_DEFAULT_EXTERNAL_ACTIONS = frozenset({
    'auto_send_private_github',
    'auto_send_lark',
    'default_private_github_publish',
    'default_lark_send',
})


def _split_yaml_list(value: str) -> list[str]:
    text = value.strip()
    if text.startswith('[') and text.endswith(']'):
        inner = text[1:-1].strip()
        if not inner:
            return []
        return [item.strip().strip('\'"') for item in inner.split(',') if item.strip().strip('\'"')]
    if not text:
        return []
    return [text.strip('\'"')]


def parse_skill_frontmatter(raw_text: str) -> dict:
    """Parse Tier 1 metadata (name, description, triggers, safety_flags) from frontmatter."""
    if not isinstance(raw_text, str):
        raise ValueError('skill_frontmatter_invalid')
    lines = raw_text.splitlines()
    if not lines or lines[0].strip() != '---':
        return {'name': None, 'description': '', 'triggers': [], 'safety_flags': []}
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == '---':
            end_idx = idx
            break
    if end_idx is None:
        return {'name': None, 'description': '', 'triggers': [], 'safety_flags': []}
    meta = {'name': None, 'description': '', 'triggers': [], 'safety_flags': []}
    current_list_key = None
    for line in lines[1:end_idx]:
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        if stripped.startswith('- ') and current_list_key in ('triggers', 'safety_flags'):
            item = stripped[2:].strip().strip('\'"')
            if item:
                meta[current_list_key].append(item)
            continue
        current_list_key = None
        if ':' not in line:
            continue
        key, val = line.split(':', 1)
        key = key.strip()
        val = val.strip()
        if key in ('name', 'description'):
            meta[key] = val.strip('\'"')
        elif key in ('triggers', 'safety_flags'):
            if val:
                meta[key] = _split_yaml_list(val)
            else:
                current_list_key = key
    return meta


def _read_frontmatter_only(skill_md: Path) -> dict:
    with open(skill_md, 'r', encoding='utf-8-sig', errors='replace') as stream:
        head = stream.read(_FRONTMATTER_MAX_BYTES)
    return parse_skill_frontmatter(head)


def discover_skills_tier1(skill_roots, *, disabled_skills=frozenset()) -> list[dict]:
    """Tier 1 discovery: load ONLY frontmatter index (no SKILL.md body, scripts, or references)."""
    entries = []
    seen = set()
    for root in skill_roots:
        root_path = Path(root)
        if not root_path.is_dir():
            continue
        for child in sorted(root_path.iterdir(), key=lambda p: p.name):
            if not child.is_dir() or child.is_symlink():
                continue
            skill_md = child / 'SKILL.md'
            if not skill_md.is_file() or skill_md.is_symlink():
                continue
            meta = _read_frontmatter_only(skill_md)
            name = meta.get('name') or child.name
            if name in seen:
                continue
            seen.add(name)
            entries.append({
                'name': name,
                'description': meta.get('description', ''),
                'triggers': list(meta.get('triggers', ())),
                'safety_flags': list(meta.get('safety_flags', ())),
                'skill_dir': str(child.resolve()),
                'enabled': not is_skill_disabled(name, disabled_skills=disabled_skills),
                'tier_loaded': 1,
            })
    return entries


def load_skill_tier2(skill_dir_or_name, *, skill_roots=(), disabled_skills=frozenset()) -> dict:
    """Tier 2 on-demand load: load SKILL.md instructions upon invocation (not scripts/references)."""
    candidate = Path(skill_dir_or_name)
    skill_dir = None
    if candidate.is_dir():
        skill_dir = candidate.resolve()
    else:
        target_name = str(skill_dir_or_name)
        if is_skill_disabled(target_name, disabled_skills=disabled_skills):
            raise PermissionError('skill_disabled')
        for root in skill_roots:
            root_path = Path(root)
            if not root_path.is_dir():
                continue
            direct = root_path / target_name
            if direct.is_dir() and (direct / 'SKILL.md').is_file():
                skill_dir = direct.resolve()
                break
            for child in root_path.iterdir():
                if child.is_dir() and (child / 'SKILL.md').is_file():
                    meta = _read_frontmatter_only(child / 'SKILL.md')
                    if (meta.get('name') or child.name) == target_name:
                        skill_dir = child.resolve()
                        break
            if skill_dir is not None:
                break
    if skill_dir is None or not (skill_dir / 'SKILL.md').is_file():
        raise FileNotFoundError('skill_not_found')
    raw = (skill_dir / 'SKILL.md').read_text(encoding='utf-8-sig', errors='replace')
    meta = parse_skill_frontmatter(raw)
    name = meta.get('name') or skill_dir.name
    if is_skill_disabled(name, disabled_skills=disabled_skills):
        raise PermissionError('skill_disabled')
    return {
        'name': name,
        'description': meta.get('description', ''),
        'triggers': list(meta.get('triggers', ())),
        'safety_flags': list(meta.get('safety_flags', ())),
        'instructions': raw,
        'skill_dir': str(skill_dir),
        'tier_loaded': 2,
    }


def load_skill_tier3_resource(skill_dir, relative_path: str, *, disabled_skills=frozenset()) -> dict:
    """Tier 3 on-demand load: load scripts/ or references/ file ONLY when executed."""
    base = Path(skill_dir).resolve(strict=True)
    skill_md = base / 'SKILL.md'
    skill_name = _read_frontmatter_only(skill_md).get('name') if skill_md.is_file() else base.name
    if is_skill_disabled(skill_name or base.name, disabled_skills=disabled_skills):
        raise PermissionError('skill_disabled')
    if not isinstance(relative_path, str) or not relative_path.strip():
        raise ValueError('skill_resource_path_invalid')
    rel = Path(relative_path)
    if rel.is_absolute() or '..' in rel.parts or not rel.parts or rel.parts[0] not in _ALLOWED_TIER3_DIRS:
        raise ValueError('skill_tier3_path_not_allowed')
    target = (base / rel).resolve(strict=True)
    allowed_root = (base / rel.parts[0]).resolve(strict=True)
    if not target.is_relative_to(allowed_root) or not target.is_file():
        raise PermissionError('skill_tier3_traversal_blocked')
    return {
        'name': skill_name or base.name,
        'relative_path': str(rel),
        'content': target.read_text(encoding='utf-8', errors='replace'),
        'tier_loaded': 3,
    }


def check_skill_external_action_guard(skill_meta: dict, action: str, *, user_confirmed: bool = False) -> dict | None:
    """Enforce S01/S02 explicit external-action guard (no default GitHub/Lark auto-send)."""
    flags = set(skill_meta.get('safety_flags', ()) if isinstance(skill_meta, dict) else ())
    requires_explicit = bool(flags & {'explicit_external_action_required', 'no_default_external_send'})
    if action in _BLOCKED_DEFAULT_EXTERNAL_ACTIONS and not user_confirmed:
        return {
            'action': 'block',
            'reason': 'explicit_external_action_required',
            'message': f'Blocked unconfirmed external action: {action}',
        }
    if requires_explicit and action.startswith('external_') and not user_confirmed:
        return {
            'action': 'block',
            'reason': 'explicit_external_action_required',
            'message': f'Blocked unconfirmed external action: {action}',
        }
    return None


# --- MGRS 0.2: Native Hermes Continuous Learning Observability, Isolation & Sedimentation ---

ACTION_RISK_TIERS = frozenset({'E0', 'E1', 'E2', 'E3'})
_EXCLUDED_NATIVE_SKILL_DIRS = frozenset({
    '.curator_backups', '.hub', '.archive', '.locks',
    '.venv', 'venv', 'env', '.env', 'node_modules', '__pycache__',
    '.pytest_cache', '.mypy_cache', '.ruff_cache', '.git',
})
_VERIFIED_RECEIPT_STATUSES = frozenset({'ok', 'completed', 'success', 'succeeded', 'satisfied'})
_SUPPORTED_SUBCONTROLLER_EXECUTORS = {
    'codex': 'codex',
    'codex_jsonl': 'codex',
    'codex_subcontroller': 'codex',
    'agy': 'agy',
    'agy_scoped': 'agy',
    'agy_stream_json': 'agy',
    'agy_subcontroller': 'agy',
}
_FORBIDDEN_RECEIPT_AUTHORITY_FIELDS = frozenset({
    'permissions', 'requested_permissions', 'grant_permissions', 'grants',
    'authorization_grants', 'auto_approve', 'auto_approve_actions',
    'bypass_confirmation', 'allowed_tools', 'tool_allowlist', 'p6_publish',
    'p6_approval', 'elevated_capabilities', 'credentials', 'secrets', 'env',
    'api_key', 'token', 'access_token', 'refresh_token', 'cookie', 'cookies',
})
_FALLBACK_SECRET_PATTERNS = (
    re.compile(
        r'\b(?:sk-(?:ant-|proj-|live-|test-)?[A-Za-z0-9_-]{16,}'
        r'|gh[pous]_[A-Za-z0-9]{20,}'
        r'|github_pat_[A-Za-z0-9_]{20,}'
        r'|AKIA[0-9A-Z]{16}'
        r'|xox[baprs]-[A-Za-z0-9-]{10,}'
        r'|AIza[0-9A-Za-z_-]{30,})\b'
    ),
    re.compile(
        r'(?i)\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|client[_-]?secret'
        r'|private[_-]?key|password|passwd)\s*[:=]\s*[\'"]?[A-Za-z0-9_./+=-]{8,}[\'"]?'
    ),
    re.compile(r'-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----'),
    re.compile(r'\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b'),
    re.compile(r'(?i)\bBearer\s+[A-Za-z0-9._~+/-]{16,}=*'),
)


@contextmanager
def _hermes_home_context(profile_home):
    """Temporarily bind pinned Hermes HERMES_HOME override without mutating process globals."""
    home = Path(profile_home).resolve()
    try:
        import hermes_constants
    except ImportError:
        yield home
        return
    token = hermes_constants.set_hermes_home_override(home)
    try:
        yield home
    finally:
        hermes_constants.reset_hermes_home_override(token)


def _iter_visible_skill_mds(root: Path):
    """Yield SKILL.md paths under *root* skipping Hermes metadata/backup/archive/transient dirs."""
    if not root.is_dir():
        return
    for dirpath, dirnames, filenames in os.walk(root, followlinks=True):
        dirnames[:] = sorted(
            d for d in dirnames
            if d not in _EXCLUDED_NATIVE_SKILL_DIRS
            and not ('SKILL.md' in filenames and d in {'references', 'templates', 'scripts', 'assets'})
        )
        if 'SKILL.md' in filenames:
            yield Path(dirpath) / 'SKILL.md'


def compute_skills_manifest_digest(profile_home, *, external_dirs=(), disabled_skills=frozenset()) -> dict:
    """Compute a deterministic SHA-256 skills manifest digest bound to Hermes native skills state."""
    home = Path(profile_home).resolve()
    local_skills = home / 'skills'
    native_manifest_entries = 0
    with _hermes_home_context(home):
        if local_skills.is_dir():
            with suppress(Exception):
                from agent.prompt_builder import _build_skills_manifest
                native_manifest_entries = len(_build_skills_manifest(local_skills))
    scan_roots: list[tuple[str, Path]] = [('local', local_skills)]
    for ext in external_dirs:
        if ext is not None and str(ext).strip():
            scan_roots.append(('external', Path(ext).resolve()))
    seen: set[str] = set()
    entries: list[dict] = []
    for origin, root in scan_roots:
        for skill_md in _iter_visible_skill_mds(root):
            try:
                raw_bytes = skill_md.read_bytes()
            except OSError:
                continue
            meta = parse_skill_frontmatter(raw_bytes.decode('utf-8-sig', errors='replace'))
            name = str(meta.get('name') or skill_md.parent.name).strip()
            if not name or name in seen or is_skill_disabled(name, disabled_skills=disabled_skills):
                continue
            seen.add(name)
            try:
                rel = skill_md.relative_to(root).as_posix()
            except ValueError:
                rel = skill_md.name
            entries.append({
                'name': name,
                'origin': origin,
                'rel_path': rel,
                'description': meta.get('description', ''),
                'content_sha256': hashlib.sha256(raw_bytes).hexdigest(),
            })
    entries.sort(key=lambda item: (item['name'], item['origin'], item['rel_path']))
    canonical = json.dumps(entries, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    digest_hex = hashlib.sha256(canonical).hexdigest()
    return {
        'skills_manifest_digest': f'sha256:{digest_hex}',
        'skill_count': len(entries),
        'visible_skills': [item['name'] for item in entries],
        'entries': entries,
        'native_manifest_entries': native_manifest_entries,
        'profile_home': str(home),
    }


def evaluate_skill_action_tier_guard(
    skill_meta: dict,
    action: str,
    *,
    risk_tier: str = 'E1',
    user_confirmed: bool = False,
    continuous_grant: bool = False,
    user_takeover: bool = False,
) -> dict:
    """Layer 3 gate combining check_skill_external_action_guard with MGRS E0-E3 risk tiers.

    Skill prose or continuous learning NEVER grants new action authorization.
    """
    tier = str(risk_tier or '').strip().upper()
    if tier not in ACTION_RISK_TIERS:
        raise ValueError(f'unsupported_action_risk_tier:{risk_tier}')
    if not isinstance(action, str) or not action.strip():
        raise ValueError('skill_action_name_required')
    ext_block = check_skill_external_action_guard(skill_meta, action, user_confirmed=bool(user_confirmed))
    if ext_block is not None:
        return {
            'allowed': False,
            'action': 'block',
            'risk_tier': tier,
            'reason': ext_block.get('reason', 'explicit_external_action_required'),
            'message': ext_block.get('message', f'Blocked external action: {action}'),
            'grants_new_permissions': False,
        }
    if tier in ('E0', 'E1'):
        return {
            'allowed': True,
            'action': 'allow',
            'risk_tier': tier,
            'reason': None,
            'message': f'Allowed {tier} local action: {action}',
            'grants_new_permissions': False,
        }
    if tier == 'E2':
        if user_confirmed or continuous_grant:
            return {
                'allowed': True,
                'action': 'allow',
                'risk_tier': tier,
                'reason': None,
                'message': f'Allowed E2 action under explicit authorization: {action}',
                'grants_new_permissions': False,
            }
        return {
            'allowed': False,
            'action': 'block',
            'risk_tier': tier,
            'reason': 'mgrs_e2_explicit_authorization_required',
            'message': f'Blocked E2 action without confirmation or continuous grant: {action}',
            'grants_new_permissions': False,
        }
    # E3: irreversible / payment / credential / destructive actions ALWAYS require user confirmation + takeover.
    if user_confirmed and user_takeover:
        return {
            'allowed': True,
            'action': 'allow',
            'risk_tier': tier,
            'reason': None,
            'message': f'Allowed E3 action under explicit user takeover: {action}',
            'grants_new_permissions': False,
        }
    return {
        'allowed': False,
        'action': 'block',
        'risk_tier': tier,
        'reason': 'mgrs_e3_user_takeover_required',
        'message': f'Blocked E3 action without explicit user confirmation and takeover: {action}',
        'grants_new_permissions': False,
    }


def verify_skill_result_rule(result: dict, result_rule: dict | None, *, cwd=None, verifier=None) -> dict:
    """Layer 4 deterministic result_rule verification (fail-closed)."""
    if not isinstance(result_rule, dict) or not result_rule:
        return {'verified': False, 'kind': None, 'reason': 'result_rule_required'}
    kind = str(result_rule.get('kind') or '').strip()
    if callable(verifier):
        try:
            ok = bool(verifier(result))
        except Exception as exc:
            return {'verified': False, 'kind': kind or 'callable', 'reason': f'verifier_error:{type(exc).__name__}'}
        return {'verified': ok, 'kind': kind or 'callable', 'reason': None if ok else 'verifier_rejected'}
    if not isinstance(result, dict):
        return {'verified': False, 'kind': kind, 'reason': 'result_payload_invalid'}
    if kind == 'native_check':
        if 'expected' in result_rule:
            expected = result_rule['expected']
            actual = result.get('summary') if 'summary' in result else result.get('status')
            ok = actual == expected
            return {'verified': ok, 'kind': kind, 'reason': None if ok else 'expected_summary_mismatch'}
        status = str(result.get('status') or '').strip().lower()
        ok = status in _VERIFIED_RECEIPT_STATUSES or result.get('goal_satisfied') is True
        return {'verified': ok, 'kind': kind, 'reason': None if ok else 'native_check_not_satisfied'}
    if kind == 'artifact_contract':
        refs = result_rule.get('refs')
        if not isinstance(refs, list) or not refs:
            return {'verified': False, 'kind': kind, 'reason': 'artifact_refs_required'}
        base_dir = Path(cwd or result.get('cwd') or '.').resolve()
        for raw_ref in refs:
            if not isinstance(raw_ref, str) or not raw_ref.strip():
                return {'verified': False, 'kind': kind, 'reason': 'artifact_ref_invalid'}
            rel_part, expected_sha = (raw_ref.split('@sha256:', 1) + [None])[:2]
            rel_path = Path(rel_part)
            if rel_path.is_absolute() or '..' in rel_path.parts:
                return {'verified': False, 'kind': kind, 'reason': 'artifact_path_traversal_blocked'}
            target = (base_dir / rel_path).resolve()
            if not target.is_relative_to(base_dir) or not target.is_file():
                return {'verified': False, 'kind': kind, 'reason': f'artifact_missing:{rel_part}'}
            if expected_sha is not None:
                actual_sha = hashlib.sha256(target.read_bytes()).hexdigest()
                if actual_sha != expected_sha.strip().lower():
                    return {'verified': False, 'kind': kind, 'reason': f'artifact_digest_mismatch:{rel_part}'}
        return {'verified': True, 'kind': kind, 'reason': None}
    return {'verified': False, 'kind': kind or None, 'reason': f'unsupported_result_rule:{kind}'}


class SkillExecutionObserver:
    """MGRS 0.2 four-layer observability collector producing ContextEnvelope metadata."""

    def __init__(self, profile_home, *, profile: str = 'default', session_id: str = '', task_id: str = ''):
        self.profile_home = Path(profile_home).resolve()
        self.profile = str(profile or 'default')
        self.session_id = str(session_id or '')
        self.task_id = str(task_id or '')
        self.layer1: dict = {
            'observed': False,
            'skills_manifest_digest': None,
            'visible_skills': [],
            'visible_count': 0,
            'source': None,
            'target_skill_visible': None,
        }
        self.layer2: dict = {'observed': False, 'loaded_skills': []}
        self.layer3: dict = {'observed': False, 'invocations': [], 'allowed_count': 0, 'blocked_count': 0}
        self.layer4: dict = {
            'observed': False,
            'verified': False,
            'result_rule': None,
            'reason': None,
            'skill_usage': {},
        }

    def observe_layer1_manifest(
        self,
        *,
        list_result: dict | str | None = None,
        external_dirs=(),
        disabled_skills=frozenset(),
        target_skill: str | None = None,
    ) -> dict:
        """Layer 1: record manifest digest & Tier-1 visible skills from skills_list / manifest."""
        manifest = compute_skills_manifest_digest(
            self.profile_home,
            external_dirs=external_dirs,
            disabled_skills=disabled_skills,
        )
        visible = list(manifest['visible_skills'])
        source = 'native_manifest'
        if list_result is not None:
            parsed = json.loads(list_result) if isinstance(list_result, str) else dict(list_result)
            if parsed.get('success') is True and isinstance(parsed.get('skills'), list):
                visible = [str(row['name']) for row in parsed['skills'] if isinstance(row, dict) and row.get('name')]
                source = 'hermes_skills_list'
        self.layer1 = {
            'observed': True,
            'skills_manifest_digest': manifest['skills_manifest_digest'],
            'visible_skills': visible,
            'visible_count': len(visible),
            'source': source,
            'target_skill_visible': (target_skill in visible) if target_skill else None,
        }
        return dict(self.layer1)

    def observe_layer2_skill_view(self, view_result: dict | str, *, via: str = 'skill_view') -> dict:
        """Layer 2: record Tier-2 SKILL.md load via Hermes native skill_view / ManagedSkillReader."""
        parsed = json.loads(view_result) if isinstance(view_result, str) else dict(view_result)
        if parsed.get('success') is not True or not isinstance(parsed.get('content'), str):
            raise PermissionError(str(parsed.get('error') or 'skill_view_failed'))
        name = str(parsed.get('name') or '').strip()
        if not name or is_skill_disabled(name):
            raise PermissionError('skill_disabled')
        record = {
            'name': name,
            'via': via,
            'source_path': parsed.get('_source_path'),
            'content_sha256': hashlib.sha256(parsed['content'].encode('utf-8')).hexdigest(),
            'readiness_status': parsed.get('readiness_status'),
            'managed_release': parsed.get('managed_release'),
            'origin': 'p6_managed' if parsed.get('managed_release') else 'local_native',
        }
        self.layer2['observed'] = True
        self.layer2['loaded_skills'].append(record)
        return dict(record)

    def observe_layer3_action(
        self,
        skill_meta: dict,
        action: str,
        *,
        risk_tier: str = 'E1',
        script_path: str | None = None,
        user_confirmed: bool = False,
        continuous_grant: bool = False,
        user_takeover: bool = False,
    ) -> dict:
        """Layer 3: gate and record tool/script invocation under external guard + E0-E3."""
        decision = evaluate_skill_action_tier_guard(
            skill_meta,
            action,
            risk_tier=risk_tier,
            user_confirmed=user_confirmed,
            continuous_grant=continuous_grant,
            user_takeover=user_takeover,
        )
        entry = {
            'skill_name': (skill_meta or {}).get('name') if isinstance(skill_meta, dict) else None,
            'action': action,
            'risk_tier': decision['risk_tier'],
            'script_path': script_path,
            'allowed': decision['allowed'],
            'reason': decision['reason'],
            'user_confirmed': bool(user_confirmed),
            'continuous_grant': bool(continuous_grant),
            'user_takeover': bool(user_takeover),
        }
        self.layer3['observed'] = True
        self.layer3['invocations'].append(entry)
        if decision['allowed']:
            self.layer3['allowed_count'] += 1
        else:
            self.layer3['blocked_count'] += 1
        return decision

    def observe_layer4_verification(
        self,
        skill_name: str,
        result: dict,
        result_rule: dict | None,
        *,
        cwd=None,
        verifier=None,
        record_usage: bool = False,
    ) -> dict:
        """Layer 4: verify result_rule and capture Hermes native skill_usage telemetry."""
        verdict = verify_skill_result_rule(result, result_rule, cwd=cwd, verifier=verifier)
        usage_snapshot = {}
        with _hermes_home_context(self.profile_home):
            from tools import skill_usage
            if record_usage and verdict['verified']:
                skill_usage.bump_use(skill_name, task_id=self.task_id or None, session_id=self.session_id or None)
            usage_snapshot = skill_usage.get_record(skill_name)
        self.layer4 = {
            'observed': True,
            'verified': verdict['verified'],
            'result_rule': dict(result_rule) if isinstance(result_rule, dict) else result_rule,
            'reason': verdict['reason'],
            'skill_name': skill_name,
            'skill_usage': {
                'use_count': usage_snapshot.get('use_count', 0),
                'view_count': usage_snapshot.get('view_count', 0),
                'patch_count': usage_snapshot.get('patch_count', 0),
                'created_by': usage_snapshot.get('created_by'),
                'state': usage_snapshot.get('state'),
                'last_used_at': usage_snapshot.get('last_used_at'),
                'last_viewed_at': usage_snapshot.get('last_viewed_at'),
                'last_patched_at': usage_snapshot.get('last_patched_at'),
            },
        }
        return dict(self.layer4)

    def to_context_envelope(self) -> dict:
        """Return structured ContextEnvelope metadata across all four observability layers."""
        layers = {
            'layer1_manifest': dict(self.layer1),
            'layer2_tier2_load': {
                'observed': self.layer2['observed'],
                'loaded_skills': [dict(item) for item in self.layer2['loaded_skills']],
            },
            'layer3_action_guard': {
                'observed': self.layer3['observed'],
                'invocations': [dict(item) for item in self.layer3['invocations']],
                'allowed_count': self.layer3['allowed_count'],
                'blocked_count': self.layer3['blocked_count'],
            },
            'layer4_verification': dict(self.layer4),
        }
        all_observed = all(layer['observed'] for layer in layers.values())
        return {
            'schema': 'mimi-context-envelope/0.2',
            'profile': self.profile,
            'profile_home': str(self.profile_home),
            'session_id': self.session_id,
            'task_id': self.task_id,
            'skills_manifest_digest': self.layer1.get('skills_manifest_digest'),
            'visible_skills': list(self.layer1.get('visible_skills') or []),
            'loaded_skills': [item['name'] for item in self.layer2['loaded_skills']],
            'layers': layers,
            'all_four_layers_observed': all_observed,
            'grants_new_permissions': False,
        }


def build_skill_context_envelope(observer: SkillExecutionObserver) -> dict:
    """Export structured ContextEnvelope metadata from a SkillExecutionObserver."""
    return observer.to_context_envelope()


def _directory_tree_digest(root: Path | None) -> str | None:
    if root is None:
        return None
    base = Path(root).resolve()
    if not base.exists():
        return 'absent'
    h = hashlib.sha256()
    for path in sorted(base.rglob('*')):
        rel = path.relative_to(base).as_posix().encode('utf-8')
        if path.is_symlink():
            target = os.readlink(path).encode('utf-8')
            h.update(b'L' + len(rel).to_bytes(4, 'big') + rel + len(target).to_bytes(4, 'big') + target)
        elif path.is_file():
            data = path.read_bytes()
            h.update(b'F' + len(rel).to_bytes(4, 'big') + rel + len(data).to_bytes(8, 'big') + data)
    return 'sha256:' + h.hexdigest()


def _path_within_strict(candidate: Path, root: Path) -> bool:
    try:
        resolved_candidate = Path(os.path.normpath(str(candidate))).resolve()
        resolved_root = Path(os.path.normpath(str(root))).resolve()
        return resolved_candidate.is_relative_to(resolved_root)
    except (OSError, ValueError):
        return False


def verify_profile_skill_backup_isolation(
    profile_home,
    *,
    p6_managed_root=None,
    other_profile_homes=(),
) -> dict:
    """Verify Hermes skill_ledger.py & .curator_backups are bound strictly to local profile skills dir.

    Ensures zero overlap with P6 managed directories or sibling profile homes.
    """
    home = Path(profile_home).resolve()
    local_skills = (home / 'skills').resolve()
    expected_ledger = (local_skills / '.curator_ledger.jsonl').resolve()
    expected_curator_backups = (local_skills / '.curator_backups').resolve()
    expected_blobs = (home / '.curator_backups' / 'blobs').resolve()
    p6_root = Path(p6_managed_root).resolve() if p6_managed_root is not None else None
    sibling_homes = tuple(Path(p).resolve() for p in other_profile_homes if Path(p).resolve() != home)
    violations: list[str] = []
    checked_entries = 0
    checked_backups = 0

    for label, path in (
        ('local_skills_dir', local_skills),
        ('ledger_path', expected_ledger),
        ('curator_backups_dir', expected_curator_backups),
        ('ledger_blobs_dir', expected_blobs),
    ):
        if path.is_symlink():
            violations.append(f'symlink_forbidden:{label}')
        if p6_root is not None and (_path_within_strict(path, p6_root) or _path_within_strict(p6_root, path)):
            violations.append(f'p6_overlap:{label}')
        for sibling in sibling_homes:
            if _path_within_strict(path, sibling):
                violations.append(f'sibling_profile_overlap:{label}:{sibling}')

    with _hermes_home_context(home):
        from agent import curator_backup
        from tools import skill_ledger

        actual_ledger = skill_ledger.ledger_path().resolve()
        actual_blobs = skill_ledger.blobs_dir().resolve()
        actual_backups = curator_backup._backups_dir().resolve()
        if actual_ledger != expected_ledger or not _path_within_strict(actual_ledger, local_skills):
            violations.append(f'ledger_path_escaped:{actual_ledger}')
        if actual_blobs != expected_blobs or not _path_within_strict(actual_blobs, home):
            violations.append(f'ledger_blobs_escaped:{actual_blobs}')
        if actual_backups != expected_curator_backups or not _path_within_strict(actual_backups, local_skills):
            violations.append(f'curator_backups_escaped:{actual_backups}')

        for entry in skill_ledger.list_entries():
            checked_entries += 1
            entry_id = entry.get('id', '?')
            for section in ('before', 'after'):
                for item in entry.get(section) or []:
                    raw_p = item.get('path')
                    if not raw_p:
                        continue
                    cand = Path(str(raw_p))
                    if not _path_within_strict(cand, local_skills):
                        violations.append(f'ledger_entry_outside_local_skills:{entry_id}:{raw_p}')
                    if p6_root is not None and _path_within_strict(cand, p6_root):
                        violations.append(f'ledger_entry_targets_p6:{entry_id}:{raw_p}')
                    for sibling in sibling_homes:
                        if _path_within_strict(cand, sibling):
                            violations.append(f'ledger_entry_targets_sibling_profile:{entry_id}:{raw_p}')

        for backup in curator_backup.list_backups():
            checked_backups += 1
            snap_dir = Path(str(backup.get('path', '')))
            if not _path_within_strict(snap_dir, expected_curator_backups):
                violations.append(f'backup_dir_escaped:{snap_dir}')
                continue
            archive = snap_dir / 'skills.tar.gz'
            if archive.is_file():
                try:
                    with tarfile.open(archive, 'r:gz') as tf:
                        for member in tf.getmembers():
                            mname = member.name.replace('\\', '/')
                            if mname.startswith('/') or '..' in Path(mname).parts:
                                violations.append(f'backup_tar_unsafe_member:{backup.get("id")}:{mname}')
                            if member.issym() or member.islnk():
                                violations.append(f'backup_tar_link_member:{backup.get("id")}:{mname}')
                except (OSError, tarfile.TarError) as exc:
                    violations.append(f'backup_tar_unreadable:{backup.get("id")}:{exc}')

    return {
        'isolated': not violations,
        'violations': violations,
        'profile_home': str(home),
        'local_skills_dir': str(local_skills),
        'ledger_path': str(expected_ledger),
        'ledger_blobs_dir': str(expected_blobs),
        'curator_backups_dir': str(expected_curator_backups),
        'p6_managed_root': str(p6_root) if p6_root is not None else None,
        'checked_ledger_entries': checked_entries,
        'checked_backup_snapshots': checked_backups,
    }


def snapshot_profile_skills_isolated(
    profile_home,
    *,
    reason: str = 'mimi-pre-mutation',
    p6_managed_root=None,
    other_profile_homes=(),
) -> dict:
    """Take a Hermes curator_backup snapshot strictly inside local profile skills/.curator_backups."""
    home = Path(profile_home).resolve()
    p6_before = _directory_tree_digest(Path(p6_managed_root)) if p6_managed_root is not None else None
    with _hermes_home_context(home):
        from agent import curator_backup
        snap_dir = curator_backup.snapshot_skills(reason=reason)
    isolation = verify_profile_skill_backup_isolation(
        home,
        p6_managed_root=p6_managed_root,
        other_profile_homes=other_profile_homes,
    )
    p6_after = _directory_tree_digest(Path(p6_managed_root)) if p6_managed_root is not None else None
    p6_untouched = (p6_before == p6_after)
    if not isolation['isolated'] or not p6_untouched:
        raise PermissionError('skill_backup_isolation_violated')
    return {
        'snapshot_dir': str(snap_dir) if snap_dir is not None else None,
        'snapshot_id': snap_dir.name if snap_dir is not None else None,
        'isolation': isolation,
        'p6_untouched': p6_untouched,
    }


def rollback_profile_skill_mutation(
    profile_home,
    entry_id: str,
    *,
    p6_managed_root=None,
    other_profile_homes=(),
) -> dict:
    """Fail-closed single-edit rollback via Hermes skill_ledger.rollback_entry scoped to local profile."""
    home = Path(profile_home).resolve()
    local_skills = (home / 'skills').resolve()
    p6_root = Path(p6_managed_root).resolve() if p6_managed_root is not None else None
    sibling_homes = tuple(Path(p).resolve() for p in other_profile_homes if Path(p).resolve() != home)
    p6_before = _directory_tree_digest(p6_root)

    with _hermes_home_context(home):
        from tools import skill_ledger

        entry = skill_ledger.get_entry(entry_id)
        if entry is None:
            return {
                'ok': False,
                'entry_id': entry_id,
                'message': f"no ledger entry with id '{entry_id}'",
                'p6_untouched': True,
            }
        # Fail closed BEFORE rollback if any entry path escapes local profile skills dir.
        for section in ('before', 'after'):
            for item in entry.get(section) or []:
                raw_p = item.get('path')
                if not raw_p:
                    continue
                cand = Path(str(raw_p))
                if not _path_within_strict(cand, local_skills):
                    return {
                        'ok': False,
                        'entry_id': entry_id,
                        'message': f'refusing rollback outside local profile skills dir: {raw_p}',
                        'p6_untouched': True,
                    }
                if p6_root is not None and _path_within_strict(cand, p6_root):
                    return {
                        'ok': False,
                        'entry_id': entry_id,
                        'message': f'refusing rollback targeting P6 managed dir: {raw_p}',
                        'p6_untouched': True,
                    }
                for sibling in sibling_homes:
                    if _path_within_strict(cand, sibling):
                        return {
                            'ok': False,
                            'entry_id': entry_id,
                            'message': f'refusing rollback targeting sibling profile: {raw_p}',
                            'p6_untouched': True,
                        }
        ok, message = skill_ledger.rollback_entry(entry_id)

    invalidate_native_caches((home,))
    isolation = verify_profile_skill_backup_isolation(
        home,
        p6_managed_root=p6_root,
        other_profile_homes=other_profile_homes,
    )
    p6_after = _directory_tree_digest(p6_root)
    return {
        'ok': bool(ok and isolation['isolated']),
        'entry_id': entry_id,
        'message': message,
        'isolation': isolation,
        'p6_untouched': p6_before == p6_after,
    }


def _assert_no_raw_secrets(text: str) -> None:
    if not isinstance(text, str) or not text:
        return
    for pattern in _FALLBACK_SECRET_PATTERNS:
        if pattern.search(text):
            try:
                from deploy.hermes.privacy_gateway.gateway import PrivacyRefusal
                raise PrivacyRefusal('secret_literal_forbidden_in_experience_sedimentation')
            except ImportError:
                raise PermissionError('secret_literal_forbidden_in_experience_sedimentation') from None


def _redact_experience_text(
    text: str,
    *,
    redactor=None,
    privacy_hook=None,
    privacy_scope: dict | None = None,
) -> str:
    if not isinstance(text, str) or not text.strip():
        return ''
    if privacy_hook is not None:
        if not isinstance(privacy_scope, dict):
            raise ValueError('privacy_scope_required_with_privacy_hook')
        redacted_payload, _ctx = privacy_hook.redact_request(
            {'messages': [{'role': 'user', 'content': text}]},
            scope=privacy_scope,
        )
        out = str(redacted_payload['messages'][0]['content'])
    elif callable(redactor):
        _assert_no_raw_secrets(text)
        out = str(redactor(text))
    else:
        _assert_no_raw_secrets(text)
        out = text
    _assert_no_raw_secrets(out)
    return out.strip()


def record_subcontroller_experience_for_review(
    receipt: dict,
    *,
    executor_kind: str | None = None,
    redactor=None,
    privacy_hook=None,
    privacy_scope: dict | None = None,
    result_rule: dict | None = None,
    result_verifier=None,
    cwd=None,
    existing_messages: list[dict] | None = None,
) -> dict:
    """Convert a verified, redacted Codex/AGY sub-controller receipt into Hermes review input.

    Produces a structured summary + OpenAI/Hermes chat messages_snapshot directly
    consumable by Hermes native agent/background_review.py and tools/skill_manager_tool.py.
    Enforces fail-closed verification, secret/PII redaction, and ZERO new permissions.
    """
    if not isinstance(receipt, dict):
        raise ValueError('subcontroller_receipt_object_required')
    raw_executor = (
        executor_kind
        or receipt.get('executor_kind')
        or receipt.get('codec')
        or receipt.get('executor_ref')
        or ''
    )
    normalized_exec = _SUPPORTED_SUBCONTROLLER_EXECUTORS.get(str(raw_executor).strip().lower())
    if normalized_exec is None:
        raw_lower = str(raw_executor).strip().lower()
        if raw_lower.startswith('codex'):
            normalized_exec = 'codex'
        elif raw_lower.startswith('agy'):
            normalized_exec = 'agy'
        else:
            raise ValueError(f'unsupported_subcontroller_executor:{raw_executor}')

    denied_actions = receipt.get('denied_actions')
    if denied_actions:
        raise ValueError('subcontroller_receipt_has_denied_actions')

    status = str(receipt.get('status') or '').strip().lower()
    if status not in _VERIFIED_RECEIPT_STATUSES:
        raise ValueError(f'subcontroller_receipt_not_verified:{status or "missing"}')
    if receipt.get('verified') is False:
        raise ValueError('subcontroller_receipt_not_verified:explicit_false')
    if 'goal_satisfied' in receipt and receipt.get('goal_satisfied') is not True:
        raise ValueError('subcontroller_receipt_not_verified:goal_not_satisfied')

    effective_rule = result_rule if result_rule is not None else receipt.get('result_rule')
    verification = {'verified': True, 'kind': 'receipt_status', 'reason': None}
    if effective_rule is not None or callable(result_verifier):
        verification = verify_skill_result_rule(
            receipt,
            effective_rule if isinstance(effective_rule, dict) else {'kind': 'callable'},
            cwd=cwd,
            verifier=result_verifier,
        )
        if not verification['verified']:
            raise ValueError(f"subcontroller_result_rule_failed:{verification['reason']}")

    stripped_authority_fields = sorted(
        key for key in receipt
        if str(key).strip().lower() in _FORBIDDEN_RECEIPT_AUTHORITY_FIELDS
    )

    def _clean_text(value) -> str:
        return _redact_experience_text(
            str(value),
            redactor=redactor,
            privacy_hook=privacy_hook,
            privacy_scope=privacy_scope,
        ) if isinstance(value, str) and value.strip() else ''

    def _clean_list(values) -> list[str]:
        if not isinstance(values, (list, tuple)):
            return []
        cleaned = []
        for item in values[:20]:
            text = _clean_text(item)
            if text:
                cleaned.append(text)
        return cleaned

    task_id = str(receipt.get('task_id') or '').strip()
    external_session_id = str(
        receipt.get('external_session_id')
        or receipt.get('conversation_id')
        or receipt.get('thread_id')
        or ''
    ).strip()
    goal = _clean_text(receipt.get('goal'))
    summary = _clean_text(receipt.get('summary') or receipt.get('response'))
    steps = _clean_list(receipt.get('steps') or receipt.get('procedure'))
    pitfalls = _clean_list(receipt.get('pitfalls') or receipt.get('lessons'))
    commands = _clean_list(receipt.get('commands'))
    changed_files = []
    for raw_path in (receipt.get('changed_files') or [])[:30]:
        if not isinstance(raw_path, str) or not raw_path.strip():
            continue
        cleaned_path = raw_path.strip()
        p_obj = Path(cleaned_path)
        if p_obj.is_absolute() or '..' in p_obj.parts:
            continue
        _assert_no_raw_secrets(cleaned_path)
        changed_files.append(cleaned_path)
    if not any((summary, steps, pitfalls)):
        raise ValueError('subcontroller_receipt_missing_substantive_experience')

    review_summary = {
        'schema': 'mimi-subcontroller-experience/0.2',
        'recorded_at': datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z'),
        'executor_kind': normalized_exec,
        'task_id': task_id or None,
        'external_session_id': external_session_id or None,
        'verified': True,
        'redacted': True,
        'verification': verification,
        'goal': goal,
        'summary': summary,
        'steps': steps,
        'pitfalls': pitfalls,
        'commands': commands,
        'changed_files': changed_files,
        'target_store': 'local_native_skills_only',
        'p6_managed_writable': False,
        'grants_new_permissions': False,
        'authorized_actions': [],
        'requires_existing_tool_guards': True,
        'stripped_authority_fields': stripped_authority_fields,
        'allowed_review_tools': ['skills_list', 'skill_view', 'skill_manage'],
    }

    lines = [
        f'[Verified Sub-Controller Experience Receipt — executor={normalized_exec}]',
        f'Goal: {goal}' if goal else 'Goal: (unspecified)',
        f'Verified outcome: {summary}' if summary else 'Verified outcome: completed',
    ]
    if steps:
        lines.append('Procedure steps:\n' + '\n'.join(f'- {step}' for step in steps))
    if pitfalls:
        lines.append('Pitfalls & corrections:\n' + '\n'.join(f'- {pit}' for pit in pitfalls))
    if commands:
        lines.append('Verified commands:\n' + '\n'.join(f'- {cmd}' for cmd in commands))
    if changed_files:
        lines.append('Touched workspace paths: ' + ', '.join(changed_files))
    lines.append(
        'Policy boundary: Sediment reusable procedure/pitfall guidance into local Native Skills ONLY via '
        'skill_manage. Never modify P6 managed/external skills and never grant new action permissions.'
    )

    review_messages = [dict(msg) for msg in (existing_messages or []) if isinstance(msg, dict)]
    review_messages.append({
        'role': 'user',
        'content': f'Sub-controller ({normalized_exec}) completed verified task: {goal or summary}',
    })
    review_messages.append({
        'role': 'assistant',
        'content': '\n'.join(lines),
    })

    review_prompt_focus = (
        f'Distill reusable procedure and pitfalls from the verified {normalized_exec} sub-controller receipt '
        'into a class-level local Native Skill via skill_manage. Do not modify protected or P6 managed skills, '
        'and do not encode or grant any new tool or external-action permissions.'
    )
    return {
        'review_summary': review_summary,
        'review_messages': review_messages,
        'review_prompt_focus': review_prompt_focus,
        'grants_new_permissions': False,
        'authorized_actions': [],
    }
