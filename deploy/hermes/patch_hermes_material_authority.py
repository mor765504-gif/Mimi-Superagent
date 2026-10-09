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
SCHOOL_HASH='e96ba0f99742111705e1dc989c8774abd37e80bf21631aeaef34035413d57874'
SOURCE_HASHES=('5e66d8b1b7c6c28e471e84b51c57a55415fa30c3df3df5701ddc65a3b8a6b386', 'f7c442ba84bc50fa83f70e8be64944ddd06172dc1491a5a2aff3568aa41d0c3e', '0e36e373dee80a697be9438206c8e090ad1ff976e576060ead54967f74fb3c26', '862a96374235d9d95e60837196a70e733909819366a55917a907f8ab50f90ab2')
ADMISSION='''        _admitted = await self._hm_admit_event(event)
        if _admitted is None:
            return None
        event, source, is_internal = _admitted
'''
SNAPSHOT='''        _material_snapshot = dict(source=event.source, event_id=event.message_id,
            text=event.text, paths=tuple(event.media_urls or ()),
            internal=getattr(event, "internal", False), control=event.allow_gateway_control)
'''
OPEN='''        _material_lease = self._hm_material_callback(event, _material_snapshot)
        try:
'''
CLOSE='''        finally:
            if _material_lease is not None:
                _material_lease.close()
'''
HELPERS='''    # assisthub-native-material-authority-v1: same-request admission/source lifetime.
    def _hm_material_callback(self, event, snapshot):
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
        return begin(event, snapshot, stop_allowed=stop_allowed)

'''


def _method(source):
    tree=ast.parse(source)
    cls=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='GatewayInboundMixin')
    node=next(n for n in cls.body if isinstance(n,ast.AsyncFunctionDef) and n.name=='_handle_message')
    return ''.join(source.splitlines(keepends=True)[node.lineno-1:node.end_lineno])


def strip_source(source):
    """Remove only our exact audited wrapper for existing installers' composition."""
    if MARKER not in source:return source
    helper=HELPERS.replace('SCHOOL_HASH_PENDING',SCHOOL_HASH)
    if source.count(helper)!=1:raise ValueError('material_native_helper_drift')
    source=source.replace(helper,'',1)
    method=_method(source)
    if method.count(SNAPSHOT)!=1 or method.count(OPEN)!=1 or not method.rstrip('\n').endswith(CLOSE.rstrip('\n')):
        raise ValueError('material_native_wrapper_drift')
    prefix,tail=method.split(OPEN,1)
    protected=tail.rstrip('\n')[:-len(CLOSE.rstrip('\n'))]
    original=prefix.replace(SNAPSHOT,'',1)+''.join(line[4:] if line.strip() else line for line in protected.splitlines(keepends=True))
    return source.replace(method,original.rstrip('\n')+'\n',1)


def patched_source(source):
    original=strip_source(source)
    if hashlib.sha256(original.encode()).hexdigest() not in SOURCE_HASHES:
        raise ValueError('material_native_c075_composition_required')
    method=_method(original)
    if method.count(ADMISSION)!=1:raise ValueError('material_native_admission_drift')
    prefix,tail=method.split(ADMISSION,1)
    prefix=prefix+SNAPSHOT+ADMISSION
    changed=prefix+OPEN+''.join('    '+line if line.strip() else line for line in tail.splitlines(keepends=True))
    if not changed.endswith('\n'):changed+='\n'
    changed+=CLOSE
    result=original.replace(method,changed,1).replace('class GatewayInboundMixin:\n',
        'class GatewayInboundMixin:\n'+HELPERS.replace('SCHOOL_HASH_PENDING',SCHOOL_HASH),1)
    compile(result,'gateway/run_inbound.py','exec')
    if MARKER in source and result!=source:raise ValueError('material_native_partial_or_drift')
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
