"""Core replacement entrypoint: one existing CoreServer, plus bounded school broker.

Installation replaces the existing Core ExecStart; never run as a second writer.
Configuration/credentials are operator-installed. Import alone does no I/O.
"""
import argparse
import json
import os
from pathlib import Path
import pwd
import signal
import threading
from .turn_auth import TurnVerifier, load_key
from .runtime import SchoolBroker
from .broker import BrokerServer
from .discovery import HermesDiscovery, NativeDiscoveryEnvironmentError
from .preflight import _env
from adapters.intelligence.usage import UsageSink
from assisthub_core.skills_release.runtime import BoundConfirmations, TrustedScenarioCommand, release_factory


def _student_input_path(value):
    """Normalize only root-owned Darwin OS aliases, never an unknown link."""
    import stat
    import sys
    if (not isinstance(value,str) or not value or not value.startswith('/') or
            any(part in ('.','..') for part in value.split('/'))):
        raise ValueError('student_input_invalid')
    path=Path(value)
    if sys.platform=='darwin' and path.parts[1:2] in (('tmp',),('var',)):
        alias=Path('/')/path.parts[1]
        info=alias.lstat()
        if stat.S_ISLNK(info.st_mode):
            expected='/private/'+path.parts[1]
            target=os.readlink(alias)
            if info.st_uid!=0 or target not in (expected,expected.lstrip('/')):
                raise ValueError('student_input_invalid')
            path=Path(expected).joinpath(*path.parts[2:])
    return path


def _student_input_open(value, *, directory=False, create=False):
    """Walk actual descriptors with NOFOLLOW; reject unsafe ancestors and leaves."""
    import stat
    path=_student_input_path(value)
    fd=os.open('/',os.O_RDONLY|os.O_DIRECTORY)
    try:
        for part in path.parts[1:-1]:
            child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
            os.close(fd);fd=child
            info=os.fstat(fd)
            if info.st_uid not in (0,os.geteuid()) or (info.st_mode & 0o022 and
                    not (info.st_uid==0 and info.st_mode & stat.S_ISVTX)):
                raise ValueError('student_input_invalid')
        if len(path.parts)<2: raise ValueError('student_input_invalid')
        if create:
            try:os.mkdir(path.name,0o700,dir_fd=fd)
            except FileExistsError:pass
        flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK
        if directory:flags|=os.O_DIRECTORY
        leaf=os.open(path.name,flags,dir_fd=fd)
        try:
            info=os.fstat(leaf)
            mode=0o700 if directory else 0o600
            regular=stat.S_ISDIR if directory else stat.S_ISREG
            if not regular(info.st_mode) or info.st_uid!=os.geteuid() or stat.S_IMODE(info.st_mode)!=mode:
                raise ValueError('student_input_invalid')
        except BaseException:
            os.close(leaf);raise
        return path,leaf
    finally:os.close(fd)


