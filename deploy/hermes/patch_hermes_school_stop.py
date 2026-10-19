#!/usr/bin/env python3
"""Narrow school/default /stop observer after admission, before command dispatch.

Usage: python3 patch_hermes_school_stop.py HERMES_SOURCE_ROOT [--check]
Refuse source drift; --check validates without writing. Back up the source before
operator installation. This script never installs or restarts a service.
"""
import argparse
import ast
import os
from pathlib import Path
import tempfile

MARKER = 'assisthub-native-stop-v4'
V3_MARKER = 'assisthub-native-stop-v3'
V2_MARKER = 'assisthub-native-stop-v2'
LEGACY_MARKER = 'assisthub-school-stop-v1'
ANCHOR = '''        _admitted = await self._hm_admit_event(event)
        if _admitted is None:
            return None
        event, source, is_internal = _admitted
'''
LEGACY_BLOCK = '''        # assisthub-school-stop-v1: observer only; native stop still owns dispatch.
        if (
            not is_internal
            and getattr(source, "profile", None) == "school"
            and getattr(getattr(source, "platform", None), "value", None) in ("feishu", "lark")
            and (event.text or "").strip() == "/stop"
            and event.allow_gateway_control
            and self._check_slash_access(source, "stop") is None
        ):
            try:
                from hermes_cli.lifecycle import ainvoke_hook as _school_stop_hook
                await asyncio.wait_for(_school_stop_hook(
                    "pre_command", surface="gateway", command="stop", alias_used="stop",
                    args_raw="", session_key=self._session_key_for_source(source),
                    platform=source.platform.value, school_event=event, school_admitted=True,
                ), timeout=2.5)
            except Exception:
                logger.warning("school stop observer unavailable; native stop continues")
'''
V2_BLOCK = '''        # assisthub-native-stop-v2: fixed profiles; observer cannot consume native stop.
        if (
            not is_internal
            and getattr(source, "profile", None) in ("school", "default")
            and getattr(getattr(source, "platform", None), "value", None) in ("feishu", "lark")
            and (event.text or "").strip() == "/stop"
            and event.allow_gateway_control
            and self._check_slash_access(source, "stop") is None
        ):
            try:
                _stop_key = self._session_key_for_source(source)
                _stop_active_event = None
                if source.profile == "default" and self._is_session_running(_stop_key):
                    _stop_state = self._peek_session_state(_stop_key)
                    _stop_active_event = getattr(getattr(_stop_state, "turn", None), "event", None)
                    if (_stop_active_event is not None and
                            self._session_key_for_source(_stop_active_event.source) != _stop_key):
                        _stop_active_event = None
                from hermes_cli.lifecycle import ainvoke_hook as _native_stop_hook
                await asyncio.wait_for(_native_stop_hook(
                    "pre_command", surface="gateway", command="stop", alias_used="stop",
                    args_raw="", session_key=_stop_key, platform=source.platform.value,
                    native_stop_event=event, native_stop_admitted=True,
                    native_stop_active_event=_stop_active_event,
                ), timeout=2.5)
            except Exception:
                logger.warning("native stop observer unavailable; Hermes stop continues")
'''


V3_BLOCK = V2_BLOCK.replace(V2_MARKER, V3_MARKER).replace(
    '        if (\n',
    '        from gateway.session_identity import identity_of as _stop_identity_of\n'
    '        _stop_identity = _stop_identity_of(source)\n'
    '        _stop_profile = _stop_identity.runtime_profile if _stop_identity is not None else None\n'
    '        if (\n', 1,
).replace('getattr(source, "profile", None) in ("school", "default")',
          '_stop_profile in ("school", "default")').replace(
    'if source.profile == "default"', 'if _stop_profile == "default"')


BLOCK = V3_BLOCK.replace(V3_MARKER, MARKER).replace(
    '("feishu", "lark")', '("feishu", "lark", "wecom")')


