"""Conflict-Free Write-Set Scheduler & Programmatic Tool Calling (PTC) E0 Batcher.

- WriteSetScheduler: dispatches ready DAG tasks in parallel ONLY when their
  normalized writable_roots are disjoint; overlapping write sets serialize cleanly.
- PTCBatcher (inspired by MiniMax Code): executes batches of independent
  E0_READ_ONLY tool calls in parallel threads to reduce round-trips and tokens.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Sequence

from .contracts import AuthorityContext, EffectLevel, ToolCall, ToolResult
from .effects import ToolExecutor
from .orchestrator import TaskNode


def _paths_overlap(roots_a: tuple[str, ...], roots_b: tuple[str, ...]) -> bool:
    if not roots_a or not roots_b:
        return False
    resolved_a = [Path(p).expanduser().resolve() for p in roots_a]
    resolved_b = [Path(p).expanduser().resolve() for p in roots_b]
    for pa in resolved_a:
        for pb in resolved_b:
            if pa == pb or pa in pb.parents or pb in pa.parents:
                return True
    return False


class WriteSetScheduler:
    """Partitions ready tasks into conflict-free parallel execution waves."""

    @staticmethod
    def plan_wave(ready_nodes: Sequence[TaskNode], *, max_parallel: int = 4) -> list[TaskNode]:
        selected: list[TaskNode] = []
        for node in sorted(ready_nodes, key=lambda n: n.task_id):
            if len(selected) >= max_parallel:
                break
            if any(_paths_overlap(node.writable_roots, chosen.writable_roots) for chosen in selected):
                continue
            selected.append(node)
        return selected


class PTCBatcher:
    """Programmatic Tool Calling (PTC) parallel batch runner for pure E0_READ_ONLY calls."""

    def __init__(self, executor: ToolExecutor, *, max_workers: int = 4) -> None:
        self.executor = executor
        self.max_workers = max(1, max_workers)

    def can_batch(self, calls: Sequence[ToolCall]) -> bool:
        if len(calls) <= 1:
            return False
        for call in calls:
            desc = self.executor.registry.get(call.tool_name)
            if desc is None or desc.effect_level != EffectLevel.E0_READ_ONLY:
                return False
        return True

    def execute_batch(
        self,
        calls: Sequence[ToolCall],
        authority: AuthorityContext,
    ) -> list[ToolResult]:
        if not self.can_batch(calls):
            return [self.executor.execute(call, authority) for call in calls]
        with ThreadPoolExecutor(max_workers=min(self.max_workers, len(calls))) as pool:
            futures = [pool.submit(self.executor.execute, call, authority) for call in calls]
            return [f.result() for f in futures]
