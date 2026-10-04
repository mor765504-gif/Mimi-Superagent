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
    if Path(config['source_root']).resolve()!=Path(__file__).resolve().parents[2]:
        raise ValueError('selected_release_source_mismatch')
    school=pwd.getpwnam(config['school_user'])
    if school.pw_uid in (0,os.geteuid()):raise ValueError('distinct_school_user_required')
    auth=TurnVerifier(load_key(config['core_turn_key_file']),owner=config['owner'],chat=config['chat'])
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
    core=CoreServer(config['core']['db'],config['core']['blobs'],config['core']['socket'],
        host_socket_path=config['core']['host_socket'],service_scopes=scopes,release_factory=factory,**gateway)
    try:
        from assisthub_core.skills_release.runtime import refresh_visibility
        refresh_visibility(core.store,core.services.release,config['owner'])
        from .core_port import MoodleCorePort
        moodle = MoodleCorePort(core, owner=auth.owner) if config.get('moodle_gateway') is not None else None
        broker=SchoolBroker(core.store,auth,provider_env=provider_env,spool_dir=config['usage_spool'],release=core.services.release,moodle=moodle)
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
