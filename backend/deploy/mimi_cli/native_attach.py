"""Explicit private native Hermes process entry; no ambient identity defaults."""
import argparse
import importlib
import json
import os
from pathlib import Path
import stat
from assisthub_core.tools.authority import CoreAuthorityProxy
from deploy.mimi_cli import native_mcp_authority as native

class AttachedHosts:
    def __init__(self,config):
        self.handles={}; self.bindings={}; self.normal_turns=None
        try:
            for name,row in config['contexts'].items():
                proxy=CoreAuthorityProxy(row['socket'])
                reference=row['reference']
                # Validate the already registered held identity via actual Core IPC.
                proxy.proof(reference,'native-attach-validation')
                pairs={(server,operation):tuple(capability) for server,operation,capability in row['catalog']}
                self.handles[name]=native.install(proxy,lambda reference=reference:reference,pairs)
                self.bindings[name]=(proxy,reference)
        except Exception:
            self.close()
            native._current.set(None)
            raise
        # Loading a multi-host config does not choose a caller.
        native._current.set(None)
    def activate(self,held_context):
        return native.activate(self.handles[held_context])
    def bind_connection(self,held_context,connection,actual_connection_owner):
        """Called by trusted connection owner after actual SDK acquisition."""
        proxy,reference=self.bindings[held_context]
        snapshot=actual_connection_owner()
        if snapshot[0] is not connection.session or snapshot[1]!=reference:
            raise PermissionError('actual_connection_owner_mismatch')
        connection.session=native.BoundSession(connection.session,proxy,actual_connection_owner)
        return connection
    def install_normal_turns(self,**config):
        from .native_turn_entry import NormalTurns
        if self.normal_turns is not None:raise ValueError("normal_turns_already_installed")
        self.normal_turns=NormalTurns(self,**config).install()
        return self.normal_turns
    def close(self):
        if self.normal_turns is not None:self.normal_turns.close();self.normal_turns=None
        for handle in self.handles.values():native.uninstall(handle)
        self.handles.clear(); self.bindings.clear()

def attach(path, *, require_prepared=False):
    path=Path(path)
    info=path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.geteuid() or info.st_mode & 0o077:
        raise ValueError('private_native_binding_config_required')
    config=json.loads(path.read_text())
    if (require_prepared or 'normal_turns' in config) and not config.get('prepared_root'):
        raise ValueError('native_prepared_root_required')
    if config.get('prepared_root'):
        from .native_prepare import verify
        verify(config['prepared_root'])
    hosts=AttachedHosts(config)
    try:
        if 'normal_turns' in config:hosts.install_normal_turns(**config['normal_turns'])
        return hosts
    except Exception:
        hosts.close();raise

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--binding-config',required=True)
    route=parser.add_mutually_exclusive_group(required=True)
    route.add_argument('--entry',help='Existing trusted native entry module:function')
    route.add_argument('--gateway',action='store_true',help='Run the existing Hermes gateway main with normal turn adapters')
    args=parser.parse_args()
    hosts=attach(args.binding_config,require_prepared=True)
    try:
        if args.gateway:
            if hosts.normal_turns is None:raise ValueError('normal_turns_private_config_required')
            from gateway.run import main as gateway_main
            import sys
            sys.argv=['hermes-gateway']
            gateway_main()
        else:
            module,function=args.entry.split(':',1)
            getattr(importlib.import_module(module),function)(hosts)
    finally:hosts.close()

if __name__=='__main__':main()
