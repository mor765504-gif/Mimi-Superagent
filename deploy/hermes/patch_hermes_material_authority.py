#!/usr/bin/env python3
"""Finite admitted native request lifecycle; install only in an explicitly selected copy.

No daemon, user command, grant UI, credentials, deployment or service restart.
Install after the existing Student/stop patches. Exact c075 compositions only.
"""
import argparse
import ast
import hashlib
import os
from pathlib import Path
import tempfile

MARKER='assisthub-native-material-authority-v1'
LEGACY_SCHOOL_HASH='e96ba0f99742111705e1dc989c8774abd37e80bf21631aeaef34035413d57874'
STUDENT_HASH='d041b0184ef51b7f6e5df33a5b1949b4ce03a96ac73fd2cd9a4e2885783dd0a9'
PREVIOUS_SCHOOL_HASH='90a2218cbd4c29230840da91cd93f5935a18094cb3cd507c31286a6261101bef'
RECENT_SCHOOL_HASH='748c28cfd8aaf64a7474aea0631d7abc818458b0e31ad5b1671980a03dc71fa9'
PREVIOUS_ASR_SCHOOL_HASH='fe5b514456560a3be79c1d0c2639f4bd4beed08893d17b860d823487a5558d8f'
PREVIOUS_308_SCHOOL_HASH='2e407a45a0724293ac528d493f91487d7bbe8d848370ce6439faba3729af8a67'
SCHOOL_HASH='d041b0184ef51b7f6e5df33a5b1949b4ce03a96ac73fd2cd9a4e2885783dd0a9'
SOURCE_HASHES=('5e66d8b1b7c6c28e471e84b51c57a55415fa30c3df3df5701ddc65a3b8a6b386', 'f7c442ba84bc50fa83f70e8be64944ddd06172dc1491a5a2aff3568aa41d0c3e', '0e36e373dee80a697be9438206c8e090ad1ff976e576060ead54967f74fb3c26', '862a96374235d9d95e60837196a70e733909819366a55917a907f8ab50f90ab2',
    '8c48d1adc247477a6d6ff1eb2df1119a3c5d406757e1c1cbdc175fdf284f99f3',
    'e516f330ccdb95cf279d2047913ab37a84d13f3b331c57f4756324a7c5fbc4d4')
