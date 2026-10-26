"""Trusted ISOLATED test seats; real U15 reader, P1 authority/store/socket.

These names, permissions and role availability are synthetic host test inputs,
never a user registry or evidence of production role availability. The one
executable model is the launcher's explicitly selected model, unchanged.
"""
from datetime import datetime, timezone
import json
from pathlib import Path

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
        self.authority.bootstrap('i0-test-controller')
        self.store = Store(state / 'p1', self.authority)
        self.control = ControlService(self.store, self.store.root / 'control.sock', self.authority).start()
        self.client = ControlClient(self.control.socket_path, self.authority.bind_channel('i0-test-executor'))
        self.dispatcher = ControlDispatch(P1EffectAdapter(self.authority, self.client, 'i0-isolated', 'i0-test-executor'),
            {principal: 'i0-test-controller'}, {sid: dict(target_ref='seat:' + sid) for sid in (SEAT_A, SEAT_B, UNSUPPORTED)})

    def target_config(self):
        return dict(roles=lambda: self.roles, dispatcher=self.dispatcher,
                    seat_bindings={sid: dict(role_id='i0-test-role-' + suffix)
                                   for sid, suffix in ((SEAT_A, 'a'), (SEAT_B, 'b'), (UNSUPPORTED, 'unsupported'))})

    def close(self):
        self.control.close()
        self.store.close()
