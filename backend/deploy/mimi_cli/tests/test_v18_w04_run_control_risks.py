"""V18 W04 run control queue persistence and terminal snapshot stream tests (H18, H19)."""
from __future__ import annotations

import json
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from deploy.mimi_cli.mimi_run_control import (
    RunControlError,
    RunController,
    SessionQueueManager,
)


def _parse_sse(raw_bytes: bytes) -> list[tuple[str, dict]]:
    text = raw_bytes.decode("utf-8")
    out = []
    for block in text.strip().split("\n\n"):
        if not block.strip():
            continue
        ev_name = None
        data_raw = ""
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_name = line[6:].strip()
            elif line.startswith("data:"):
                data_raw = line[5:].strip()
        out.append((ev_name, json.loads(data_raw)))
    return out


# ----------------------------------------------------------------------
# H18: SessionQueueManager durable persistence across cold restarts
# ----------------------------------------------------------------------


def test_h18_session_queue_manager_persists_queues_idempotency_and_reconcile_state(tmp_path: Path):
    state_dir = tmp_path / "rc_state"
    scope = ("alice", "default", "sess-1")

    qm1 = SessionQueueManager(state_dir=state_dir)
    item1, rep1 = qm1.enqueue(scope, session_id="sess-1", text="first", request_key="k1")
    item2, rep2 = qm1.enqueue(scope, session_id="sess-1", text="urgent", mode="interrupt", request_key="k2")
    assert rep1 is False and rep2 is False
    qm1.mark_waiting_reconcile(scope, previous_run_id="run-prev-1")

    state_file = state_dir / "session_queues.json"
    assert state_file.is_file()
    assert (state_file.stat().st_mode & 0o777) == 0o600

    # Cold restart over same state_dir
    qm2 = SessionQueueManager(state_dir=state_dir)
    listed = qm2.list_items(scope)
    assert [i["queue_id"] for i in listed] == [item2["queue_id"], item1["queue_id"]]
    assert qm2.get_reconcile_state(scope)["run_id"] == "run-prev-1"

    # Reconcile gate still blocks dispatch after cold restart!
    assert qm2.pop_next_for_dispatch(scope) is None

    # Idempotency replay & conflict survive cold restart!
    replayed, is_rep = qm2.enqueue(scope, session_id="sess-1", text="first", request_key="k1")
    assert is_rep is True and replayed["queue_id"] == item1["queue_id"]
    with pytest.raises(RunControlError) as exc_conf:
        qm2.enqueue(scope, session_id="sess-1", text="mutated", request_key="k1")
    assert exc_conf.value.code == "IDEMPOTENCY_CONFLICT"

    # Clear reconcile, pop & mark dispatched, cancel remaining, verify persisted across 3rd restart
    qm2.clear_waiting_reconcile(scope)
    popped = qm2.pop_next_for_dispatch(scope)
    assert popped["queue_id"] == item2["queue_id"]
    qm2.mark_dispatched_run(scope, item2["queue_id"], "run-2")
    qm2.cancel(scope, item1["queue_id"])

    qm3 = SessionQueueManager(state_dir=state_dir)
    assert qm3.get_reconcile_state(scope) is None
    final_items = {i["queue_id"]: i for i in qm3.list_items(scope)}
    assert final_items[item2["queue_id"]]["status"] == "dispatched"
    assert final_items[item2["queue_id"]]["dispatched_run_id"] == "run-2"
    assert final_items[item1["queue_id"]]["status"] == "cancelled"

    # Corrupt state file fails closed on cold init
    state_file.write_text("{NOT JSON", encoding="utf-8")
    with pytest.raises(RunControlError) as exc_corrupt:
        SessionQueueManager(state_dir=state_dir)
    assert exc_corrupt.value.code == "QUEUE_STATE_CORRUPTED"


# ----------------------------------------------------------------------
# H19: _terminal_snapshot_stream() emits terminal snapshot unconditionally with seq > after_seq
# ----------------------------------------------------------------------


def test_h19_terminal_snapshot_stream_emits_unconditionally_above_after_seq():
    rc = RunController()
    fake_client = SimpleNamespace(
        open=lambda method, path, **kw: {
            "run_id": "run-term-1",
            "session_id": "sess-1",
            "status": "completed",
            "output": "final answer",
        }
    )

    for after_seq in (0, 1, 5, 42):
        stream = rc.subscribe_run_events(
            client=fake_client,
            sid="sess-1",
            rid="run-term-1",
            after_seq=after_seq,
            session_scope_key=("alice", "default", "sess-1"),
        )
        raw = b"".join(stream)
        events = _parse_sse(raw)
        assert len(events) == 2
        ev_name, payload = events[0]
        done_name, done_payload = events[1]
        assert ev_name == "run.completed"
        assert payload["terminal"] is True
        assert payload["output"] == "final answer"
        assert payload["seq"] > after_seq
        assert done_name == "done"
        assert done_payload["seq"] > payload["seq"]
