"""Explicit process-boundary fixture; real companion, Store, AF_UNIX and requests.

Does NOT establish that the native guardian can inspect/stop a real process.
The unchanged real-process suite is test_redo.py, run by C0 on a permitted host.
"""
import json
from pathlib import Path

from test_redo import RedoTests
from engineering.parallel_control.contracts import ProcessRef, to_wire
from engineering.parallel_control.runners import ProcessObservation, CancelReceipt
from engineering.parallel_control.supervisor import Supervisor, StartUnknown, _write, _read


class ProcessFixture(Supervisor):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.processes = {}
        self.terminals = {}

    def _launch(self, attempt_id, path, record, created):
        if attempt_id not in self.processes:
            if not created:
                raise StartUnknown(record['start_token'])
            process = ProcessRef(start_token=record['start_token'], pid=900000+len(self.processes),
                                 start_identity='fixture', boot_identity=self.boot,
                                 runner_ref=record['binding']['runner_ref'])
            self.processes[attempt_id] = process
            _write(path / 'running.json', {'process_ref': to_wire(process)})
        return self.processes[attempt_id]

    def terminal(self, aid, state):
        path = self.root / aid / 'terminal.json'
        _write(path, {'evidence_level': 'fixture', 'state': state})
        self.terminals[aid] = ProcessObservation(process_ref=self.processes[aid], state=state,
            exit_code=0 if state == 'EXITED' else -15, result_refs=(str(path), 'fixture-output'))
        return self.terminals[aid]

    def reconcile(self, aid):
        if aid in self.terminals:
            return self.terminals[aid]
        process = self.processes.get(aid)
        if process is None:
            return ProcessObservation(process_ref=None, state='UNKNOWN')
        if (next(iter(self.bindings.values())).cwd / (str(process.pid) + '.exit')).exists():
            return self.terminal(aid, 'EXITED')
        return ProcessObservation(process_ref=process, state='RUNNING')

    def inspect(self, process):
        aid = next(a for a,p in self.processes.items() if p == process)
        return self.reconcile(aid)

    def cancel(self, process, grant):
        aid = next(a for a,p in self.processes.items() if p == process)
        self.terminal(aid, 'CANCELLED')
        return CancelReceipt(process_ref=process, state='CANCELLED', confirmed=True)


class FixtureRedoTests(RedoTests):
    supervisor_type = ProcessFixture


# Avoid discovering the imported real-process class in this fixture-only command.
del RedoTests
