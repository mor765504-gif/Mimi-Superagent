"""One canary's native usage journal; the existing account is sole authority.

No independent reservation decision is made in the local MM journal. Its rows
are explicit source records for the same attempt, copied only AFTER the account
operation succeeds. A partial failure consumes the account reservation/claim.
"""
from copy import deepcopy
from pathlib import Path

from adapters.multimodal import production as p


class AccountUsageMirror:
    def __init__(self, account, mm):
        if account.state.root == mm.guard.root:
            raise ValueError('account_must_remain_separate_from_test_mm')
        self.account, self.mm = account, mm
        self.journal = p.MonthlyBudget(mm.guard.root, recovery_guard=mm.guard)

    def _mirror(self, attempt_id):
        source = self.account.snapshot()
        p.MonthlyBudget.validate_state(source)
        row = deepcopy(source['attempts'][attempt_id])
        with self.journal.state.transaction(p.MonthlyBudget.empty) as target:
            p.MonthlyBudget.validate_state(target)
            old = target['attempts'].get(attempt_id)
            if old and any(old.get(k) != row.get(k) for k in ('identity', 'ref', 'month')):
                raise ValueError('mirror_source_changed')
            target['attempts'][attempt_id] = row
            if attempt_id in source['usage']:
                target['usage'][attempt_id] = deepcopy(source['usage'][attempt_id])
            # This is a journal of this isolated host's attempts, never a copy
            # of the account ledger or an extra capacity/authorization decision.
            totals = {}
            for item in target['attempts'].values():
                bucket = totals.setdefault(item['month'], dict(requests=0, audio_ms=0))
                bucket['requests'] += 1
                bucket['audio_ms'] += item['identity'][2]
            target['months'] = totals
            p.MonthlyBudget.validate_state(target)

    def reserve(self, **kwargs):
        ref = self.account.reserve(**kwargs)
        self._mirror(kwargs['attempt_id'])
        return ref

    reserve_audio = reserve

    def claim_dispatch(self, attempt_id):
        self.account.claim_dispatch(attempt_id)
        self.mm.guard.require_dispatch(attempt_id)
        self._mirror(attempt_id)

    def record_once(self, attempt_id, record):
        ref = self.account.record_once(attempt_id, record)
        self._mirror(attempt_id)
        return ref

    def block_quota(self):
        self.account.block_quota()


class _ExistingMonthlyBudget(p.MonthlyBudget):
    @staticmethod
    def empty():
        # State evaluates this default under its existing file lock. Even a
        # removal between the precheck and lock acquisition cannot reset quota.
        raise ValueError('existing_account_ledger_required')


class ExistingAccount:
    """Require the existing canonical file on every access; never bootstrap it.

    Managed roots need the existing owner's invocation/lifecycle port. The CLI
    deliberately provides no way to manufacture that port or initialize it.
    """
    def __init__(self, root, *, owner_budget=None):
        self.root = p.private_root(Path(root))
        if owner_budget is not None and owner_budget.state.root != self.root:
            raise ValueError('account_owner_root_mismatch')
        guard = getattr(owner_budget.state, 'guard', None) if owner_budget is not None else None
        self.budget = _ExistingMonthlyBudget(self.root, recovery_guard=guard,
            clock=owner_budget.clock if owner_budget is not None else None)
        self.state = self.budget.state
        self._check()

    def _check(self):
        p.private_root(self.root)
        if not (self.root/'budget.json').is_file() or (self.root/'budget.json').is_symlink():
            raise ValueError('existing_account_ledger_required')
        marker = self.root/'mm-domain.json'
        if marker.exists() or marker.is_symlink():
            if not isinstance(self.state, p._MMState):
                raise ValueError('existing_managed_account_owner_port_required')
            if self.state.guard.root != self.root:
                raise ValueError('account_owner_root_mismatch')
        p.MonthlyBudget.validate_state(self.budget.snapshot())

    def reserve(self, **kwargs):
        self._check()
        return self.budget.reserve(**kwargs)

    reserve_audio = reserve

    def claim_dispatch(self, attempt_id):
        self._check()
        return self.budget.claim_dispatch(attempt_id)

    def record_once(self, attempt_id, record):
        self._check()
        return self.budget.record_once(attempt_id, record)

    def block_quota(self):
        self._check()
        return self.budget.block_quota()

    def snapshot(self):
        self._check()
        return self.budget.snapshot()


def totals(account):
    """Only account totals; never include old attempts, usage, or private rows."""
    state = account.snapshot()
    from datetime import datetime
    from zoneinfo import ZoneInfo
    month = datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y-%m')
    return dict(month=month, totals=deepcopy(state['months'].get(month, dict(requests=0, audio_ms=0))),
                quota_blocked=state['quota_blocked'])
