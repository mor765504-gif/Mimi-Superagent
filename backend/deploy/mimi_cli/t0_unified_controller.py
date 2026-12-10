"""Compose the existing T0 planner and the continuous runtime on one Store."""

from dataclasses import replace
import json
import os
import stat
from types import ModuleType

from engineering.parallel_control.convergence_loop import ContinuousConvergenceController
from engineering.parallel_control.service import ConvergenceDriver
from engineering.parallel_control.t0_unified_controller import T0UnifiedController


class ContinuousT0Controller(T0UnifiedController):
    """Host-selectable Workshop controller for a frozen convergence denominator."""

    def __init__(self, *, convergence: ConvergenceDriver, **bindings):
        super().__init__(**bindings)
        loop = convergence.controller
        if (loop.store is not self.store or loop.authority is not self.authority
                or loop.repo_id != self.repo_id or loop.controller_principal != self.controller_principal):
            raise ValueError('convergence must share the T0 Store, Authority and controller')
        self.convergence = convergence

    def _validate_plan(self, result):
        plan = json.loads(result['last_message'])
        existing = {task.spec.task_id for task in self.store.snapshot(self.repo_id).tasks}
        task_ids = set()
        for task in plan['tasks']:
            task_id = task['task_id'].strip()
            if task_id in existing or task_id in task_ids:
                raise ValueError('mandate tasks must have unique, unused IDs')
            self.convergence.validate_target(self.repo_id, task_id, task['acceptance_refs'])
            task_ids.add(task_id)
        if not task_ids:
            raise ValueError('mandate must include a mapped task')
        return result

    def _commit_request(self, request_id, action, payload, *, ctx=None):
        if action == 'register_task':
            self.convergence.validate_task(payload.task)
        return super()._commit_request(request_id, action, payload, ctx=ctx)

    def submit_engineering_goal(self, *, request_id, goal, **bindings):
        with self.convergence.lock, self._lock:
            self._ensure_active_lease()
            snapshot = self.store.snapshot(self.repo_id)
            tasks = [
                task.spec.task_id for task in snapshot.tasks
                if f't0:{request_id}' in task.spec.decision_refs
            ]
            if tasks:
                return {'status': 'MANDATE_ALREADY_RECORDED', 'request_id': request_id, 'task_ids': tasks}
            available = self.convergence.targets()
            for task in snapshot.tasks:
                available.pop(task.spec.task_id, None)
            if not available:
                raise ValueError('mandate has no unused mapped tasks')
            choices = json.dumps({task_id: sorted(refs) for task_id, refs in available.items()}, sort_keys=True)
            planner = self.runner_fn

            def plan(binding):
                prompt = (binding.argv[-1] + '\nUse only task IDs relevant to the goal from this host mapping. '
                          'For each selected task copy its exact acceptance_refs. '
                          f'Return an empty tasks list if the goal does not match any of them. Mapping: {choices}')
                return self._validate_plan(planner(replace(binding, argv=(*binding.argv[:-1], prompt))))

            self.runner_fn = plan
            try:
                result = super().submit_engineering_goal(request_id=request_id, goal=goal, **bindings)
            finally:
                self.runner_fn = planner
            self.convergence.start()
            return result


def bind_workshop_convergence(path, *, state_dir, repo_id, workspace):
    """Load trusted host code that returns the existing loop and its release callback.

    The binding supplies the authoritative Store/lease, frozen denominator,
    approved runners and independent verifier for this repository.
    """
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as source:
        info = os.fstat(source.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
            raise ValueError('private_owned_workshop_convergence_binding_required')
        binding = ModuleType('_mimi_workshop_convergence')
        binding.__file__ = str(path)
        exec(compile(source.read(), str(path), 'exec'), binding.__dict__)

    loop, release = binding.bind(state_dir=state_dir, repo_id=repo_id, workspace=workspace)
    try:
        if (not callable(release) or not isinstance(loop, ContinuousConvergenceController)
                or loop.repo_id != repo_id or loop.authority.repos[repo_id].root != workspace):
            raise ValueError('workshop_convergence_binding_mismatch')
        owner = loop.store.handoff_state(repo_id).principal_ref
        if owner != loop.controller_principal:
            raise ValueError('workshop_convergence_owner_mismatch')
        driver = ConvergenceDriver(loop)
        controller = ContinuousT0Controller(
            convergence=driver, state_root=loop.store.root, repo_id=repo_id, repo_root=workspace,
            authority=loop.authority, store=loop.store, controller_principal=owner,
            worker_principal=loop.worker_principal, reviewer_principal=loop.reviewer_principal,
        )
    except BaseException:
        if callable(release):
            release()
        raise

    def close():
        driver.close()
        release()

    return controller, close
