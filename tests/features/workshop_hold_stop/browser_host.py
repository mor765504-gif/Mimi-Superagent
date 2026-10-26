"""Actual I0 shell + U17 overlay, real temp P1 host and harmless worker.
No private stores, fixture responses, remote services or shared-file writes.
"""
from pathlib import Path
import shutil
import signal
import threading
import sys
from dataclasses import replace

from test_control import WorkshopTests, I0, ROOT
from engineering.parallel_control.contracts import TaskSpec, RegisterTask, Transition, ClaimTask
from server.app import create_server


def main():
    harness = WorkshopTests()
    harness.setUp()
    server = None
    try:
        # Browser startup/screenshot collection must not outlive the subject.
        # Cleanup always cancels this owned harmless process.
        harness.binding = replace(harness.binding, argv=(sys.executable, '-c', 'import time; time.sleep(300)'))
        harness.supervisor.bindings[harness.binding.runner_ref] = harness.binding
        if '--unknown' in sys.argv:
            # Actual P1 admission/uncertainty without launching any subprocess.
            # This checks current UI/read boundaries, not real process stopping.
            claimed = harness.request('claim', ClaimTask(task_id='task', runner_ref='worker'))
            aid = claimed.data['attempt_id']
            harness.request('transition', Transition(entity_kind='attempt', entity_id=aid, state='STARTING'))
            harness.request('transition', Transition(entity_kind='attempt', entity_id=aid, state='UNKNOWN'))
        else:
            harness.launch()
        harness.request('register_task', RegisterTask(task=TaskSpec(task_id='ready-task', repo_id='r',
            goal='准备好后先放着', acceptance_refs=('gate',), base_sha='test', write_set=('other',))))
        harness.request('transition', Transition(entity_kind='task', entity_id='ready-task', state='READY'))
        overlay = harness.root / 'browser'; overlay.mkdir()
        # Copy the direct shell producer only into this isolated temporary host;
        # the registry below is test-only and never written into I0 or lab roots.
        shutil.copytree(I0 / 'web', overlay / 'web')
        shutil.copytree(ROOT / 'web/features/workshop_hold_stop', overlay / 'web/features/workshop_hold_stop', dirs_exist_ok=True)
        shutil.copytree(ROOT / 'web/shared/workshop', overlay / 'web/shared/workshop', dirs_exist_ok=True)
        index = (I0 / 'index.html').read_text().replace('id="app"', 'id="app" data-workshop-repo-id="r"')
        (overlay / 'index.html').write_text(index)
        (overlay / 'web/shell/feature-registry.generated.js').write_text(
            "export const featureEntries = [{id:'workshop_hold_stop',owner:'U17',load:()=>import('../features/workshop_hold_stop/feature.js')}];\n")
        harness.app.root = overlay
        harness.app.features = ['workshop_hold_stop']
        server = create_server(harness.app, 18470)
        def stop(*_):
            threading.Thread(target=server.shutdown, daemon=True).start()
        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        print('U17 isolated real application ready http://127.0.0.1:18470', flush=True)
        server.serve_forever()
    finally:
        if server is not None: server.server_close()
        harness.doCleanups()


if __name__ == '__main__':
    main()
