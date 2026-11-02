#!/usr/bin/env python3
"""Offline pinned-source UI glue installer. --check never writes; --recover is explicit.

Preflight validates every boundary before writing. A fsynced package journal lets
an interrupted installation restore its earlier bytes; external edits refuse
recovery. This is not a service deployment or a multi-file filesystem transaction.
"""
import argparse
import ast
import base64
import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

import patch_hermes_feishu_task_cards as old_task

COMMIT='c07501ec411b5364e5b12b7258c25a6a4c758545'
MARKER='assisthub-feishu-ui-v1'
JOURNAL='.assisthub-feishu-ui-transaction.json'
HERE=Path(__file__).resolve().parent
PACKAGE='assisthub_feishu_ui'
CLASSES={'gateway/platforms/base.py':'BasePlatformAdapter','plugins/platforms/feishu/adapter.py':'FeishuAdapter','gateway/run_turn.py':'GatewayTurnMixin','gateway/run_shutdown.py':'GatewayShutdownMixin'}
PINS={
 'gateway/platforms/base.py:send_final_ledgered':'1f85acf3c1b4dcf9bad98b4e2374913514942449da1c40bcec3449bea9d486a5',
 'plugins/platforms/feishu/adapter.py:_on_card_action_trigger':'a3aebc41f69c1f18096a5c41372f2d1ea1249c682208683f95acef71c49aab2f',
 'plugins/platforms/feishu/adapter.py:_dispatch_inbound_event':'723ef3731237d63f398e5348620a9acc8097494928deb1868229ad846e05dffe',
 'plugins/platforms/feishu/adapter.py:send':'91af8fd4affbaecbdccf095d0831205fea02beab7328f36e8783b8ec58be8c57',
 'plugins/platforms/feishu/adapter.py:edit_message':'70e22c354bb9e03585d3c7486048c9ef8b3e36d35aef63121511f9f47787a29e',
 'plugins/platforms/feishu/adapter.py:connect':'fe315b5bc5f6e84fe56773af0ce245ed2c595930360112315c3c203095216d6e',
 'gateway/run_turn.py:_hmwa_prepare_turn':'e0fc7ddd4e5179759cdf21ca3ba849fbb8bc9d03d8b14affe232c3f3894bf608',
 'gateway/run_turn.py:_run_agent':'e3c93c5779a2a00e960fb575ecfbb8fe3cda7973c8949c783d8046c85862b9f6',
 'gateway/run_turn.py:_run_agent_display_settings':'33131a03200ec7f1c5d9af40fc9c63dd810b0544bcf1ce8405c065e538a24ee9',
 'gateway/run_turn.py:_run_agent_inactivity_warning':'ad917cd124ca4e02b2bef4656a18b785c11b28d2a9f79010374708d407020166',
 'gateway/run_turn.py:_run_agent_notify_long_running':'9635fe9a3e9af952086ea46e8848fa71f581c56233133113f08918d785ad6c10',
 'gateway/run_turn.py:_hmwa_prepend_reasoning':'dbc301fb7a25c3c0bcd6bfcc66f8473e7e34964ae391cf37a48e62d10e7a1a81',
 'gateway/run_turn.py:_hmwa_runtime_footer_line':'5d54e1cfa106b34b1c4e486768f9d37962cf63085830bbb7b65d0d390e60872f',
 'gateway/run_turn.py:_proxy_stream_consumer':'a45118c102dd129260fcd53399f2537db9abbe484f5ed66ef8e930a38c024946',
 'gateway/run_turn.py:_handle_message_with_agent':'948ef45d924756ccb4cc1f6879a7196c88a9ddbab797764d9adcd7d482247b63',
 'gateway/run_shutdown.py:_notify_active_sessions_of_shutdown':'cd00454631b2c9e1d940e710c260f32435632c9bc3158a75d9dc2fff4ba962d2',
}
# Actual VPS 0.21.4 code captured 2026-10-03, NOT a claim about its Git commit.
# Entire files (including comments/unpinned methods) after only known glue removal.
AUDITED_PROFILE='vps-0.21.4-20261003'
AUDITED_FILES={
 'gateway/platforms/base.py':'7141d0c1dd939ad4ab9f78c0b494cc6dc94e4a53a2a70647a9239b79efbd4c87',
 'plugins/platforms/feishu/adapter.py':'fee701443a7499fe6b72589fc9a724587435f130bf9fb17f43a110033b0592c5',
 'gateway/run_turn.py':'3fb2528b0333194fec8592131715a752a82c04e03e4ea151d620d8eb58060d0b',
 'gateway/run_shutdown.py':'69a99a92a212db0799e460725ca4bc0820143e5be905a640267778e418419a25',
 'pyproject.toml':'4d62bca97fdfd8dc5f82fa7898515adfa30cb5b81b91b36bf26a0657169c79bf',
}
AUDITED_DIAG_KEY='gateway/run_turn.py:_run_agent_display_settings'
AUDITED_DIAG_PIN='2a818559b7f6220c485b7d91faf9367dbedd4a12a3d36be14aec9bd2df001ab3'
GATE='            event._heartbeat_execution_started = True\n'
GATE_EXTRA='            from assisthub_feishu_ui.feishu_ui_delivery import native_gate_for_turn\n            native_gate_for_turn(self, event, prepared)\n'
SHUTDOWN_OLD='self._send_shutdown_notice(adapter, chat_id, msg, "active chat", platform_str, metadata=metadata)'
SHUTDOWN_NEW='self._send_shutdown_notice(adapter, chat_id, _assisthub_restart_text(adapter, source, msg), "active chat", platform_str, metadata=metadata)'


