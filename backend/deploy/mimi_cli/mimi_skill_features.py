"""Owned P6 skill consumption. Core remains the only release authority."""
import json
import os
from pathlib import Path
import stat
import sys
import threading
from contextlib import suppress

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
