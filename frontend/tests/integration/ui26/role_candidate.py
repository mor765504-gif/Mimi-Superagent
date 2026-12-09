"""Trusted ISOLATED test seats; real U15 reader, P1 authority/store/socket.

These names, permissions and role availability are synthetic host test inputs,
never a user registry or evidence of production role availability. The one
executable model is the launcher's explicitly selected model, unchanged.
"""
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import threading

SEAT_A = 'i0-test-seat-a'
SEAT_B = 'i0-test-seat-b'
UNSUPPORTED = 'i0-test-seat-unsupported'
SOURCE_ID = 'I0_TRUSTED_ISOLATED_SYNTHETIC_REGISTRY'


class RoleCandidate:
    def __init__(self, state, model, principal):
        from adapters.capability_contracts.models import EngineeringRole
        from engineering.parallel_control.authority import Authority, PrincipalBinding, RepoBinding, Grant
        from engineering.parallel_control.contracts import ResourceClaim
        from engineering.parallel_control.store import Store
        from engineering.parallel_control.service import ControlClient, ControlService
        from engineering.parallel_control.effects import P1EffectAdapter
        from engineering.parallel_control.ui26_dispatch import ControlDispatch
        state = Path(state)
        self.path = state / 'isolated-test-seats.json'
        seats = [dict(id=sid, name='ISOLATED TEST ' + sid, layer='support', status='active', parent=None,
                      model=model if sid != UNSUPPORTED else 'UNSUPPORTED_TEST_MODEL',
                      permissions={'synthetic_test_only': True}, entry='U01 native Session API',
                      memory='isolated', spawn=False, budget='4096 tokens / 4 iterations')
                 for sid in (SEAT_A, SEAT_B, UNSUPPORTED)]
        self.path.write_text(json.dumps(dict(synthetic_test_only=True, seats=seats)))
        self.path.chmod(0o600)
        self.registry = dict(registry_path=self.path, source_kind='registry', source_id=SOURCE_ID,
                             registry_readers=[principal])
        verified = datetime.now(timezone.utc).isoformat()
        self.roles = [EngineeringRole('i0-test-role-' + suffix, model, None, True, verified)
                      for suffix in ('a', 'b')]
        # Deliberately unavailable: never resolve an unsupported model to the
        # selected model or contact a different provider.
        self.roles.append(EngineeringRole('i0-test-role-unsupported', 'UNSUPPORTED_TEST_MODEL', None, False, verified))
        resources = tuple(ResourceClaim(resource_id='seat:' + sid, mode='exclusive', scope='isolated/ui26')
                          for sid in (SEAT_A, SEAT_B, UNSUPPORTED))
        self.authority = Authority(repos=(RepoBinding(repo_id='i0-isolated', root=state, resources=resources),),
            principals=(PrincipalBinding(principal_ref='i0-test-controller', role='C0', repo_id='i0-isolated'),
                        PrincipalBinding(principal_ref='i0-test-executor', role='EXECUTOR', repo_id='i0-isolated', grant_ref='i0-test-executor')),
            grants=(Grant(grant_ref='i0-test-executor', principal_ref='i0-test-executor', repo_id='i0-isolated',
                          actions=('settle_operation', 'release_resources'), resource_ids=tuple(r.resource_id for r in resources)),))
        # Capture THIS controller binding before opening persisted state. Never
        # adopt a newer epoch discovered there or through a dispatch context.
        self._controller = self.authority.bootstrap('i0-test-controller')
        self._lease_stop = threading.Event()
        self._lease_thread = None
        self.lease_failure = None
        self.control = None
        self._closed = False
        self.store = Store(state / 'p1', self.authority)
        try:
            interval = self._renew_controller_lease()
            self.control = ControlService(self.store, self.store.root / 'control.sock', self.authority).start()
            self.client = ControlClient(self.control.socket_path, self.authority.bind_channel('i0-test-executor'))
            self.dispatcher = ControlDispatch(P1EffectAdapter(self.authority, self.client, 'i0-isolated', 'i0-test-executor'),
                {principal: 'i0-test-controller'}, {sid: dict(target_ref='seat:' + sid) for sid in (SEAT_A, SEAT_B, UNSUPPORTED)})
            self._lease_thread = threading.Thread(target=self._maintain_controller_lease, args=(interval,),
                name='i0-test-controller-lease', daemon=True)
            self._lease_thread.start()
        except BaseException:
            self.close()
            raise

    def _renew_controller_lease(self):
        ctx = self._controller
        state = self.store.handoff_state(ctx.repo_id)
        if ((state.principal_ref, state.view.controller_epoch) != (ctx.principal_ref, ctx.controller_epoch)
                or not state.new_writes_allowed):
            raise RuntimeError('isolated controller ownership lost or writes stopped')
        result = self.store.renew_controller_lease(ctx.repo_id, ctx.principal_ref, ctx.controller_epoch,
            host_authority=self.authority)
        if result.status != 'ok':
            raise RuntimeError('P1 ' + result.status + ': ' + str(result.reason))
        return self.store.lease(ctx.repo_id).renew_after_seconds

    def _maintain_controller_lease(self, interval):
        # Host lifecycle only: no model polling or executor channel upgrade.
        while not self._lease_stop.wait(interval):
            try:
                interval = self._renew_controller_lease()
            except Exception as error:
                self.lease_failure = str(error)
                ctx = self._controller
                try:
                    self.store.stop_controller_writes(ctx.repo_id, ctx.principal_ref, ctx.controller_epoch,
                        host_authority=self.authority)
                except Exception as stop_error:
                    logging.getLogger(__name__).error('Isolated controller write stop failed: %s', type(stop_error).__name__)
                logging.getLogger(__name__).error('Isolated controller lease maintenance stopped: %s', self.lease_failure)
                return

    def _stop_lease_maintenance(self):
        self._lease_stop.set()
        if self._lease_thread is not None and self._lease_thread.ident is not None:
            self._lease_thread.join(timeout=5)
            if self._lease_thread.is_alive():
                raise RuntimeError('isolated controller lease maintenance failed to stop')

    def target_config(self):
        return dict(roles=lambda: self.roles, dispatcher=self.dispatcher,
                    seat_bindings={sid: dict(role_id='i0-test-role-' + suffix)
                                   for sid, suffix in ((SEAT_A, 'a'), (SEAT_B, 'b'), (UNSUPPORTED, 'unsupported'))})

    def close(self):
        if self._closed:
            return
        self._stop_lease_maintenance()
        ctx = self._controller
        try:
            self.store.stop_controller_writes(ctx.repo_id, ctx.principal_ref, ctx.controller_epoch,
                host_authority=self.authority)
        finally:
            if self.control is not None:
                self.control.close()
            self.store.close()
            self._closed = True