def footer(rel):
    function={'gateway/platforms/base.py':'install_base','plugins/platforms/feishu/adapter.py':'install_adapter','gateway/run_turn.py':'install_turn'}.get(rel)
    if function:
        body='from assisthub_feishu_ui.feishu_ui_delivery import '+function+' as _assisthub_ui_install\n_assisthub_ui_install('+CLASSES[rel]+')\n'
    else:body='from assisthub_feishu_ui.feishu_ui_delivery import restart_text as _assisthub_restart_text\n'
    return '\n# '+MARKER+' begin\n'+body+'# '+MARKER+' end\n'


def source_version(root):
    if (root/'.git').exists():
        result=subprocess.run(['git','-C',str(root),'rev-parse','HEAD'],capture_output=True,text=True)
        if result.returncode:raise ValueError('unreadable Hermes Git provenance')
        return result.stdout.strip()
    # Explicit archive provenance: tests copy these bytes from git show COMMIT.
    marker=_safe(root,'.hermes-source-commit')
    return marker.read_text().strip() if marker.exists() else None


def _safe(root,rel):
    path=root/rel
    if Path(rel).is_absolute() or '..' in Path(rel).parts:raise ValueError('unsafe_patch_path')
    for p in (path,*path.parents):
        if p==root.parent:break
        if p.is_symlink():raise ValueError('symlink_patch_target')
    return path


def boundary_digest(method):
    method=copy.deepcopy(method)
    for node in ast.walk(method):
        # Python 3.12 adds type_params=[] even to non-generic definitions.
        # Keep nonempty generics and every other field: neither is this variant.
        if isinstance(node,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef)) and getattr(node,'type_params',None)==[]:
            node._fields=tuple(field for field in node._fields if field!='type_params')
    return hashlib.sha256(ast.dump(method,include_attributes=False).encode()).hexdigest()