ADMISSION='''        _admitted = await self._hm_admit_event(event)
        if _admitted is None:
            return None
        event, source, is_internal = _admitted
'''
SNAPSHOT='''        _material_snapshot = dict(source=event.source, event_id=event.message_id,
            text=event.text, paths=tuple(event.media_urls or ()),
            internal=getattr(event, "internal", False), control=event.allow_gateway_control)
'''
OPEN='''        _selection_reply = await self._hm_native_selection_callback(event, _material_snapshot)
        if _selection_reply is not None:
            return _selection_reply
        _material_lease = self._hm_material_callback(event, _material_snapshot)
        try:
'''
CLOSE='''        finally:
            if _material_lease is not None:
                _material_lease.close()
'''
OLD_CLOSE=CLOSE
CLOSE='''        finally:
            if _material_lease is not None and not getattr(_material_lease, "suspended", False):
                _material_lease.close()
'''
HELPERS='''    # assisthub-native-material-authority-v1: same-request admission/source lifetime.
    def _hm_material_callback(self, event, snapshot, selection=False, invalidate=False):
        from gateway.session_identity import identity_of
        identity = identity_of(event.source)
        if identity is None or identity.runtime_profile != "school":
            return None
        import hashlib
        import sys
        from pathlib import Path
        from hermes_cli.plugins import iter_hook_callbacks
        candidates = []
        for callback in iter_hook_callbacks("pre_tool_call"):
            module = sys.modules.get(callback.__module__)
            origin = Path(getattr(module, "__file__", ""))
            if origin.parts[-3:] == ("plugins", "school_ingress", "__init__.py"):
                candidates.append((callback, module, origin))
        if len(candidates) != 1:
            raise ValueError("unique_native_material_callback_required")
        callback, module, origin = candidates[0]
        begin = getattr(module, "native_material_begin", None)
        if (origin.is_symlink() or not origin.is_file() or
                hashlib.sha256(origin.read_bytes()).hexdigest() != "SCHOOL_HASH_PENDING" or
                callback is not getattr(module, "pre_tool_call", None) or begin is None or
                Path(callback.__code__.co_filename).resolve() != origin.resolve() or
                Path(begin.__code__.co_filename).resolve() != origin.resolve()):
            raise ValueError("audited_native_material_callback_required")
        stop_allowed = ((event.text or "").strip() == "/stop" and
                        self._check_slash_access(event.source, "stop") is None)
        if invalidate:
            return module.native_selection_invalidate(event)
        if selection:
            key = self._session_key_for_source(event.source)
            def native_lifecycle():
                return (not getattr(self, "_draining", False) and
                    not getattr(self, "_external_drain_active", False) and
                    not self._is_session_running(key) and
                    key not in getattr(self, "_student_unknown_sessions", ()) and
                    self._hm_estop_gate(event, event.source, False) is None)
            return module.native_selection_dispatch(event, snapshot, native_lifecycle=native_lifecycle)
        return begin(event, snapshot, stop_allowed=stop_allowed)

    async def _hm_native_selection_callback(self, event, snapshot):
        from adapters.secretary_school.school_commands import parse_command
        parsed = parse_command(event.text)
        selection = ((parsed is not None and parsed[0] in ("import_student_manual", "import_student_document"))
                     or (event.text or "").startswith(("school select ", "school cancel ", "school process ")))
        if selection:
            paused = self._hm_estop_gate(event, event.source, bool(getattr(event, "internal", False)))
            if paused is not None:
                self._hm_material_callback(event, snapshot, invalidate=True)
                return paused
            key = self._session_key_for_source(event.source)
            if (getattr(self, "_draining", False) or getattr(self, "_external_drain_active", False)
                    or self._is_session_running(key) or key in getattr(self, "_student_unknown_sessions", ())):
                self._hm_material_callback(event, snapshot, invalidate=True)
                return "Student refused; native session is busy or requires reconciliation."
        if not selection and (event.text or "").strip() != "/stop":
            self._hm_material_callback(event, snapshot, invalidate=True)
        result = self._hm_material_callback(event, snapshot, selection=True)
        reply = await result if result is not None else None
        if selection and reply and reply.startswith("Student unknown;"):
            unknown = getattr(self, "_student_unknown_sessions", None)
            if unknown is None:
                unknown = self._student_unknown_sessions = set()
            unknown.add(key)
        return reply

'''


OLD_HELPERS=HELPERS
_OLD_BEGIN='        return begin(event, snapshot, stop_allowed=stop_allowed)\n'
_NEW_BEGIN='''        def pending_lifecycle():
            key = self._session_key_for_source(event.source)
            return (not getattr(self, "_draining", False) and
                    not getattr(self, "_external_drain_active", False) and
                    key not in getattr(self, "_student_unknown_sessions", ()) and
                    self._hm_estop_gate(event, event.source, False) is None)
        return begin(event, snapshot, stop_allowed=stop_allowed, native_lifecycle=pending_lifecycle)
'''
if HELPERS.count(_OLD_BEGIN) != 1: raise ValueError('native_begin_template_drift')
HELPERS=HELPERS.replace(_OLD_BEGIN,_NEW_BEGIN)

