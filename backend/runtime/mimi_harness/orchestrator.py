"""Versioned Task DAG, Completion Barrier, and Cold-Start Reconciliation (MGRS G03/G05/G14).

Consolidates 8-state task accounting, requirement_revision invalidation on amend_task,
full in-degree completion_barrier, and safe cold-start recovery (marking prior RUNNING
tasks UNKNOWN instead of blind rerun).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable, Optional

from .contracts import CapsuleStage, ResultCapsule, TaskState


@dataclass
class TaskNode:
    task_id: str
    title: str
    dependencies: tuple[str, ...] = ()
    writable_roots: tuple[str, ...] = ()
    requirement_revision: int = 1
    state: TaskState = TaskState.PENDING
    capsule: Optional[ResultCapsule] = None
    error: Optional[str] = None
    updated_at: float = field(default_factory=time.time)


class VersionedTaskDAG:
    """Single-writer versioned task DAG with optional SQLite persistence."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self._db_path = str(db_path)
        self._lock = threading.RLock()
        self._nodes: dict[str, TaskNode] = {}
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS task_dag_nodes (
                task_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                dependencies_json TEXT NOT NULL,
                writable_roots_json TEXT NOT NULL,
                requirement_revision INTEGER NOT NULL,
                state TEXT NOT NULL,
                capsule_id TEXT,
                capsule_stage TEXT,
                capsule_revision INTEGER,
                error TEXT,
                updated_at REAL NOT NULL
            )
            """
        )
        self._conn.commit()
        self._load_existing()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _load_existing(self) -> None:
        rows = self._conn.execute("SELECT * FROM task_dag_nodes").fetchall()
        for row in rows:
            self._nodes[row["task_id"]] = TaskNode(
                task_id=row["task_id"],
                title=row["title"],
                dependencies=tuple(json.loads(row["dependencies_json"])),
                writable_roots=tuple(json.loads(row["writable_roots_json"])),
                requirement_revision=int(row["requirement_revision"]),
                state=TaskState(row["state"]),
                error=row["error"],
                updated_at=float(row["updated_at"]),
            )

    def _persist_node(self, node: TaskNode) -> None:
        self._conn.execute(
            """
            INSERT INTO task_dag_nodes (
                task_id, title, dependencies_json, writable_roots_json,
                requirement_revision, state, capsule_id, capsule_stage,
                capsule_revision, error, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(task_id) DO UPDATE SET
                title=excluded.title,
                dependencies_json=excluded.dependencies_json,
                writable_roots_json=excluded.writable_roots_json,
                requirement_revision=excluded.requirement_revision,
                state=excluded.state,
                capsule_id=excluded.capsule_id,
                capsule_stage=excluded.capsule_stage,
                capsule_revision=excluded.capsule_revision,
                error=excluded.error,
                updated_at=excluded.updated_at
            """,
            (
                node.task_id,
                node.title,
                json.dumps(list(node.dependencies)),
                json.dumps(list(node.writable_roots)),
                node.requirement_revision,
                node.state.value,
                node.capsule.capsule_id if node.capsule else None,
                node.capsule.stage.value if node.capsule else None,
                node.capsule.requirement_revision if node.capsule else None,
                node.error,
                node.updated_at,
            ),
        )
        self._conn.commit()

    def add_task(
        self,
        task_id: str,
        title: str,
        *,
        dependencies: Iterable[str] = (),
        writable_roots: Iterable[str] = (),
    ) -> TaskNode:
        with self._lock:
            deps = tuple(dependencies)
            for dep in deps:
                if dep not in self._nodes:
                    raise ValueError(f"unknown_dependency:{dep}")
            node = TaskNode(
                task_id=task_id,
                title=title,
                dependencies=deps,
                writable_roots=tuple(writable_roots),
                state=TaskState.READY if not deps else TaskState.PENDING,
            )
            self._nodes[task_id] = node
            self._persist_node(node)
            return node

    def get(self, task_id: str) -> TaskNode:
        with self._lock:
            if task_id not in self._nodes:
                raise KeyError(f"unknown_task:{task_id}")
            return self._nodes[task_id]

    def start_task(self, task_id: str) -> TaskNode:
        with self._lock:
            node = self.get(task_id)
            if node.state == TaskState.UNKNOWN:
                raise ValueError(f"task_unknown_reconcile_required:{task_id}")
            if not self._dependencies_satisfied(node):
                raise ValueError(f"task_dependencies_unsatisfied:{task_id}")
            node.state = TaskState.RUNNING
            node.updated_at = time.time()
            self._persist_node(node)
            return node

    def mark_waiting_approval(self, task_id: str) -> TaskNode:
        with self._lock:
            node = self.get(task_id)
            node.state = TaskState.WAITING_APPROVAL
            node.updated_at = time.time()
            self._persist_node(node)
            return node

    def complete_task(self, task_id: str, capsule: ResultCapsule) -> TaskNode:
        """Complete a task ONLY with an ACCEPTED capsule matching requirement_revision."""
        with self._lock:
            node = self.get(task_id)
            if capsule.task_id != task_id:
                raise ValueError("capsule_task_id_mismatch")
            if capsule.requirement_revision != node.requirement_revision:
                raise ValueError(
                    f"stale_capsule_rejected: capsule rev {capsule.requirement_revision} != node rev {node.requirement_revision}"
                )
            if capsule.stage != CapsuleStage.ACCEPTED:
                raise ValueError(
                    f"task_completion_requires_accepted_capsule: got {capsule.stage.value}"
                )
            node.capsule = capsule
            node.state = TaskState.COMPLETED
            node.error = None
            node.updated_at = time.time()
            self._persist_node(node)
            self._refresh_ready_states()
            return node

    def fail_task(self, task_id: str, error: str) -> TaskNode:
        with self._lock:
            node = self.get(task_id)
            node.state = TaskState.FAILED
            node.error = error
            node.updated_at = time.time()
            self._persist_node(node)
            return node

    def cancel_task(self, task_id: str) -> TaskNode:
        with self._lock:
            node = self.get(task_id)
            node.state = TaskState.CANCELLED
            node.updated_at = time.time()
            self._persist_node(node)
            return node

    def amend_task(self, task_id: str, *, new_title: Optional[str] = None) -> TaskNode:
        """Amend task requirements: bumps requirement_revision and invalidates stale results & downstream dependents."""
        with self._lock:
            node = self.get(task_id)
            if new_title:
                node.title = new_title
            node.requirement_revision += 1
            node.capsule = None
            node.error = None
            node.state = TaskState.READY if self._dependencies_satisfied(node) else TaskState.PENDING
            node.updated_at = time.time()
            self._persist_node(node)
            # Cascade invalidation to direct/transitive dependents
            queue = [task_id]
            visited = {task_id}
            while queue:
                parent_id = queue.pop(0)
                for candidate in self._nodes.values():
                    if parent_id in candidate.dependencies and candidate.task_id not in visited:
                        visited.add(candidate.task_id)
                        candidate.requirement_revision += 1
                        candidate.capsule = None
                        candidate.state = TaskState.PENDING
                        candidate.updated_at = time.time()
                        self._persist_node(candidate)
                        queue.append(candidate.task_id)
            return node

    def reconcile_cold_start(self) -> list[str]:
        """Mark previously RUNNING nodes as UNKNOWN on restart so nothing blindly re-executes."""
        with self._lock:
            affected: list[str] = []
            for node in self._nodes.values():
                if node.state == TaskState.RUNNING:
                    node.state = TaskState.UNKNOWN
                    node.error = "cold_start_reconciliation_required"
                    node.updated_at = time.time()
                    self._persist_node(node)
                    affected.append(node.task_id)
            return affected

    def reconcile_task(self, task_id: str, observed_state: TaskState, *, error: Optional[str] = None) -> TaskNode:
        with self._lock:
            node = self.get(task_id)
            if observed_state not in (TaskState.READY, TaskState.FAILED, TaskState.CANCELLED):
                raise ValueError("reconcile_task accepts READY, FAILED, or CANCELLED (use complete_task for ACCEPTED completion)")
            node.state = observed_state
            node.error = error
            node.updated_at = time.time()
            self._persist_node(node)
            return node

    def _dependencies_satisfied(self, node: TaskNode) -> bool:
        for dep_id in node.dependencies:
            dep = self._nodes[dep_id]
            if dep.state != TaskState.COMPLETED:
                return False
            if dep.capsule is None or dep.capsule.stage != CapsuleStage.ACCEPTED:
                return False
            if dep.capsule.requirement_revision != dep.requirement_revision:
                return False
        return True

    def _refresh_ready_states(self) -> None:
        for node in self._nodes.values():
            if node.state == TaskState.PENDING and self._dependencies_satisfied(node):
                node.state = TaskState.READY
                node.updated_at = time.time()
                self._persist_node(node)

    def ready_tasks(self) -> list[TaskNode]:
        with self._lock:
            self._refresh_ready_states()
            return [n for n in self._nodes.values() if n.state == TaskState.READY]

    def completion_barrier(self, target_ids: Optional[Iterable[str]] = None) -> dict[str, Any]:
        """Full in-degree completion barrier: prevents partial completion from posing as total success."""
        with self._lock:
            ids = list(target_ids) if target_ids is not None else list(self._nodes.keys())
            incomplete: list[dict[str, Any]] = []
            for tid in ids:
                node = self._nodes[tid]
                valid = (
                    node.state == TaskState.COMPLETED
                    and node.capsule is not None
                    and node.capsule.stage == CapsuleStage.ACCEPTED
                    and node.capsule.requirement_revision == node.requirement_revision
                )
                if not valid:
                    incomplete.append({
                        "task_id": tid,
                        "state": node.state.value,
                        "requirement_revision": node.requirement_revision,
                        "capsule_stage": node.capsule.stage.value if node.capsule else None,
                    })
            return {
                "closed": len(incomplete) == 0 and len(ids) > 0,
                "total": len(ids),
                "completed": len(ids) - len(incomplete),
                "incomplete": incomplete,
            }