def plan(root):
    version=source_version(root)
    if version is not None and version!=COMMIT:raise ValueError('Hermes source commit must be '+COMMIT)
    if (root/JOURNAL).exists():raise ValueError('pending package journal; use --recover explicitly')
    project=_safe(root,'pyproject.toml').read_bytes()
    if b'version = "0.21.4"' not in project:raise ValueError('Hermes version drift')
    originals={rel:_safe(root,rel).read_bytes().decode('utf-8') for rel in CLASSES}
    normalized={}
    for rel,text in originals.items():
        if MARKER in text:
            block=footer(rel)
            if not text.endswith(block) or text.count('# '+MARKER+' begin')!=1:raise ValueError('UI glue drift: '+rel)
            text=text[:-len(block)]
        # Strip only one exact block at its known location; never erase arbitrary
        # repeated snippets to make a modified snapshot match the audit.
        for block,replacement,owner,anchor in (
            (GATE_EXTRA,'','gateway/run_turn.py',GATE+GATE_EXTRA),
            (SHUTDOWN_NEW,SHUTDOWN_OLD,'gateway/run_shutdown.py',SHUTDOWN_NEW),
            (old_task.RUN_TURN_NEW,old_task.RUN_TURN_OLD,'gateway/run_turn.py',old_task.RUN_TURN_NEW),
            (old_task.ADAPTER_BLOCK,'','plugins/platforms/feishu/adapter.py',old_task.ADAPTER_BLOCK+old_task.ADAPTER_ANCHOR),
        ):
            if block in text:
                if rel!=owner or text.count(block)!=1 or anchor not in text:raise ValueError('known glue drift: '+rel)
                text=text.replace(block,replacement,1)
        compile(text,rel,'exec');normalized[rel]=text
    if version is None:
        for rel,digest in AUDITED_FILES.items():
            data=project if rel=='pyproject.toml' else normalized[rel].encode('utf-8')
            if hashlib.sha256(data).hexdigest()!=digest:raise ValueError('audited source drift ('+AUDITED_PROFILE+'): '+rel)
    for key,pin in PINS.items():
        if version is None and key==AUDITED_DIAG_KEY:pin=AUDITED_DIAG_PIN
        rel,name=key.split(':')
        tree=ast.parse(normalized[rel]);classes=[n for n in tree.body if isinstance(n,ast.ClassDef) and n.name==CLASSES[rel]]
        methods=[n for c in classes for n in c.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef)) and n.name==name]
        if len(methods)!=1 or boundary_digest(methods[0])!=pin:raise ValueError('native boundary drift: '+key)
    # Compose the existing task patch in memory; never invoke its writing CLI.
    changes=old_task.plan(root)
    for rel in CLASSES:
        text=changes.get(rel,originals[rel])
        if MARKER not in text:
            if rel=='gateway/run_turn.py':
                if text.count(GATE)!=1:raise ValueError('native admission anchor drift')
                text=text.replace(GATE,GATE+GATE_EXTRA)
            if rel=='gateway/run_shutdown.py':
                if text.count(SHUTDOWN_OLD)!=1:raise ValueError('shutdown notice anchor drift')
                text=text.replace(SHUTDOWN_OLD,SHUTDOWN_NEW)
            text+=footer(rel)
        compile(text,rel,'exec')
        if text!=originals[rel]:changes[rel]=text
    init=root/PACKAGE/'__init__.py'
    if init.exists() and MARKER not in init.read_text():raise ValueError('unowned UI package')
    modules={'__init__.py':'# '+MARKER+'\n'}
    for name in ('feishu_card_style.py','feishu_result_cards.py','feishu_task_cards.py','feishu_ui_delivery.py','feishu_evidence_views.py'):
        text=(HERE/name).read_text()
        for mod in ('feishu_card_style','feishu_result_cards','feishu_task_cards','feishu_evidence_views'):
            text=text.replace('from '+mod+' import','from .'+mod+' import')
        text=text.replace('from adapters.capability_contracts', 'from .capability_contracts')
        text=text.replace('from adapters.moodle_gateway import contract','from . import moodle_contract as contract')
        modules[name]=text
    # Copy the canonical pure types, never maintain a second contract definition.
    for name in ('__init__.py','models.py','mapping.py'):
        modules['capability_contracts/'+name]=(HERE.parents[1]/'adapters/capability_contracts'/name).read_text()
    modules['moodle_contract.py']=(HERE.parents[1]/'adapters/moodle_gateway/contract.py').read_text().replace('from adapters.capability_contracts','from .capability_contracts')
    for name,text in modules.items():
        rel=PACKAGE+'/'+name;path=_safe(root,rel)
        compile(text,rel,'exec')
        if not path.exists() or path.read_text()!=text:changes[rel]=text
    for rel in changes:_safe(root,rel)
    return changes


def _atomic(path,data,mode=0o644):
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix='.'+path.name+'.')
    try:
        with os.fdopen(fd,'wb') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
        os.chmod(tmp,mode);os.replace(tmp,path)
        fd=os.open(path.parent,os.O_RDONLY)
        try:os.fsync(fd)
        finally:os.close(fd)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)


def _write(path,data):
    _atomic(path,data if isinstance(data,bytes) else data.encode(),path.stat().st_mode&0o777 if path.exists() else 0o644)


def recover(root):
    path=_safe(root,JOURNAL)
    if not path.exists():return
    if path.stat().st_mode&0o077 or path.stat().st_uid!=os.getuid():raise ValueError('private recovery journal required')
    journal=json.loads(path.read_text())
    if journal.get('marker')!=MARKER:raise ValueError('unknown recovery journal')
    files=journal['files']
    for rel,row in files.items():
        if rel not in CLASSES and rel!=old_task.MODULE_DEST and not rel.startswith((PACKAGE+'/',old_task.ICONS_DEST+'/')):raise ValueError('unowned recovery target')
        target=_safe(root,rel)
        current=target.read_bytes() if target.exists() else None
        previous=base64.b64decode(row['before'],validate=True) if row['before'] is not None else None
        if current!=previous and (current is None or hashlib.sha256(current).hexdigest()!=row['after']):raise ValueError('recovery refuses external edit: '+rel)
    for rel,row in files.items():
        target=root/rel
        if row['before'] is None:
            if target.exists():target.unlink()
        else:_atomic(target,base64.b64decode(row['before']),row['mode'])
    path.unlink()


def install(root,changes):
    if not changes:return
    files={}
    for rel,text in changes.items():
        path=root/rel;data=text if isinstance(text,bytes) else text.encode()
        files[rel]=dict(before=base64.b64encode(path.read_bytes()).decode() if path.exists() else None,mode=path.stat().st_mode&0o777 if path.exists() else 0o644,after=hashlib.sha256(data).hexdigest())
    _atomic(root/JOURNAL,json.dumps(dict(marker=MARKER,files=files),sort_keys=True).encode(),0o600)
    try:
        for rel,text in changes.items():_write(root/rel,text)
    except Exception:
        recover(root);raise
    (root/JOURNAL).unlink()


