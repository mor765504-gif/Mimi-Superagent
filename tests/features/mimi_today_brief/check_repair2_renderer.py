"""Local real-Core -> adapter -> existing renderer smoke; no browser or network."""
import json
import subprocess
from test_adapter import CoreCase, ROOT, NOW, IDENTITY
from test_repair2 import CoreOutageTest
from server.features.mimi_today_brief.adapter import BoundCoreTools
from assisthub_core.tools.registry import ToolContext


def render(model):
    script = """
import {todayHTML} from './web/features/mimi_today_brief/view.js';
let input=''; for await (const chunk of process.stdin) input+=chunk;
process.stdout.write(todayHTML(JSON.parse(input)));
"""
    result = subprocess.run(['node', '--input-type=module', '-e', script], cwd=ROOT,
                            input=json.dumps(model), text=True, capture_output=True)
    if result.returncode:
        raise RuntimeError(result.stderr)
    return result.stdout


def broken_reader():
    raise OSError('isolated unreadable snapshot')


fixture = CoreOutageTest()
adapter = fixture.adapter(BoundCoreTools({('test-owner', 'test-profile'): ToolContext(
    broken_reader, {}, now=lambda: NOW)}))
model = adapter.today(IDENTITY)
fixture.assert_outage(model, 'canonical_snapshot_unavailable', NOW.isoformat())
html = render(model)
assert html.count('canonical_snapshot_unavailable') == 3, html
assert html.count('unavailable · 来源 ' + NOW.isoformat()) == 3, html
assert '2 条新内容' in html
assert 'today-schedule' in html and 'today-refresh' in html
print('PASS: real registry outage -> adapter -> actual renderer retains error/time and independent Feed/control state')

case = CoreCase()
case.setUp()
try:
    retired = case.store.command('record_task', {
        'title': 'Retired Moodle assignment', 'origin': 'moodle', 'due': '2026-10-26'}, NOW)['task']
    retained = case.store.command('record_task', {
        'title': 'Manual Moodle follow-up', 'origin': 'manual', 'due': '2026-10-26'}, NOW)['task']
    html = render(case.adapter.today(IDENTITY))
    assert retired['task_id'] not in html
    assert retained['task_id'] in html and 'Manual Moodle follow-up' in html
    print('PASS: real Core mixed-origin rows -> adapter -> actual renderer excludes retired row and retains manual Moodle title')
finally:
    case.tearDown()