PREVIOUS_HELPERS='''    # assisthub-native-material-authority-v1: same-request admission/source lifetime.
    def _hm_material_callback(self, event, snapshot, selection=False):
        from gateway.session_identity import identity_of
        identity = identity_of(event.source)
        if identity is None or identity.runtime_profile != "school":
            return None
        import hashlib
        import sys
        from pathlib import Path
        from hermes_cli.plugins import iter_hook_callbacks
        candidates = []
        for callback in iter_hook_callbacks("pre_tool_call"):
            module = sys.modules.get(callback.__module__)
            origin = Path(getattr(module, "__file__", ""))
            if origin.parts[-3:] == ("plugins", "school_ingress", "__init__.py"):
                candidates.append((callback, module, origin))
        if len(candidates) != 1:
            raise ValueError("unique_native_material_callback_required")
        callback, module, origin = candidates[0]
        begin = getattr(module, "native_material_begin", None)
        if (origin.is_symlink() or not origin.is_file() or
                hashlib.sha256(origin.read_bytes()).hexdigest() != "3da380c81be7af3301d4bf79263fe7b36948dbca69d36a07463b694d289bfaf8" or
                callback is not getattr(module, "pre_tool_call", None) or begin is None or
                Path(callback.__code__.co_filename).resolve() != origin.resolve() or
                Path(begin.__code__.co_filename).resolve() != origin.resolve()):
            raise ValueError("audited_native_material_callback_required")
        stop_allowed = ((event.text or "").strip() == "/stop" and
                        self._check_slash_access(event.source, "stop") is None)
        if selection:
            return module.native_selection_dispatch(event, snapshot)
        return begin(event, snapshot, stop_allowed=stop_allowed)

    async def _hm_native_selection_callback(self, event, snapshot):
        from adapters.secretary_school.school_commands import parse_command
        parsed = parse_command(event.text)
        selection = ((parsed is not None and parsed[0] in ("import_student_manual", "import_student_document"))
                     or (event.text or "").startswith(("school select ", "school cancel ")))
        if selection:
            paused = self._hm_estop_gate(event, event.source, bool(getattr(event, "internal", False)))
            if paused is not None:
                return paused
            key = self._session_key_for_source(event.source)
            if (getattr(self, "_draining", False) or getattr(self, "_external_drain_active", False)
                    or self._is_session_running(key) or key in getattr(self, "_student_unknown_sessions", ())):
                return "Student refused; native session is busy or requires reconciliation."
        result = self._hm_material_callback(event, snapshot, selection=True)
        reply = await result if result is not None else None
        if selection and reply and reply.startswith("Student unknown;"):
            unknown = getattr(self, "_student_unknown_sessions", None)
            if unknown is None:
                unknown = self._student_unknown_sessions = set()
            unknown.add(key)
        return reply

'''


def _method(source):
    tree=ast.parse(source)
    cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='GatewayInboundMixin')
    node=next(n for n in cls.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='_handle_message')
    return ''.join(source.splitlines(keepends=True)[node.lineno-1:node.end_lineno])


def strip_source(source):
    """Remove only our exact audited wrapper for existing installers' composition."""
    if MARKER not in source:return source
    helpers=[template.replace('SCHOOL_HASH_PENDING',h) for template in (HELPERS,OLD_HELPERS)
             for h in (SCHOOL_HASH,PREVIOUS_308_SCHOOL_HASH,PREVIOUS_ASR_SCHOOL_HASH,RECENT_SCHOOL_HASH,PREVIOUS_SCHOOL_HASH,LEGACY_SCHOOL_HASH)]+[PREVIOUS_HELPERS]
    matches=[h for h in helpers if source.count(h)==1]
    if len(matches)!=1:raise ValueError('material_native_helper_drift')
    helper=matches[0]
    source=source.replace(helper,'',1)
    source=source.replace(ADMISSION.replace('            return None',
        '            self._hm_material_callback(event, _material_snapshot, invalidate=True)\n            return None'),ADMISSION,1)
    method=_method(source)
    closes=[ending for ending in (CLOSE,OLD_CLOSE) if method.rstrip('\n').endswith(ending.rstrip('\n'))]
    if method.count(SNAPSHOT)!=1 or method.count(OPEN)!=1 or len(closes)!=1:
        raise ValueError('material_native_wrapper_drift')
    prefix,tail=method.split(OPEN,1)
    protected=tail.rstrip('\n')[:-len(closes[0].rstrip('\n'))]
    original=prefix.replace(SNAPSHOT,'',1)+''.join(line[4:] if line.strip() else line for line in protected.splitlines(keepends=True))
    result=source.replace(method,original.rstrip('\n')+'\n',1)
    # Restore only the exact Student callback binding changed by this wrapper.
    # Existing Student/stop installers can then validate their original bytes.
    return result.replace('!= "'+SCHOOL_HASH+'"','!= "'+STUDENT_HASH+'"').replace(
        '!= "'+PREVIOUS_308_SCHOOL_HASH+'"','!= "'+STUDENT_HASH+'"').replace(
        '!= "'+PREVIOUS_ASR_SCHOOL_HASH+'"','!= "'+STUDENT_HASH+'"').replace(
        '!= "'+RECENT_SCHOOL_HASH+'"','!= "'+STUDENT_HASH+'"').replace(
        '!= "'+PREVIOUS_SCHOOL_HASH+'"','!= "'+STUDENT_HASH+'"').replace(
        '!= "3da380c81be7af3301d4bf79263fe7b36948dbca69d36a07463b694d289bfaf8"','!= "'+STUDENT_HASH+'"')


