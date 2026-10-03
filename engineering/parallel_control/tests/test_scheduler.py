"""Behavioral P5 checks using frozen P1 views and a real temporary SQLite Store."""
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
import tempfile
import unittest

from engineering.parallel_control.authority import Authority, PrincipalBinding, RepoBinding
from engineering.parallel_control.contracts import (
    Attempt, ClaimRecord, ClaimTask, ControlRequest, RegisterTask, ResourceClaim,
    StateView, TaskRecord, TaskSpec, Transition,
)
from engineering.parallel_control.scheduler import CapacityPolicy, ClockSample, choose_ready
from engineering.parallel_control.store import Store


def task(tid, state='READY', **kwargs):
    return TaskRecord(spec=TaskSpec(task_id=tid, repo_id='r', goal='synthetic task',
                                  acceptance_refs=(), base_sha='base', **kwargs), state=state)


class SchedulerTests(unittest.TestCase):
    def view(self, tasks, **kwargs):
        return StateView(repo_id='r', revision=7, controller_epoch=2,
                         tasks=tuple(tasks), **kwargs)

    def policy(self, tasks, **kwargs):
        defaults = dict(controller_epoch=2,
                        authorized_task_ids=tuple(t.spec.task_id for t in tasks),
                        ready_since=tuple((t.spec.task_id, 2000.) for t in tasks))
        defaults.update(kwargs)
        return CapacityPolicy(**defaults)

    def selected(self, view, policy=None, now=2000.):
        return [p.task_id for p in choose_ready(view, policy or self.policy(view.tasks),
                                              ClockSample(monotonic=now))]

    def test_ready_not_wave_barrier(self):
        # Milestone names are only IDs; an unrelated in-flight package is no barrier.
        tasks = (task('wave-b-upstream', 'ACCEPTED'), task('wave-b-unfinished', 'RUNNING'),
                 task('wave-c-ready', dependencies=('wave-b-upstream',)),
                 task('wave-c-wait', dependencies=('wave-b-unfinished',)))
        view = self.view(tasks, attempts=(Attempt(attempt_id='a', task_id='wave-b-unfinished',
                                                  generation=1, state='RUNNING'),))
        self.assertEqual(self.selected(view), ['wave-c-ready'])

    def test_backpressure(self):
        pending = tuple(task('pending-' + str(i), 'INTEGRATION_READY') for i in range(3))
        tasks = pending + (task('feature'), task('fix', priority_class='critical_repair'),
                           task('test', lane='test'), task('inflight', 'RUNNING'))
        attempt = Attempt(attempt_id='active', task_id='inflight', generation=1, state='RUNNING')
        view = self.view(tasks, attempts=(attempt,))
        before = view
        self.assertEqual(self.selected(view), ['fix', 'test'])
        self.assertEqual(view, before)
        self.assertEqual(view.attempts, (attempt,))
        self.assertEqual(self.selected(view, replace(self.policy(tasks), workers=2)), ['fix'])
        below = replace(view, tasks=tasks[1:])
        self.assertEqual(self.selected(below), ['fix', 'feature'])

    def test_fairness(self):
        tasks = (task('short'), task('long'), task('no-auth', auth_refs=('self-claimed',)),
                 task('not-ready', 'PLANNED'), task('missing-dependency', dependencies=('absent',)))
        policy = self.policy(tasks, workers=1, authorized_task_ids=('short', 'long', 'missing-dependency'),
                             ready_since=(('short', 2000.), ('long', 100.), ('no-auth', 0.),
                                          ('not-ready', 0.), ('missing-dependency', 0.)))
        for arrived in (2000., 2001., 2100.):
            with self.subTest(arrived=arrived):
                self.assertEqual(self.selected(self.view(tasks), policy, arrived), ['long'])

    def test_priority_and_deterministic_tie_break(self):
        tasks = (task('z'), task('a'), task('old'), task('unlock', priority_class='unlock'))
        policy = self.policy(tasks, ready_since=(('z', 1950.), ('a', 1950.),
                                                ('old', 100.), ('unlock', 2000.)))
        self.assertEqual(self.selected(self.view(tasks), policy), ['unlock', 'old', 'a'])
        self.assertEqual(self.selected(self.view(tuple(reversed(tasks))), policy), ['unlock', 'old', 'a'])

    def test_epoch_authorization_and_known_ready_time(self):
        tasks = (task('eligible'), task('unobserved'), task('future'), task('other-repo'))
        tasks = tasks[:-1] + (replace(tasks[-1], spec=replace(tasks[-1].spec, repo_id='other')),)
        policy = self.policy(tasks, ready_since=(('eligible', 100.), ('future', 2001.), ('other-repo', 0.)))
        view = self.view(tasks)
        self.assertEqual(self.selected(view, policy), ['eligible'])
        self.assertEqual(self.selected(view, replace(policy, controller_epoch=1)), [])
        self.assertEqual(self.selected(view, replace(policy, authorized_task_ids=())), [])
        proposals = choose_ready(view, policy, ClockSample(monotonic=2000.))
        self.assertEqual(len(proposals), 1)
        proposal = proposals[0]
        self.assertEqual((proposal.repo_id, proposal.expected_revision, proposal.controller_epoch,
                          proposal.lane), ('r', 7, 2, 'ordinary'))
        with self.assertRaises(FrozenInstanceError):
            proposal.task_id = 'tampered'

    def test_dependency_versions(self):
        tasks = (task('dep', 'ACCEPTED'), task('match', dependency_versions=(('dep', 'base'),)),
                 task('stale', dependency_versions=(('dep', 'old'),)),
                 task('unknown', dependency_versions=(('absent', 'base'),)))
        self.assertEqual(self.selected(self.view(tasks)), ['match'])

    def test_resource_conflicts_and_proposal_reservations(self):
        held = ClaimRecord(repo_id='r', owner_ref='old',
                           claim=ResourceClaim(resource_id='path:src', mode='exclusive', scope='r'))
        tasks = (task('blocked', write_set=('src/file.py',)), task('a', write_set=('free',)),
                 task('b', read_set=('free/child',)), task('c', write_set=('src2',)))
        self.assertEqual(self.selected(self.view(tasks, claims=(held,))), ['a', 'c'])
        tasks = (task('a', read_set=('shared',)), task('b', read_set=('shared/child',)))
        self.assertEqual(self.selected(self.view(tasks)), ['a', 'b'])
        held = ClaimRecord(repo_id='r', owner_ref='op',
                           claim=ResourceClaim(resource_id='svc-a', mode='exclusive', scope='host'))
        tasks = (task('busy', resource_claims=(ResourceClaim(resource_id='svc-b', mode='exclusive',
                                                           scope='host'),)), task('free'))
        self.assertEqual(self.selected(self.view(tasks, claims=(held,))), ['free'])

    def test_attempt_counts_and_integration_reservation(self):
        for state in ('RESERVED', 'STARTING', 'RUNNING', 'UNKNOWN', 'CANCEL_REQUESTED'):
            with self.subTest(state=state):
                tasks = tuple(task('active-' + str(i), 'RUNNING') for i in range(3))
                attempts = tuple(Attempt(attempt_id='a' + str(i), task_id=t.spec.task_id,
                                         generation=1, state=state) for i, t in enumerate(tasks))
                view = self.view(tasks + (task('feature'), task('i0', lane='integration')),
                                 attempts=attempts)
                self.assertEqual(self.selected(view), ['i0'])
        tasks = (task('old', 'RUNNING'), task('feature'), task('i0', lane='integration'))
        attempt = Attempt(attempt_id='a', task_id='old', generation=1, state='EXITED')
        held = ClaimRecord(repo_id='r', owner_ref='a',
                           claim=ResourceClaim(resource_id='path:old', mode='exclusive', scope='r'))
        view = self.view(tasks, attempts=(attempt,), claims=(held,))
        self.assertEqual(self.selected(view, replace(self.policy(tasks), workers=1)), ['i0'])
        self.assertEqual(self.selected(replace(view, claims=()), replace(self.policy(tasks), workers=1)),
                         ['feature', 'i0'])
        tasks = (task('old', 'RUNNING', lane='integration'), task('feature'), task('i0', lane='integration'))
        view = self.view(tasks, attempts=(replace(attempt, state='RUNNING'),))
        self.assertEqual(self.selected(view), ['feature'])

    def test_store_snapshot_cross_boundary(self):
        with tempfile.TemporaryDirectory(prefix='p5-store-') as root:
            root = Path(root)
            repo = root / 'repo'
            repo.mkdir()
            authority = Authority(repos=(RepoBinding(repo_id='r', root=repo),), principals=(
                PrincipalBinding(principal_ref='c0', role='C0', repo_id='r'),
                PrincipalBinding(principal_ref='worker', role='WORKER', repo_id='r'),))
            context = authority.bootstrap('c0', controller_epoch=2)
            store = Store(root / 'state', authority)
            try:
                counter = 0

                def dispatch(action, payload, revision=None):
                    nonlocal counter
                    counter += 1
                    return store.dispatch(ControlRequest(request_id=str(counter),
                        expected_revision=store.snapshot('r').revision if revision is None else revision,
                        action=action, payload=payload), context)

                for record in (task('a', write_set=('shared',)), task('b', write_set=('shared/file',)),
                               task('waiting', dependencies=('a',))):
                    self.assertEqual(dispatch('register_task', RegisterTask(task=record.spec)).status, 'ok')
                    self.assertEqual(dispatch('transition', Transition(entity_kind='task',
                        entity_id=record.spec.task_id, state='READY')).status, 'ok')
                snapshot = store.snapshot('r')
                proposals = choose_ready(snapshot, self.policy(snapshot.tasks), ClockSample(monotonic=2000.))
                self.assertEqual([p.task_id for p in proposals], ['a'])
                self.assertEqual(store.snapshot('r'), snapshot, 'choosing never mutates SQLite')
                proposal = proposals[0]
                claim = ClaimTask(task_id=proposal.task_id, runner_ref='worker')
                self.assertEqual(dispatch('claim', claim, proposal.expected_revision).status, 'ok')
                self.assertEqual(dispatch('claim', claim, proposal.expected_revision).status, 'stale')
                after = store.snapshot('r')
                self.assertEqual(len(after.attempts), 1)
                self.assertEqual(self.selected(after), [])
            finally:
                store.close()


if __name__ == '__main__':
    unittest.main()
