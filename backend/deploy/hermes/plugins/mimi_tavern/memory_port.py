"""SEAM-03 Memory Port contract for mimi_tavern (Persona <-> Memory & Context Engine).

Single Memory Store Rule:
- No second database or parallel memory authority.
- Expression cues live under the explicit ``persona_expression`` category namespace,
  strictly separated from ``business_fact`` and ``user_fact``.
- ``PersonaSession`` reads and writes expression cues ONLY through this port
  (backed by ``mimi_memory.core_port`` / ``mimi_memory.provider`` when bound, or
  the safe ``InMemoryPersonaMemoryPort`` fallback when unbound).
- ``get_compaction_anchors`` preserves persona identity, active task commitments,
  and cited verbatim excerpts across rolling compaction while honoring tombstones
  so withdrawn items are never resurrected.
"""

from __future__ import annotations

import copy
import hashlib
import inspect
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Protocol, Sequence, Set, runtime_checkable

EXPRESSION_CATEGORY = "persona_expression"
EXPRESSION_SUBJECT_PREFIX = "persona_expression:"
FORBIDDEN_FACT_CATEGORIES = frozenset({"business_fact", "user_fact"})


@dataclass
class ExpressionCandidate:
    """One learned or seeded expression style cue — never a business fact."""

    cue_id: str
    situation: str
    style: str
    context_tags: List[str] = field(default_factory=list)
    source_id: str = "unknown"
    weight: float = 1.0
    category: str = EXPRESSION_CATEGORY
    last_used_turn: int = 0
    withdrawn: bool = False
    timestamp: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: Dict[str, Any]) -> "ExpressionCandidate":
        tags = raw.get("context_tags")
        if tags is None:
            tags = raw.get("tone_tags") or []
        if isinstance(tags, str):
            tags = [t.strip() for t in tags.split(",") if t.strip()]
        else:
            tags = [str(t).strip() for t in tags if str(t).strip()]
        situation = str(raw.get("situation") or raw.get("situation_cue") or "").strip()
        style = str(raw.get("style") or raw.get("style_pattern") or "").strip()
        source_id = str(raw.get("source_id") or raw.get("source_scope") or "unknown").strip()
        category = str(raw.get("category") or raw.get("class") or EXPRESSION_CATEGORY).strip()
        return cls(
            cue_id=str(raw.get("cue_id") or raw.get("id") or "").strip(),
            situation=situation,
            style=style,
            context_tags=tags,
            source_id=source_id,
            weight=float(raw.get("weight", 1.0)),
            category=category,
            last_used_turn=int(raw.get("last_used_turn", 0) or 0),
            withdrawn=bool(raw.get("withdrawn", False)),
            timestamp=str(raw.get("timestamp") or "").strip(),
        )


@runtime_checkable
class PersonaMemoryPort(Protocol):
    """SEAM-03 frozen port between mimi_tavern (W03) and mimi_memory (W04)."""

    def query_expressions(
        self,
        scope: str,
        context_tags: Sequence[str],
        *,
        limit: int = 8,
    ) -> List[ExpressionCandidate]:
        ...

    def record_expression_observation(self, scope: str, cue: Dict[str, Any]) -> Dict[str, Any]:
        ...

    def get_compaction_anchors(self, scope: str) -> Dict[str, Any]:
        ...


def _normalize_tags(tags: Iterable[str]) -> List[str]:
    seen: Set[str] = set()
    out: List[str] = []
    for raw in tags or ():
        t = str(raw).strip().lower()
        if t and t not in seen:
            seen.add(t)
            out.append(t)
    return out


def _derive_cue_id(cue: Dict[str, Any]) -> str:
    explicit = str(cue.get("cue_id") or cue.get("id") or "").strip()
    if explicit:
        return explicit
    situation = str(cue.get("situation") or cue.get("situation_cue") or "").strip()
    style = str(cue.get("style") or cue.get("style_pattern") or "").strip()
    canonical = json.dumps([situation, style], ensure_ascii=False)
    return "expr-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


def _normalize_anchor_payload(
    scope: str,
    persona_identity: str,
    commitments: List[Dict[str, Any]],
    excerpts: List[Dict[str, Any]],
    withdrawn_keys: List[str],
) -> Dict[str, Any]:
    return {
        "scope": scope,
        # Wave 1 keys
        "persona_identity": persona_identity,
        "active_task_commitments": commitments,
        "cited_verbatim_excerpts": excerpts,
        "withdrawn_keys": withdrawn_keys,
        # SEAM-03 canonical keys
        "persona_anchor": persona_identity,
        "active_task_anchor": copy.deepcopy(commitments),
        "verbatim_anchors": copy.deepcopy(excerpts),
    }