def patched_source(source):
    original=strip_source(source)
    if hashlib.sha256(original.encode()).hexdigest() not in SOURCE_HASHES:
        import importlib.util
        spec=importlib.util.spec_from_file_location('_native_selection_student_patch',
            Path(__file__).with_name('patch_hermes_student_identity.py'))
        student=importlib.util.module_from_spec(spec);spec.loader.exec_module(student)
        if ('assisthub-student-identity-v1' not in original or
                student.patched_source('gateway/run_inbound.py',original)!=original):
            raise ValueError('material_native_c075_composition_required')
    method=_method(original)
    if method.count(ADMISSION)!=1:raise ValueError('material_native_admission_drift')
    prefix,tail=method.split(ADMISSION,1)
    prefix=prefix+SNAPSHOT+ADMISSION.replace(
        '            return None','            self._hm_material_callback(event, _material_snapshot, invalidate=True)\n            return None')
    changed=prefix+OPEN+''.join('    '+line if line.strip() else line for line in tail.splitlines(keepends=True))
    if not changed.endswith('\n'):changed+='\n'
    changed+=CLOSE
    result=original.replace(method,changed,1).replace('class GatewayInboundMixin:\n',
        'class GatewayInboundMixin:\n'+HELPERS.replace('SCHOOL_HASH_PENDING',SCHOOL_HASH),1)
    result=result.replace('!= "'+STUDENT_HASH+'"','!= "'+SCHOOL_HASH+'"')
    compile(result,'gateway/run_inbound.py','exec')
    old_templates=[OLD_HELPERS.replace('SCHOOL_HASH_PENDING',h) for h in (SCHOOL_HASH,PREVIOUS_308_SCHOOL_HASH,PREVIOUS_ASR_SCHOOL_HASH,RECENT_SCHOOL_HASH,PREVIOUS_SCHOOL_HASH,LEGACY_SCHOOL_HASH)]
    old_templates.append(HELPERS.replace('SCHOOL_HASH_PENDING',PREVIOUS_ASR_SCHOOL_HASH))
    old_templates.append(HELPERS.replace('SCHOOL_HASH_PENDING',PREVIOUS_308_SCHOOL_HASH))
    if MARKER in source and result!=source and PREVIOUS_HELPERS not in source and not any(h in source for h in old_templates):
        raise ValueError('material_native_partial_or_drift')
    return result


def install(root,*,check=False):
    path=Path(root)/'gateway/run_inbound.py'
    if path.is_symlink() or not path.is_file():raise ValueError('material_native_regular_source_required')
    source=path.read_text();result=patched_source(source)
    if not check and result!=source:
        fd,name=tempfile.mkstemp(prefix='.native-material-',dir=path.parent)
        try:
            with os.fdopen(fd,'w') as stream:stream.write(result)
            os.chmod(name,path.stat().st_mode & 0o777);os.replace(name,path)
        finally:
            if os.path.exists(name):os.unlink(name)
    return 'validated' if check else 'installed or already present'


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('root',type=Path);parser.add_argument('--check',action='store_true')
    args=parser.parse_args();print(install(args.root,check=args.check))


if __name__=='__main__':main()
