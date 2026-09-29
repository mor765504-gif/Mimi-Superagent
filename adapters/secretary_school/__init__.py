"""Explicitly authorized local book learning; no ambient model/network clients."""


def make_execution_port(*, task_kind='book_note', **kwargs):
    if task_kind not in ('book_note', 'skill_draft'):
        raise ValueError('unsupported_school_task')
    from adapters.intelligence.ports import make_port
    return make_port(task_kind, **kwargs)