class InMemoryPersonaMemoryPort:
    """Safe in-memory fallback when no mimi_memory port is bound.

    Never writes a parallel database or file authority. Enforces SEAM-03 namespace
    separation and tombstone non-resurrection semantics.
    """

    def __init__(self) -> None:
        self._expressions: Dict[str, Dict[str, ExpressionCandidate]] = {}
        self._tombstones: Dict[str, Set[str]] = {}
        self._anchors: Dict[str, Dict[str, Any]] = {}

    def query_expressions(
        self,
        scope: str,
        context_tags: Sequence[str],
        *,
        limit: int = 8,
    ) -> List[ExpressionCandidate]:
        if limit <= 0:
            return []
        tombstones = self._tombstones.get(scope, set())
        tag_set = set(_normalize_tags(context_tags))
        pool: List[tuple[int, float, str, ExpressionCandidate]] = []
        for cue_id, cand in (self._expressions.get(scope) or {}).items():
            if cand.withdrawn or cue_id in tombstones or f"{EXPRESSION_SUBJECT_PREFIX}{cue_id}" in tombstones:
                continue
            if cand.category != EXPRESSION_CATEGORY:
                continue
            overlap = len(tag_set & set(_normalize_tags(cand.context_tags))) if tag_set else 0
            pool.append((overlap, cand.weight, cue_id, copy.deepcopy(cand)))
        pool.sort(key=lambda item: (-item[0], -item[1], item[2]))
        return [item[3] for item in pool[:limit]]

    def record_expression_observation(self, scope: str, cue: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(cue, dict):
            return {"recorded": False, "reason": "invalid_cue"}
        category = str(cue.get("category") or cue.get("class") or EXPRESSION_CATEGORY).strip()
        if category != EXPRESSION_CATEGORY or category in FORBIDDEN_FACT_CATEGORIES:
            return {"recorded": False, "reason": "forbidden_category"}
        if cue.get("promote_to_business_fact") or cue.get("is_business_fact"):
            return {"recorded": False, "reason": "business_fact_promotion_forbidden"}
        situation = str(cue.get("situation") or cue.get("situation_cue") or "").strip()
        style = str(cue.get("style") or cue.get("style_pattern") or "").strip()
        if not situation or not style:
            return {"recorded": False, "reason": "empty_situation_or_style"}
        cue_id = _derive_cue_id(cue)
        tombstones = self._tombstones.get(scope, set())
        if cue_id in tombstones or f"{EXPRESSION_SUBJECT_PREFIX}{cue_id}" in tombstones:
            return {"recorded": False, "reason": "withdrawn", "cue_id": cue_id}
        bucket = self._expressions.setdefault(scope, {})
        existing = bucket.get(cue_id)
        raw_tags = cue.get("context_tags")
        if raw_tags is None:
            raw_tags = cue.get("tone_tags") or []
        tags = _normalize_tags(raw_tags)
        weight = max(0.1, min(5.0, float(cue.get("weight", 1.0))))
        if existing is not None:
            merged_tags = _normalize_tags(list(existing.context_tags) + tags)
            existing.context_tags = merged_tags
            existing.weight = round(min(5.0, existing.weight + 0.25), 4)
            if cue.get("last_used_turn"):
                existing.last_used_turn = int(cue["last_used_turn"])
            return {
                "recorded": True,
                "merged": True,
                "cue_id": cue_id,
                "category": EXPRESSION_CATEGORY,
                "weight": existing.weight,
            }
        cand = ExpressionCandidate(
            cue_id=cue_id,
            situation=situation,
            style=style,
            context_tags=tags,
            source_id=str(cue.get("source_id") or cue.get("source_scope") or "in_memory").strip(),
            weight=weight,
            category=EXPRESSION_CATEGORY,
            last_used_turn=int(cue.get("last_used_turn", 0) or 0),
            timestamp=str(cue.get("timestamp") or "").strip(),
        )
        bucket[cue_id] = cand
        return {
            "recorded": True,
            "merged": False,
            "cue_id": cue_id,
            "category": EXPRESSION_CATEGORY,
            "weight": cand.weight,
        }

    def withdraw(self, scope: str, subject_key: str) -> None:
        """Record a permanent tombstone for an expression cue or compaction anchor."""
        key = str(subject_key).strip()
        if not key:
            return
        tombstones = self._tombstones.setdefault(scope, set())
        tombstones.add(key)
        bare = key[len(EXPRESSION_SUBJECT_PREFIX):] if key.startswith(EXPRESSION_SUBJECT_PREFIX) else key
        tombstones.add(bare)
        tombstones.add(f"{EXPRESSION_SUBJECT_PREFIX}{bare}")
        bucket = self._expressions.get(scope)
        if bucket:
            bucket.pop(bare, None)
            bucket.pop(key, None)

    def set_compaction_anchors(
        self,
        scope: str,
        *,
        persona_identity: Optional[str] = None,
        active_task_commitments: Optional[Sequence[Dict[str, Any]]] = None,
        cited_verbatim_excerpts: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> None:
        """Populate anchors in the in-memory fallback (for tests or unbound sessions)."""
        entry = self._anchors.setdefault(
            scope,
            {
                "persona_identity": "",
                "active_task_commitments": [],
                "cited_verbatim_excerpts": [],
            },
        )
        if persona_identity is not None:
            entry["persona_identity"] = str(persona_identity).strip()
        if active_task_commitments is not None:
            entry["active_task_commitments"] = [dict(item) for item in active_task_commitments]
        if cited_verbatim_excerpts is not None:
            entry["cited_verbatim_excerpts"] = [dict(item) for item in cited_verbatim_excerpts]

    def get_compaction_anchors(self, scope: str) -> Dict[str, Any]:
        raw = self._anchors.get(scope) or {}
        tombstones = self._tombstones.get(scope, set())

        def _active(items: Sequence[Any]) -> List[Dict[str, Any]]:
            out: List[Dict[str, Any]] = []
            for item in items or ():
                if isinstance(item, dict):
                    key = str(item.get("subject_key") or item.get("id") or "").strip()
                    if item.get("withdrawn") or (key and key in tombstones):
                        continue
                    out.append(copy.deepcopy(item))
                elif isinstance(item, str) and item.strip():
                    out.append({"text": item.strip()})
            return out

        return _normalize_anchor_payload(
            scope,
            str(raw.get("persona_identity") or raw.get("persona_anchor") or "").strip(),
            _active(raw.get("active_task_commitments") or raw.get("active_task_anchor") or []),
            _active(raw.get("cited_verbatim_excerpts") or raw.get("verbatim_anchors") or []),
            sorted(tombstones),
        )


class MimiMemoryPortAdapter:
    """Adapts a CoreContextPort / MimiMemoryProvider to the SEAM-03 PersonaMemoryPort.

    - If the wrapped object natively implements ``query_expressions``,
      ``record_expression_observation``, and ``get_compaction_anchors``, calls are
      forwarded directly (enforcing SEAM-03 category guards).
    - Otherwise, translates cleanly into ``get_memory_snapshot()`` / ``upsert_context()``
      on the single Core memory store using ``domain='persona_expression'`` and
      ``subject_key='persona_expression:<cue_id>'``, honoring Core tombstones.
    """

    def __init__(self, backend: Any) -> None:
        self._backend = backend

    def _is_native_seam03(self) -> bool:
        return all(
            callable(getattr(self._backend, method, None))
            for method in ("query_expressions", "record_expression_observation", "get_compaction_anchors")
        )

    def _call_native_query(self, scope: str, context_tags: Sequence[str], limit: int) -> Any:
        fn = self._backend.query_expressions
        try:
            sig = inspect.signature(fn)
            params = list(sig.parameters.values())
            positional = [
                p for p in params
                if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            ]
            has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in params)
            if "situation" in sig.parameters and len(positional) <= 1 and not has_varargs:
                situation = " ".join(str(t) for t in context_tags if str(t).strip()) or None
                return fn(scope, situation=situation, limit=limit)
        except (TypeError, ValueError):
            pass
        return fn(scope, list(context_tags), limit=limit)

    def _resolve_core_port(self, scope: str) -> Any:
        port_fn = getattr(self._backend, "_port", None)
        if callable(port_fn):
            return port_fn(scope)
        return self._backend

    def _snapshot(self, scope: str) -> Dict[str, Any]:
        try:
            port = self._resolve_core_port(scope)
        except (ValueError, TypeError, KeyError, AttributeError):
            return {}
        getter = getattr(port, "get_memory_snapshot", None)
        if callable(getter):
            snap = getter()
            return snap if isinstance(snap, dict) else {}
        return {}

    def query_expressions(
        self,
        scope: str,
        context_tags: Sequence[str],
        *,
        limit: int = 8,
    ) -> List[ExpressionCandidate]:
        if limit <= 0:
            return []
        if self._is_native_seam03():
            raw_list = self._call_native_query(scope, context_tags, limit) or []
            out: List[ExpressionCandidate] = []
            for item in raw_list:
                cand = item if isinstance(item, ExpressionCandidate) else (
                    ExpressionCandidate.from_dict(item) if isinstance(item, dict) else None
                )
                if (
                    cand is None
                    or cand.withdrawn
                    or cand.category in FORBIDDEN_FACT_CATEGORIES
                    or cand.category != EXPRESSION_CATEGORY
                ):
                    continue
                out.append(cand)
            return out[:limit]

        snap = self._snapshot(scope)
        tombstones = {
            str(t.get("subject_key") or "")
            for t in (snap.get("tombstones") or [])
            if isinstance(t, dict)
        }
        tag_set = set(_normalize_tags(context_tags))
        found: List[tuple[int, float, str, ExpressionCandidate]] = []
        for row in snap.get("facts") or []:
            if not isinstance(row, dict):
                continue
            domain = row.get("domain")
            if domain in FORBIDDEN_FACT_CATEGORIES:
                continue
            subject_key = str(row.get("subject_key") or "")
            bare_key = subject_key[len(EXPRESSION_SUBJECT_PREFIX):] if subject_key.startswith(
                EXPRESSION_SUBJECT_PREFIX
            ) else subject_key
            if (
                subject_key in tombstones
                or bare_key in tombstones
                or row.get("lifecycle") in ("withdrawn", "historical")
            ):
                continue
            is_expr = domain == EXPRESSION_CATEGORY or subject_key.startswith(EXPRESSION_SUBJECT_PREFIX)
            if not is_expr:
                continue
            try:
                payload = json.loads(row.get("summary") or "")
            except (TypeError, ValueError):
                continue
            if not isinstance(payload, dict):
                continue
            cat = str(payload.get("category") or payload.get("class") or EXPRESSION_CATEGORY).strip()
            if cat != EXPRESSION_CATEGORY or cat in FORBIDDEN_FACT_CATEGORIES:
                continue
            cand = ExpressionCandidate.from_dict(payload)
            if cand.withdrawn:
                continue
            if not cand.cue_id:
                cand.cue_id = bare_key
            overlap = len(tag_set & set(_normalize_tags(cand.context_tags))) if tag_set else 0
            found.append((overlap, cand.weight, cand.cue_id, cand))
        found.sort(key=lambda item: (-item[0], -item[1], item[2]))
        return [item[3] for item in found[:limit]]

    def record_expression_observation(self, scope: str, cue: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(cue, dict):
            return {"recorded": False, "reason": "invalid_cue"}
        category = str(cue.get("category") or cue.get("class") or EXPRESSION_CATEGORY).strip()
        if category != EXPRESSION_CATEGORY or category in FORBIDDEN_FACT_CATEGORIES:
            return {"recorded": False, "reason": "forbidden_category"}
        if cue.get("promote_to_business_fact") or cue.get("is_business_fact"):
            return {"recorded": False, "reason": "business_fact_promotion_forbidden"}

        situation = str(cue.get("situation") or cue.get("situation_cue") or "").strip()
        style = str(cue.get("style") or cue.get("style_pattern") or "").strip()
        raw_tags = cue.get("context_tags")
        if raw_tags is None:
            raw_tags = cue.get("tone_tags") or []
        tags = _normalize_tags(raw_tags)
        source_id = str(cue.get("source_id") or cue.get("source_scope") or "mimi_tavern").strip()

        normalized = dict(cue)
        normalized["category"] = EXPRESSION_CATEGORY
        normalized["class"] = EXPRESSION_CATEGORY
        normalized["cue_id"] = _derive_cue_id(normalized)
        normalized["situation"] = situation
        normalized["situation_cue"] = situation
        normalized["style"] = style
        normalized["style_pattern"] = style
        normalized["context_tags"] = tags
        normalized["tone_tags"] = list(tags)
        normalized["source_id"] = source_id
        normalized.setdefault("source_scope", source_id)

        if self._is_native_seam03():
            res = self._backend.record_expression_observation(scope, normalized)
            return res if isinstance(res, dict) else {"recorded": bool(res), "cue_id": normalized["cue_id"]}

        try:
            port = self._resolve_core_port(scope)
        except ValueError as exc:
            return {"recorded": False, "reason": str(exc) or "scope_denied"}
        except (TypeError, KeyError, AttributeError):
            return {"recorded": False, "reason": "port_write_unavailable"}
        upsert = getattr(port, "upsert_context", None)
        if not callable(upsert):
            return {"recorded": False, "reason": "port_write_unavailable"}
        subject_key = f"{EXPRESSION_SUBJECT_PREFIX}{normalized['cue_id']}"
        snap = self._snapshot(scope)
        tombstones = {
            str(t.get("subject_key") or "")
            for t in (snap.get("tombstones") or [])
            if isinstance(t, dict)
        }
        if subject_key in tombstones or normalized["cue_id"] in tombstones:
            return {"recorded": False, "reason": "withdrawn", "cue_id": normalized["cue_id"]}
        summary = json.dumps(
            {
                "cue_id": normalized["cue_id"],
                "situation": situation,
                "style": style,
                "context_tags": tags,
                "source_id": source_id,
                "weight": float(normalized.get("weight", 1.0)),
                "category": EXPRESSION_CATEGORY,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        receipt = upsert(
            subject_key=subject_key,
            summary=summary,
            domain=EXPRESSION_CATEGORY,
            lifecycle="active",
            importance="low",
            source="hermes:mimi_tavern",
        )
        applied = bool(isinstance(receipt, dict) and receipt.get("applied", True))
        return {
            "recorded": applied,
            "cue_id": normalized["cue_id"],
            "category": EXPRESSION_CATEGORY,
            "receipt": receipt,
        }

    def get_compaction_anchors(self, scope: str) -> Dict[str, Any]:
        if self._is_native_seam03():
            raw = self._backend.get_compaction_anchors(scope)
            if not isinstance(raw, dict):
                return _normalize_anchor_payload(scope, "", [], [], [])
            withdrawn = {str(k) for k in (raw.get("withdrawn_keys") or []) if str(k)}

            def _filter(items: Sequence[Any]) -> List[Dict[str, Any]]:
                kept: List[Dict[str, Any]] = []
                if isinstance(items, str):
                    items = [items] if items.strip() else []
                elif isinstance(items, dict):
                    items = [items]
                for item in items or ():
                    if isinstance(item, dict):
                        key = str(item.get("subject_key") or item.get("id") or "").strip()
                        if item.get("withdrawn") or (key and key in withdrawn):
                            continue
                        kept.append(copy.deepcopy(item))
                    elif isinstance(item, str) and item.strip():
                        kept.append({"text": item.strip()})
                return kept

            persona_identity = str(raw.get("persona_identity") or raw.get("persona_anchor") or "").strip()
            commitments = _filter(raw.get("active_task_commitments") or raw.get("active_task_anchor") or [])
            excerpts = _filter(raw.get("cited_verbatim_excerpts") or raw.get("verbatim_anchors") or [])
            return _normalize_anchor_payload(scope, persona_identity, commitments, excerpts, sorted(withdrawn))

        snap = self._snapshot(scope)
        tombstones = {
            str(t.get("subject_key") or "")
            for t in (snap.get("tombstones") or [])
            if isinstance(t, dict)
        }
        commitments: List[Dict[str, Any]] = []
        excerpts: List[Dict[str, Any]] = []
        persona_identity = ""
        for row in snap.get("facts") or []:
            if not isinstance(row, dict):
                continue
            subject_key = str(row.get("subject_key") or "")
            if subject_key in tombstones or row.get("lifecycle") in ("withdrawn", "historical"):
                continue
            if row.get("domain") == EXPRESSION_CATEGORY or subject_key.startswith(EXPRESSION_SUBJECT_PREFIX):
                continue
            summary = str(row.get("summary") or "").strip()
            if not summary:
                continue
            if subject_key == "persona:identity" or row.get("domain") == "persona_identity":
                persona_identity = summary
            elif row.get("domain") == "verbatim_excerpt" or subject_key.startswith("verbatim:"):
                excerpts.append({
                    "subject_key": subject_key,
                    "text": summary,
                    "source_ref": row.get("source_ref"),
                })
            elif row.get("domain") in ("task", "task_commitment", "commitment", "active_task") or subject_key.startswith(
                ("task:", "commitment:")
            ):
                commitments.append({
                    "subject_key": subject_key,
                    "text": summary,
                    "source_ref": row.get("source_ref"),
                })
        return _normalize_anchor_payload(
            scope,
            persona_identity,
            commitments[:6],
            excerpts[:4],
            sorted(tombstones),
        )


def adapt_memory_port(port: Optional[Any]) -> tuple[PersonaMemoryPort, bool]:
    """Return ``(memory_port, is_bound)``; unbound callers get a safe in-memory fallback."""
    if port is None:
        return InMemoryPersonaMemoryPort(), False
    if isinstance(port, InMemoryPersonaMemoryPort):
        return port, True
    if isinstance(port, MimiMemoryPortAdapter):
        return port, True
    return MimiMemoryPortAdapter(port), True