def patched_source(source):
    if 'assisthub-native-material-authority-v1' in source:
        import importlib.util
        reference=Path(__file__).resolve().with_name('patch_hermes_material_authority.py')
        spec=importlib.util.spec_from_file_location('_material_composition',reference)
        material=importlib.util.module_from_spec(spec);spec.loader.exec_module(material)
        plain=material.strip_source(source)
        return material.patched_source(patched_source(plain))

    if MARKER in source:
        if source.count(MARKER) != 1 or source.count(ANCHOR + BLOCK) != 1:
            raise ValueError('school_stop_partial_or_changed_patch')
        original = source.replace(ANCHOR + BLOCK, ANCHOR, 1)
    elif V3_MARKER in source:
        if source.count(V3_MARKER) != 1 or source.count(ANCHOR + V3_BLOCK) != 1:
            raise ValueError('school_stop_partial_or_changed_v3_patch')
        original = source.replace(ANCHOR + V3_BLOCK, ANCHOR, 1)
    elif V2_MARKER in source:
        if source.count(V2_MARKER) != 1 or source.count(ANCHOR + V2_BLOCK) != 1:
            raise ValueError('school_stop_partial_or_changed_v2_patch')
        original = source.replace(ANCHOR + V2_BLOCK, ANCHOR, 1)
    elif LEGACY_MARKER in source:
        if source.count(LEGACY_MARKER) != 1 or source.count(ANCHOR + LEGACY_BLOCK) != 1:
            raise ValueError('school_stop_partial_or_changed_legacy_patch')
        original = source.replace(ANCHOR + LEGACY_BLOCK, ANCHOR, 1)
    else:
        original = source
    if any(marker in original for marker in (MARKER, V3_MARKER, V2_MARKER, LEGACY_MARKER)):
        raise ValueError('native_stop_mixed_patch_markers')
    tree = ast.parse(original)
    classes = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'GatewayInboundMixin']
    if len(classes) != 1:
        raise ValueError('school_stop_class_anchor_missing')
    methods = {n.name: ast.get_source_segment(original, n) for n in classes[0].body
               if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    required = {
        '_handle_message': (ANCHOR.strip(), '_hm_handle_running_session_message(', '_hm_dispatch_idle_commands('),
        '_hm_admit_event': ('if not self._is_user_authorized_for_source(source):',
                            'not self._admit_bot_message_for_source(source)', 'return event, source, False'),
        '_hm_busy_slash_or_photo': ('self._check_slash_access(source, _cmd_def_inner.name)',
                                   'self._dispatch_busy_slash_command('),
        '_hm_resolve_command': ('self._check_slash_access(source, canonical)', 'self._hm_command_hooks('),
    }
    for name, parts in required.items():
        method = methods.get(name, '')
        if any(method.count(part) != 1 for part in parts):
            raise ValueError('school_stop_source_anchor_changed:' + name)
        if [method.index(part) for part in parts] != sorted(method.index(part) for part in parts):
            raise ValueError('school_stop_source_order_changed:' + name)
    if original.count(ANCHOR) != 1:
        raise ValueError('school_stop_admission_anchor_changed')
    result = original.replace(ANCHOR, ANCHOR + BLOCK, 1)
    compile(result, 'gateway/run_inbound.py', 'exec')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source_root', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    path = args.source_root / 'gateway/run_inbound.py'
    if path.is_symlink() or not path.is_file():
        raise ValueError('school_stop_regular_source_required')
    source = path.read_text(encoding='utf-8')
    result = patched_source(source)
    if not args.check and result != source:
        fd, temporary = tempfile.mkstemp(prefix='.school-stop-', dir=path.parent)
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                stream.write(result)
            os.chmod(temporary, path.stat().st_mode & 0o777)
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
    print('school/default stop: validated' if args.check else 'school/default stop: installed or already present')


if __name__ == '__main__':
    main()