def _read_student_input_file(value, *, read=True):
    path,fd=_student_input_open(value)
    try:
        before=os.fstat(fd)
        if before.st_size>1024*1024: raise ValueError('student_input_invalid')
        if not read:return str(path)
        with os.fdopen(fd,'rb',closefd=False) as stream:raw=stream.read(1024*1024+1)
        after=os.fstat(fd)
        if len(raw)>1024*1024 or (before.st_dev,before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(
                after.st_dev,after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns):
            raise ValueError('student_input_invalid')
        return raw.decode('utf-8')
    finally:os.close(fd)


def load_student_input_bindings(config):
    """Optional operator mapping, refreshed on every intake and effect/replay."""
    import re
    from datetime import date
    from zoneinfo import ZoneInfo
    from .identity import SchoolObjectRef
    if 'student_inputs_file' not in config:return {}
    def unique(pairs):
        result={}
        for key,value in pairs:
            if key in result:raise ValueError('student_input_invalid')
            result[key]=value
        return result
    value=json.loads(_read_student_input_file(config['student_inputs_file']),object_pairs_hook=unique)
    if not isinstance(value,dict) or set(value)!={'version','bindings'} or type(value['version']) is not int or value['version']!=1:
        raise ValueError('student_input_invalid')
    bindings=value['bindings']
    if not isinstance(bindings,dict) or len(bindings)>128:raise ValueError('student_input_invalid')
    identity=set();paths=set();checkpoints=set()
    for selector,binding in bindings.items():
        if not re.fullmatch('[A-Za-z0-9_.:-]{1,128}',selector):raise ValueError('student_input_invalid')
        if not isinstance(binding,dict) or set(binding)!={'kind','principal','school','file','window_start','window_end','timezone_ref','checkpoint_dir'}:
            raise ValueError('student_input_invalid')
        if binding['kind']!='ics' or binding['principal']!={'sender':config.get('owner'),'chat':config.get('chat'),'profile':'secretary-school'}:
            raise ValueError('student_input_denied')
        school=binding['school']
        if not isinstance(school,dict) or set(school)!={'site_ref','account_ref','term_ref','course_ref','cohort_ref'}:
            raise ValueError('student_input_invalid')
        ref=SchoolObjectRef(**school,kind='ics_event',object_id='binding')
        if ref.term_ref is None:raise ValueError('student_input_invalid')
        if date.fromisoformat(binding['window_end'])<=date.fromisoformat(binding['window_start']):raise ValueError('student_input_invalid')
        if binding['timezone_ref'] is not None:ZoneInfo(binding['timezone_ref'])
        binding['file']=_read_student_input_file(binding['file'],read=False)
        cp=_student_input_path(binding['checkpoint_dir'])
        if cp.exists():
            _,fd=_student_input_open(str(cp),directory=True);os.close(fd)
        else:
            # Validate its actual parent now; creation belongs to authorized intake.
            parent,fd=_student_input_open(str(cp.parent),directory=True);os.close(fd)
        binding['checkpoint_dir']=str(cp)
        if Path(binding['file']).is_relative_to(cp):raise ValueError('student_input_invalid')
        if ref.identity_key in identity or binding['file'] in paths:raise ValueError('student_input_invalid')
        identity.add(ref.identity_key);paths.add(binding['file']);checkpoints.add(str(cp))
    if len(checkpoints)>1:raise ValueError('student_input_invalid')
    core=config.get('core',{})
    if (not isinstance(core.get('host_socket'),str) or not core['host_socket'].strip() or
            not isinstance(core.get('socket'),str) or not core['socket'].strip() or
            os.path.realpath(core['socket'])==os.path.realpath(core['host_socket'])):
        raise ValueError('student_input_invalid')
    return bindings


class StudentCreateIntentVerifier:
    """Core-injected finite API; Core never imports this adapter or its parser.

    Broker/Student assembly retain the raw verifier. This bridge checks the
    SAME credential without consuming the broker's nonce a second time.
    """
    def __init__(self, verifier):
        self._verifier = verifier

    def verify_create_intent(self, credential, *, admin_selector, kind, subject):
        from .school_commands import parse_command
        args = {'admin_selector': admin_selector, 'kind': kind, 'subject': subject}
        event = self._verifier.verify(credential, 'create_admin_case', args, consume=False)
        if parse_command(event['text']) != ('create_admin_case', args):
            raise ValueError('student_create_intent_mismatch')
        return event


def load_runtime_mail_bindings(config):
    """Replacement startup must preserve D17's existing private mail loader.

    No Student/admin permissions are inferred. Invalid configuration fails
    before loading the school signing key or allocating the Core writer.
    """
    from assisthub_core.interpretation import load_mail_bindings
    path = os.environ.get('ASSISTHUB_MAIL_BINDINGS_FILE')
    if path is not None and (not path.strip() or not Path(path).is_absolute()):
        raise ValueError('mail_bindings_path_must_be_absolute')
    bindings = load_mail_bindings(path)
    if bindings:
        core = config.get('core', {})
        host = core.get('host_socket')
        worker = core.get('socket')
        if (not isinstance(host, str) or not host.strip() or
                not isinstance(worker, str) or not worker.strip() or
                os.path.realpath(host) == os.path.realpath(worker)):
            raise ValueError('mail_bindings_need_distinct_host_socket')
    return bindings


def load_runtime_memory_bindings(config):
    """Preserve Core's trusted memory loader at the replacement entry.

    Environment presence is authoritative: only absence is unconfigured.
    Configured invalid grants or sockets refuse before credentials/Store.
    """
    if 'ASSISTHUB_CORE_MEMORY_CONFIG' not in os.environ:
        return None
    from assisthub_core.server import load_startup_memory_bindings
    bindings = load_startup_memory_bindings(os.environ['ASSISTHUB_CORE_MEMORY_CONFIG'])
    core = config.get('core', {})
    host, worker = core.get('host_socket'), core.get('socket')
    if (not isinstance(host, str) or not host.strip() or
            not isinstance(worker, str) or not worker.strip() or
            os.path.realpath(host) == os.path.realpath(worker)):
        raise ValueError('memory_bindings_need_distinct_host_socket')
    return bindings


def validate_student_pack(value, *, moodle_gateway=None):
    """Validate the optional section of the EXISTING private runtime JSON.

    No installed config is created/changed, and absence grants nothing.
    Unknown authority/term/cohort may be recorded but cannot prepare a write.
    """
    from copy import deepcopy
    from .core_port import validate_student_grant
    from .identity import SchoolObjectRef
    from assisthub_core import contracts as c
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {
            'checkpoint_dir', 'school_grants', 'admin_grants', 'deadline_bindings'}:
        raise ValueError('student_pack_fields_mismatch')
    directory = value['checkpoint_dir']
    if not isinstance(directory, str) or not Path(directory).is_absolute():
        raise ValueError('student_checkpoint_directory_required')
    for node in (Path(directory), *Path(directory).parents):
        if node.is_symlink():
            raise ValueError('student_checkpoint_symlink_refused')
    for field, school in (('school_grants', True), ('admin_grants', False)):
        grants = value[field]
        if not isinstance(grants, dict) or len(grants) > 128:
            raise ValueError('student_grants_invalid')
        for selector, grant in grants.items():
            c._nonblank(selector, 'student selector', 128)
            validate_student_grant(grant, school=school)
            if school and (not isinstance(moodle_gateway, dict) or any(
                    grant[k] != moodle_gateway.get(k) for k in ('site_ref', 'account_ref'))):
                raise ValueError('student_moodle_identity_mismatch')
    bindings = value['deadline_bindings']
    if not isinstance(bindings, list) or len(bindings) > 128:
        raise ValueError('student_deadline_bindings_invalid')
    targets, identities = set(), set()
    for binding in bindings:
        if not isinstance(binding, dict) or set(binding) != {
                'school_selector', 'school_ref', 'task_id', 'deadline_authority', 'authority_task_version'}:
            raise ValueError('student_deadline_binding_fields_mismatch')
        selector = binding['school_selector']
        if not isinstance(selector, str) or selector not in value['school_grants']:
            raise ValueError('student_deadline_selector_unconfigured')
        ref = SchoolObjectRef.from_dict(binding['school_ref'])
        grant = value['school_grants'][selector]
        if (ref.site_ref, ref.account_ref) != (grant['site_ref'], grant['account_ref']):
            raise ValueError('student_deadline_identity_mismatch')
        c._nonblank(binding['task_id'], 'task_id', 128)
        c._positive_version(binding['authority_task_version'])
        if binding['deadline_authority'] not in ('unknown', 'lms', 'interpreted', 'manual'):
            raise ValueError('student_deadline_authority_invalid')
        target = (grant['owner_ref'], grant['scope'], binding['task_id'])
        identity = (selector, ref.identity_key)
        if target in targets or identity in identities:
            raise ValueError('student_deadline_binding_conflict')
        targets.add(target); identities.add(identity)
    return deepcopy(value)


def close_unstarted_core(core):
    """CoreServer.stop uses shutdown, which deadlocks without serve_forever.

    Only called before Core.start; close the allocated listeners and writer
    directly. Never start a service as a cleanup side effect.
    """
    for listener in (getattr(core,'_sock_server',None),getattr(core,'_host_sock_server',None)):
        if listener is not None:
            listener.server_close()
            address=getattr(listener,'server_address',None)
            if isinstance(address,str) and address:
                Path(address).unlink(missing_ok=True)
    core.store.close()


def build_runtime(config, *, provider_env):
    from assisthub_core.server import CoreServer
    student_pack = validate_student_pack(config.get('student_pack'), moodle_gateway=config.get('moodle_gateway'))
    load_student_input_bindings(config)
    mail_bindings = load_runtime_mail_bindings(config)
    memory_bindings = load_runtime_memory_bindings(config)
    if Path(config['source_root']).resolve()!=Path(__file__).resolve().parents[2]:
        raise ValueError('selected_release_source_mismatch')
    school=pwd.getpwnam(config['school_user'])
    if school.pw_uid in (0,os.geteuid()):raise ValueError('distinct_school_user_required')
    auth=TurnVerifier(load_key(config['core_turn_key_file']),owner=config['owner'],chat=config['chat'])
    material_enabled=config.get('material_authority',False)
    if type(material_enabled) is not bool:raise ValueError('material_authority_boolean_required')
    material={}
    if material_enabled:
        material={'material_turn_verifier':TurnVerifier(auth.key,owner=auth.owner,chat=auth.chat)}
    release=config['release']
    def replay_scenario_usage():
        sink=UsageSink(core.store.record_usage,config['usage_spool'])
        sink.replay()
        if any(sink.directory.glob('*.json')):
            raise RuntimeError('scenario_usage_replay_pending')
    discovery=HermesDiscovery(release['root'],release['targets'],python=release['hermes_python'],
                              hermes_source=release['hermes_source'])
    factory=release_factory(owner=config['owner'],root=release['root'],profiles=list(release['targets']),
        school_uid=school.pw_uid,discovery=discovery,tools=release['tools'],
        scenarios=TrustedScenarioCommand(release['scenario_command'],
            replay=replay_scenario_usage),
        confirmations=BoundConfirmations(auth))
    # All current scopes survive; no existing owners are reconstructed from snapshots.
    from assisthub_core.service_host import environment_scopes
    scopes=environment_scopes()
    scopes['secretary-school']={'owner':config['owner'],'chat':config['chat'],'profile':'secretary-school'}
    gateway={}
    if config.get('moodle_gateway') is not None:
        from adapters.moodle_gateway.runtime import runtime_factory
        moodle=dict(config['moodle_gateway'],core_socket=config['core']['socket'],
                    core_host_socket=config['core']['host_socket'])
        gateway={'moodle_gateway_factory':runtime_factory(moodle),
                 'moodle_gateway_owner_ref':config['owner']}
    # The old base has no shared Student constructor/routing. Do not fabricate
    # it or import adapter evaluators into Core. I0 owns these two pass-throughs.
    student_shared = {}
    if student_pack is not None:
        from inspect import signature
        if {'student_pack', 'student_turn_verifier'} <= set(signature(CoreServer).parameters):
            student_shared = {'student_pack': student_pack,
                              'student_turn_verifier': StudentCreateIntentVerifier(auth)}
    core=CoreServer(config['core']['db'],config['core']['blobs'],config['core']['socket'],
        host_socket_path=config['core']['host_socket'],service_scopes=scopes,release_factory=factory,
        mail_bindings=mail_bindings,memory_bindings=memory_bindings,**gateway,**student_shared,**material)
    try:
        from assisthub_core.skills_release.runtime import refresh_visibility
        refresh_visibility(core.store,core.services.release,config['owner'])
        from .core_port import MoodleCorePort
        moodle = MoodleCorePort(core, owner=auth.owner) if config.get('moodle_gateway') is not None else None
        student = None
        if student_pack is not None:
            from .service import StudentHostAssembly
            student = StudentHostAssembly(core.store, student_pack,
                host_socket=config['core']['host_socket'], verifier=auth, moodle_port=moodle)
        inputs=None
        if 'student_inputs_file' in config:
            from .service import StudentInputConsumer
            from assisthub_core.core_protocol import CoreClient
            inputs=StudentInputConsumer(core.store,bindings_loader=lambda:load_student_input_bindings(config),
                verifier=auth,client=CoreClient(config['core']['host_socket']))
        broker=SchoolBroker(core.store,auth,provider_env=provider_env,spool_dir=config['usage_spool'],release=core.services.release,moodle=moodle,student=student,student_inputs=inputs,
            material_host_socket=config['core']['host_socket'] if material_enabled else None)
        ipc=BrokerServer(config['broker_socket'],broker,school_uid=school.pw_uid)
        return core,ipc
    except BaseException:
        close_unstarted_core(core);raise


def main(argv=None):
    parser=argparse.ArgumentParser();parser.add_argument('--config',required=True);args=parser.parse_args(argv)
    try:
        path=Path(args.config)
        if path.is_symlink() or path.stat().st_uid!=os.geteuid() or path.stat().st_mode & 0o077:
            raise ValueError('private_core_runtime_config_required')
        config=json.loads(path.read_text())
        validate_student_pack(config.get('student_pack'),
                              moodle_gateway=config.get('moodle_gateway'))
        # CLI must reject bad mail config before reading provider credentials.
        # build_runtime repeats the guard for callers that bypass this CLI.
        load_runtime_mail_bindings(config)
        load_runtime_memory_bindings(config)
        load_student_input_bindings(config)
        provider_path=Path(config['provider_env_file'])
        if provider_path.is_symlink() or provider_path.stat().st_uid!=os.geteuid() or provider_path.stat().st_mode & 0o077:
            raise ValueError('private_provider_env_required')
        provider,valid=_env(provider_path.read_text())
        if not valid:raise ValueError('provider_env_invalid')
        core,ipc=build_runtime(config,provider_env=provider)
    except Exception as exc:
        # Never print arbitrary exception text, provider values or config contents.
        codes = NativeDiscoveryEnvironmentError.CODES | {
            'selected_release_source_mismatch', 'distinct_school_user_required',
            'private_core_runtime_config_required', 'private_provider_env_required',
            'provider_env_invalid', 'private_turn_key_required', 'turn_key_must_be_32_raw_bytes',
            'turn_key_ancestry_unsafe', 'trusted_scenario_executable_required',
            'untrusted_scenario_executable', 'scenario_executable_unavailable',
            'scenario_usage_replay_pending',
            'mail_bindings_path_must_be_absolute', 'mail_bindings_need_distinct_host_socket',
            'memory_bindings_need_distinct_host_socket',
        }
        code = str(exc) if str(exc) in codes else 'runtime_setup_unavailable'
        __import__('sys').stderr.write(
            f'school Core runtime configuration/setup unavailable: {type(exc).__name__} {code}\n')
        return 78
    stopped=threading.Event()
    for sig in (signal.SIGTERM,signal.SIGINT):signal.signal(sig,lambda *_:stopped.set())
    started=False
    try:
        core.start();started=True;ipc.start()
        from adapters.intelligence.usage import UsageSink
        UsageSink(core.store.record_usage,config['usage_spool']).replay()
        # Root-installed systemd ExecStartPost grants the one broker socket ACL.
        stopped.wait()
    finally:
        # Non-daemon handlers must finish usage/late-commit fencing BEFORE Store.close.
        ipc.stop()
        if started:core.stop()
        else:close_unstarted_core(core)
    return 0

if __name__=='__main__':raise SystemExit(main())