def backup_snapshot(root, backup):
    """Snapshot precisely owned code and bind recovery to planned after bytes."""
    changes=plan(root)
    backup=Path(backup)
    if backup.exists():raise ValueError('snapshot_already_exists')
    backup.mkdir(mode=0o700,parents=True)
    files={}
    for rel,text in changes.items():
        path=_safe(root,rel);before=path.read_bytes() if path.exists() else None
        after=text if isinstance(text,bytes) else text.encode()
        files[rel]=dict(before=base64.b64encode(before).decode() if before is not None else None,
            mode=path.stat().st_mode&0o777 if path.exists() else 0o644,
            uid=path.stat().st_uid if path.exists() else None,
            gid=path.stat().st_gid if path.exists() else None,
            after=hashlib.sha256(after).hexdigest())
    _atomic(backup/'snapshot.json',json.dumps(dict(root=str(root),marker=MARKER,files=files)).encode(),0o600)


def restore_snapshot(root, backup):
    path=Path(backup)/'snapshot.json'
    if path.is_symlink() or path.stat().st_mode&0o077 or path.stat().st_uid!=os.getuid():raise ValueError('private_snapshot_required')
    data=json.loads(path.read_text())
    if data.get('root')!=str(root) or data.get('marker')!=MARKER:raise ValueError('snapshot_target_mismatch')
    for rel,row in data['files'].items():
        if rel not in CLASSES and rel!=old_task.MODULE_DEST and not rel.startswith((PACKAGE+'/',old_task.ICONS_DEST+'/')):raise ValueError('unowned_snapshot_target')
        target=_safe(root,rel);current=target.read_bytes() if target.exists() else None
        previous=base64.b64decode(row['before']) if row['before'] is not None else None
        if current!=previous and (current is None or hashlib.sha256(current).hexdigest()!=row['after']):raise ValueError('snapshot_external_edit')
    # Clear an interrupted patch transaction before restoring the external backup.
    if (root/JOURNAL).exists():recover(root)
    for rel,row in data['files'].items():
        target=_safe(root,rel)
        if row['before'] is None:
            if target.exists():target.unlink()
        else:
            _atomic(target,base64.b64decode(row['before']),row['mode'])
            if os.getuid()==0:os.chown(target,row['uid'],row['gid'])
    # Remove newly created, empty package directories only.
    folders={(_safe(root,rel)).parent for rel,row in data['files'].items() if row['before'] is None}
    for folder in sorted(folders,key=lambda p:len(p.parts),reverse=True):
        if folder.is_dir() and not any(folder.iterdir()):folder.rmdir()


def verify_installed(root):
    if plan(root):raise ValueError('installed_patch_differs_from_candidate')
    # Run from the real installation in a fresh process: no repository import can
    # mask missing packaged contracts or a broken relative import.
    code="""from assisthub_feishu_ui.feishu_evidence_views import resolve_evidence_result, build_evidence_view
from assisthub_feishu_ui.capability_contracts import CapabilityResult
from assisthub_feishu_ui.feishu_ui_delivery import stage_agent_evidence
p=build_evidence_view('evidence',**resolve_evidence_result(CapabilityResult('unknown',None,(),(),(),None)))
assert p['conclusion']=='结果未知'
"""
    env=dict(os.environ,PYTHONPATH=str(root),PYTHONDONTWRITEBYTECODE='1')
    subprocess.run([sys.executable,'-c',code],cwd=root,env=env,check=True,capture_output=True)


def main(argv=None):
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('root')
    group=ap.add_mutually_exclusive_group();group.add_argument('--check',action='store_true');group.add_argument('--recover',action='store_true');group.add_argument('--backup-dir');group.add_argument('--restore-dir');group.add_argument('--verify-installed',action='store_true')
    args=ap.parse_args(argv);root=Path(args.root).absolute()
    try:
        if args.backup_dir:
            backup_snapshot(root,Path(args.backup_dir));print('code backup complete');return 0
        if args.restore_dir:
            restore_snapshot(root,Path(args.restore_dir));print('code rollback complete');return 0
        if args.verify_installed:
            verify_installed(root);print('installed evidence imports verified');return 0
        if args.recover:
            recover(root);print('recovery complete');return 0
        changes=plan(root)
        if not args.check:install(root,changes)
        print(('check ok: ' if args.check else 'patched: ')+(', '.join(sorted(changes)) or 'already patched'));return 0
    except (OSError,ValueError,SyntaxError,subprocess.CalledProcessError) as exc:
        print('refused: '+str(exc),file=sys.stderr);return 1


if __name__=='__main__':sys.exit(main())
