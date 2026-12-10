"""Session-level Context Tracker (inspired by A-RAG core/context.py).

Design invariant (Experiment Correction #1):
- Automatically skips redundant auto-injection of evidence refs already injected.
- NEVER blocks explicit on-demand evidence re-reading (`explicit_read`).
- Invalidates stale refs and bumps `correction_revision` when the user corrects facts.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import Any, Iterable, Mapping, Optional


@dataclass(frozen=True)
class EvidenceItem:
    ref: str
    source: str
    title: str
    content: str
    metadata: Mapping[str, Any] = field(default_factory=dict)
    topic: Optional[str] = None
    created_at: float = field(default_factory=time.time)


class ContextTracker:
    """Tracks session evidence pool, auto-injection dedup, explicit re-reads, and corrections."""

    def __init__(self) -> None:
        self._items: dict[str, EvidenceItem] = {}
        self._auto_injected_refs: set[str] = set()
        self._invalidated_refs: set[str] = set()
        self._explicit_read_counts: dict[str, int] = {}
        self._correction_revision: int = 0
        self._correction_notes: list[str] = []

    @property
    def correction_revision(self) -> int:
        return self._correction_revision

    @property
    def correction_notes(self) -> tuple[str, ...]:
        return tuple(self._correction_notes)

    @property
    def auto_injected_refs(self) -> frozenset[str]:
        return frozenset(self._auto_injected_refs)

    @property
    def invalidated_refs(self) -> frozenset[str]:
        return frozenset(self._invalidated_refs)

    def register(self, item: EvidenceItem) -> None:
        self._items[item.ref] = item
        self._invalidated_refs.discard(item.ref)

    def register_many(self, items: Iterable[EvidenceItem]) -> None:
        for item in items:
            self.register(item)

    def get(self, ref: str) -> Optional[EvidenceItem]:
        return self._items.get(ref)

    def list_valid_refs(self) -> tuple[str, ...]:
        return tuple(ref for ref in self._items if ref not in self._invalidated_refs)

    def select_for_auto_inject(
        self,
        candidate_refs: Optional[Iterable[str]] = None,
        *,
        max_items: Optional[int] = None,
    ) -> list[EvidenceItem]:
        """Select evidence items for automatic context injection without duplicating prior injections."""
        refs = list(candidate_refs) if candidate_refs is not None else list(self._items.keys())
        selected: list[EvidenceItem] = []
        for ref in refs:
            if ref in self._invalidated_refs:
                continue
            if ref in self._auto_injected_refs:
                continue
            item = self._items.get(ref)
            if item is None:
                continue
            selected.append(item)
            self._auto_injected_refs.add(ref)
            if max_items is not None and len(selected) >= max_items:
                break
        return selected

    def explicit_read(
        self,
        ref: str,
        *,
        start: int = 0,
        end: Optional[int] = None,
    ) -> dict[str, Any]:
        """Always allow on-demand re-reading of any registered evidence chunk."""
        item = self._items.get(ref)
        if item is None:
            raise KeyError(f"evidence_ref_not_found:{ref}")
        if start < 0:
            start = 0
        text = item.content[start:end]
        self._explicit_read_counts[ref] = self._explicit_read_counts.get(ref, 0) + 1
        return {
            "ref": item.ref,
            "source": item.source,
            "title": item.title,
            "start": start,
            "end": start + len(text),
            "total_chars": len(item.content),
            "invalidated": ref in self._invalidated_refs,
            "re_read_count": self._explicit_read_counts[ref],
            "content": text,
        }

    def explicit_read_count(self, ref: str) -> int:
        return self._explicit_read_counts.get(ref, 0)

    def invalidate_on_user_correction(
        self,
        *,
        refs: Optional[Iterable[str]] = None,
        topic: Optional[str] = None,
        note: Optional[str] = None,
    ) -> int:
        """Invalidate superseded evidence on user correction and bump correction_revision."""
        targets: set[str] = set(refs or ())
        if topic:
            topic_l = topic.lower()
            for ref, item in self._items.items():
                if (item.topic and topic_l in item.topic.lower()) or topic_l in item.title.lower():
                    targets.add(ref)
        for ref in targets:
            self._invalidated_refs.add(ref)
            self._auto_injected_refs.discard(ref)
        self._correction_revision += 1
        if note and note.strip():
            self._correction_notes.append(note.strip())
        return self._correction_revision

    def snapshot_stats(self) -> dict[str, Any]:
        return {
            "total_registered": len(self._items),
            "auto_injected_count": len(self._auto_injected_refs),
            "invalidated_count": len(self._invalidated_refs),
            "explicit_read_counts": dict(self._explicit_read_counts),
            "correction_revision": self._correction_revision,
        }
